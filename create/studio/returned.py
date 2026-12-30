"""Read a completed supplier worksheet from a bounded, flat ZIP in memory."""

from dataclasses import dataclass
import json
import stat
import struct
import zipfile
import zlib

import schema
from studio import handoff, inspection


MAX_BYTES = handoff._MAX_ZIP
_SHEET = b"inspection.csv"
_MAX_ENTRIES = 12
_MAX_NAME = 32
_MAX_EXTRA = 128
_END = struct.Struct("<4s4H2IH")
_CENTRAL = struct.Struct("<4s4H4x3I5H2I")
_LOCAL = struct.Struct("<4s3H4x3I2H")
_DESCRIPTOR = struct.Struct("<3I")
_EXTRA_HEADER = struct.Struct("<HH")
_DESCRIPTOR_FLAG = 0x0008
_UTF8_FLAG = 0x0800
_DEFLATE_FLAGS = 0x0006

_BAD_ZIP = "Re-zip the original files at the top level using Store or Deflate."
_CHANGED_FILE = (
    "This ZIP does not match the selected revision and comparison. "
    "Use its original package and keep every file except inspection.csv unchanged."
)
_BAD_DATA = "The supplier ZIP contains damaged file data. Ask for a fresh copy."
_NO_MEASUREMENTS = "Enter at least one reading or limit in inspection.csv."


@dataclass(frozen=True)
class _Entry:
    name: bytes
    offset: int
    size: int
    compressed: int
    crc: int
    flags: int
    method: int
    version: int


def _extras(data):
    """Allow inert timestamp and ownership fields written by common ZIP tools."""
    seen = set()
    offset = 0
    while offset < len(data):
        if len(data) - offset < _EXTRA_HEADER.size:
            raise ValueError(_BAD_ZIP)
        kind, size = _EXTRA_HEADER.unpack_from(data, offset)
        start = offset + _EXTRA_HEADER.size
        offset = start + size
        if offset > len(data) or kind in seen:
            raise ValueError(_BAD_ZIP)
        seen.add(kind)
        payload = data[start:offset]
        if kind == 0x5455:
            if not payload or payload[0] & ~7:
                raise ValueError(_BAD_ZIP)
            count = bin(payload[0]).count("1")
            if size not in (1 + 4 * count, 1 + 4 * (payload[0] & 1)):
                raise ValueError(_BAD_ZIP)
        elif kind == 0x7875:
            if not 5 <= size <= 19 or payload[0] != 1:
                raise ValueError(_BAD_ZIP)
            length = payload[1]
            if not 1 <= length <= 8 or 2 + length >= size:
                raise ValueError(_BAD_ZIP)
            group = payload[2 + length]
            if not 1 <= group <= 8 or 3 + length + group != size:
                raise ValueError(_BAD_ZIP)
        elif kind == 0x000A:
            if size != 32 or payload[:8] != b"\0\0\0\0\1\0\x18\0":
                raise ValueError(_BAD_ZIP)
        else:
            raise ValueError(_BAD_ZIP)


def _entries(raw, expected):
    end = len(raw) - _END.size
    magic, disk, start_disk, count, total, size, start, comment = _END.unpack_from(raw, end)
    if (
        magic != b"PK\x05\x06"
        or disk
        or start_disk
        or comment
        or count != total
        or not 1 <= count <= _MAX_ENTRIES
        or not count * _CENTRAL.size <= size <= count * (_CENTRAL.size + _MAX_NAME + _MAX_EXTRA)
        or start + size != end
    ):
        raise ValueError(_BAD_ZIP)
    if count != len(expected):
        raise ValueError(_CHANGED_FILE)

    offset = start
    entries = []
    seen = set()
    for _ in range(count):
        if offset + _CENTRAL.size > end:
            raise ValueError(_BAD_ZIP)
        (
            magic,
            _,
            version,
            flags,
            method,
            crc,
            compressed,
            size,
            name_length,
            extra_length,
            comment_length,
            disk,
            internal,
            external,
            local_offset,
        ) = _CENTRAL.unpack_from(raw, offset)
        offset += _CENTRAL.size
        next_offset = offset + name_length + extra_length
        if (
            magic != b"PK\x01\x02"
            or not 10 <= version <= 20
            or name_length > _MAX_NAME
            or extra_length > _MAX_EXTRA
            or comment_length
            or disk
            or internal & ~1
            or next_offset > end
            or local_offset + _LOCAL.size > start
            or stat.S_IFMT(external >> 16) not in (0, stat.S_IFREG)
            or external >> 16 & 0o7000
            or external & 0xFFFF & ~0x00A7
        ):
            raise ValueError(_BAD_ZIP)
        supported_flags = _UTF8_FLAG | _DESCRIPTOR_FLAG
        if method == zipfile.ZIP_DEFLATED:
            supported_flags |= _DEFLATE_FLAGS
        elif method != zipfile.ZIP_STORED or compressed != size:
            raise ValueError(_BAD_ZIP)
        if flags & ~supported_flags or not 0 < compressed <= start:
            raise ValueError(_BAD_ZIP)
        name = raw[offset : offset + name_length]
        if name not in expected or name in seen:
            raise ValueError(_CHANGED_FILE)
        if name == _SHEET:
            if not 0 < size <= inspection.MAX_BYTES:
                raise ValueError("Use a nonempty inspection.csv of at most 32 KiB.")
        elif size != len(expected[name]):
            raise ValueError(_CHANGED_FILE)
        _extras(raw[offset + name_length : next_offset])
        entries.append(_Entry(name, local_offset, size, compressed, crc, flags, method, version))
        seen.add(name)
        offset = next_offset
    if offset != end:
        raise ValueError(_BAD_ZIP)
    return start, sorted(entries, key=lambda entry: entry.offset)


def _member(raw, entry, end):
    if entry.offset + _LOCAL.size > end:
        raise ValueError(_BAD_ZIP)
    magic, version, flags, method, crc, compressed, size, name_length, extra_length = _LOCAL.unpack_from(
        raw, entry.offset
    )
    name_at = entry.offset + _LOCAL.size
    extra_at = name_at + name_length
    start = extra_at + extra_length
    stop = start + entry.compressed
    declared = (entry.crc, entry.compressed, entry.size)
    has_descriptor = bool(entry.flags & _DESCRIPTOR_FLAG)
    local_sizes = (crc, compressed, size)
    if (
        magic != b"PK\x03\x04"
        or (version, flags, method) != (entry.version, entry.flags, entry.method)
        or extra_length > _MAX_EXTRA
        or stop > end
        or name_length != len(entry.name)
        or raw[name_at:extra_at] != entry.name
        or not (local_sizes == declared or (has_descriptor and local_sizes == (0, 0, 0)))
    ):
        raise ValueError(_BAD_ZIP)
    _extras(raw[extra_at:start])
    if has_descriptor:
        if end - stop == _DESCRIPTOR.size + 4 and raw[stop : stop + 4] == b"PK\x07\x08":
            stop_descriptor = stop + 4
        elif end - stop == _DESCRIPTOR.size:
            stop_descriptor = stop
        else:
            raise ValueError(_BAD_ZIP)
        if _DESCRIPTOR.unpack_from(raw, stop_descriptor) != declared:
            raise ValueError(_BAD_ZIP)
    elif stop != end:
        raise ValueError(_BAD_ZIP)

    payload = memoryview(raw)[start:stop]
    if entry.method == zipfile.ZIP_STORED:
        data = payload
    else:
        stream = zlib.decompressobj(-zlib.MAX_WBITS)
        try:
            data = stream.decompress(payload, entry.size + 1)
        except zlib.error:
            raise ValueError(_BAD_DATA) from None
        if not stream.eof or stream.unconsumed_tail or stream.unused_data:
            raise ValueError(_BAD_DATA)
    if len(data) != entry.size or zlib.crc32(data) != entry.crc:
        raise ValueError(_BAD_DATA)
    return data


def worksheet(raw: bytes, reference: bytes, spec: dict, revision: int, digest: str) -> bytes:
    """Return the validated worksheet from a return containing only that edit."""
    if type(raw) is not bytes or not _END.size <= len(raw) <= MAX_BYTES:
        raise ValueError("Choose a nonempty supplier ZIP of at most 32 MiB.")

    handoff.verify(reference, revision, digest)
    original = handoff._read_members(reference)
    spec = dict(schema.validate(spec), units="mm")
    if json.loads(original["parameters.json"]) != spec:
        raise ValueError("Use the supplier package for the selected model dimensions.")
    expected = {name.encode("ascii"): data for name, data in original.items()}
    if _SHEET not in expected:
        raise ValueError("The selected model has no round-opening inspection worksheet.")

    central, entries = _entries(raw, expected)
    if entries[0].offset != 0:
        raise ValueError(_BAD_ZIP)
    candidate = b""
    for index, entry in enumerate(entries):
        end = entries[index + 1].offset if index + 1 < len(entries) else central
        data = _member(raw, entry, end)
        if entry.name == _SHEET:
            candidate = bytes(data)
        elif data != expected[entry.name]:
            raise ValueError(_CHANGED_FILE)

    result = inspection.review(candidate, spec, revision, digest)
    if not any(row[key] is not None for row in result["rows"] for key in ("actual", "lower", "upper")):
        raise ValueError(_NO_MEASUREMENTS)
    return candidate
