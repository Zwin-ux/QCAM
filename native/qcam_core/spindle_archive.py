"""Read one explicitly selected STEP from a bounded ZIP snapshot, entirely in memory."""
from __future__ import annotations

import io
import stat
import struct
import unicodedata
import zipfile
import zlib

MAX_ARCHIVE = 64 << 20
MAX_STEP = 16 << 20
_INVALID = "Choose a complete, unencrypted ZIP with regular files and distinct safe paths."
_RESERVED = {"con", "prn", "aux", "nul", *(f"{p}{i}" for p in ("com", "lpt") for i in range(10))}


def _require(ok, message=_INVALID):
    if not ok:
        raise ValueError(message)


def _directory(raw):
    # Bound central-directory parsing before zipfile allocates any member objects.
    _require(type(raw) is bytes and 22 <= len(raw) <= MAX_ARCHIVE,
             "Choose a ZIP file up to 64 MiB.")
    end = raw.rfind(b"PK\x05\x06", max(0, len(raw) - 65557))
    _require(end >= 30 and end + 22 <= len(raw) and raw[end-20:end-16] != b"PK\x06\x07")
    disk, start, here, count, size, offset, comment = struct.unpack_from("<4H2IH", raw, end + 4)
    _require(disk == start == 0 and 1 <= here == count <= 512 and 46 * count <= size <= 131072
             and offset + size == end and end + 22 + comment == len(raw))
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        items = archive.infolist()
        _require(len(items) == count and archive.start_dir == offset)
        return items, offset


def _path(item, paths, seen):
    name = item.filename
    _require(name == item.orig_filename and name.isprintable() and len(name) <= 512)
    parts = name.removesuffix("/").split("/")
    _require(len(parts) <= 24)
    prefix = ()
    for i, part in enumerate(parts):
        key = unicodedata.normalize("NFKC", part).casefold()
        _require(key and len(part) <= 255 and key == key.strip() and not key.endswith(".")
                 and not any(c in key for c in '/\\:*?"<>|')
                 and key.split(".")[0].rstrip() not in _RESERVED)
        prefix += (key,)
        # Check implicit parent directories too, independent of entry order.
        identity = (part, i < len(parts) - 1 or item.is_dir())
        _require(paths.setdefault(prefix, identity) == identity)
    _require(prefix not in seen)
    seen.add(prefix)
    return parts


def _extras(data):
    # Only timestamps and ownership metadata. Reject alternate names, links and ZIP64.
    pos = 0
    while pos < len(data):
        tag, size = struct.unpack_from("<2H", data, pos)
        pos += 4 + size
        _require(tag in (0x000a, 0x5455, 0x5855, 0x7855, 0x7875) and pos <= len(data))


def _payload(raw, item, limit):
    """Require matching local metadata and non-overlapping, contiguous member ranges."""
    pos = item.header_offset
    sig, _, flags, method, _, _, crc, packed, size, length, extra = struct.unpack_from(
        "<4s5H3I2H", raw, pos)
    _require(sig == b"PK\x03\x04" and flags == item.flag_bits and not flags & ~0x080e
             and method == item.compress_type and method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED))
    pos += 30
    _require(raw[pos:pos+length] == item.filename.encode("utf8" if flags & 0x800 else "cp437"))
    pos += length
    _extras(item.extra)
    _extras(raw[pos:pos+extra])
    pos += extra
    end = pos + item.compress_size
    _require(end <= limit and (method or item.compress_size == item.file_size))
    expected = (item.CRC, item.compress_size, item.file_size)
    if flags & 8:  # A streaming writer may put sizes and CRC after the compressed data.
        _require((crc, packed, size) in ((0, 0, 0), expected))
        if limit - end == 16 and raw[end:end+4] == b"PK\x07\x08":
            end += 4
        _require(end + 12 == limit and struct.unpack_from("<3I", raw, end) == expected)
    else:
        _require(end == limit and (crc, packed, size) == expected)
    return pos


def _index(raw):
    try:
        items, limit = _directory(raw)
        paths, seen, found = {}, set(), {}
        positions = {}
        for item in sorted(items, key=lambda i: i.header_offset, reverse=True):
            _require(0 <= item.header_offset < limit)
            positions[item.header_offset] = _payload(raw, item, limit)
            limit = item.header_offset
        _require(limit == 0)
        for item in items:
            parts = _path(item, paths, seen)
            kind = stat.S_IFMT(item.external_attr >> 16)
            _require(item.volume == 0 and not item.external_attr & 0x408
                     and kind in (0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG)
                     and (item.is_dir() or not item.external_attr & 0x10)
                     and (not item.is_dir() or item.file_size == 0))
            if (not item.is_dir() and parts[0] != "__MACOSX" and not parts[-1].startswith("._")
                    and parts[-1].lower().endswith((".step", ".stp"))):
                found[item.filename] = (item, positions[item.header_offset])
        _require(found, "No STEP file found in this ZIP.")
        return found
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, UnicodeError, struct.error,
            EOFError, OSError, OverflowError):
        raise ValueError(_INVALID) from None


def entries(raw: bytes) -> tuple[str, ...]:
    """List all STEP member names in archive order without inflating any payload."""
    return tuple(_index(raw))


def read_member(raw: bytes, name: str) -> bytes:
    """Inflate only the exact selection, bounding output even if the size field lies."""
    index = _index(raw)
    _require(type(name) is str and name in index, "Choose a listed STEP from this ZIP.")
    item, pos = index[name]
    # Still list all STEP names. Never silently choose another sibling in the ZIP.
    _require(0 < item.file_size <= MAX_STEP and item.file_size <= 200 * item.compress_size,
             "Choose a nonempty STEP up to 16 MiB with a compression ratio up to 200.")
    data = memoryview(raw)[pos:pos + item.compress_size]
    if item.compress_type == zipfile.ZIP_DEFLATED:
        decoder = zlib.decompressobj(-zlib.MAX_WBITS)
        try:
            data = decoder.decompress(data, item.file_size + 1)
        except zlib.error:
            raise ValueError(_INVALID) from None
        _require(decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail)
    _require(len(data) == item.file_size and zlib.crc32(data) == item.CRC)
    return bytes(data)
