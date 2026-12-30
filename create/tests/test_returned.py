"""Exercise supplier returns against generated, independently bound handoffs."""

import csv
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
import stat
import struct
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile
import zlib

import project
from studio import handoff, inspection, returned


_FLANGE = dict(
    kind="flange", diameter=80, thickness=8, bore_diameter=32, bolt_circle=60, bolt_count=6, hole_diameter=6
)
_SHEET = "inspection.csv"
_DATE = (2025, 6, 18, 12, 30, 0)


class _Unseekable(BytesIO):
    def seek(self, *_args):
        raise OSError("Streaming ZIP fixture")


def _members(raw):
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _archive(files, *, method=zipfile.ZIP_DEFLATED, streaming=False, attributes=None, extra=b""):
    stream = _Unseekable() if streaming else BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)  # Duplicate entry fixtures.
        with zipfile.ZipFile(stream, "w", compression=method) as archive:
            for name, data in files:
                entry = zipfile.ZipInfo(name, _DATE)
                entry.create_system = 3
                entry.extra = extra
                entry.external_attr = (attributes or {}).get(name, 0o100640 << 16)
                archive.writestr(entry, data, compress_type=method)
    return stream.getvalue()


def _cells(sheet):
    return list(csv.reader(StringIO(sheet.decode("utf-8"), newline="")))


def _sheet_bytes(rows):
    text = StringIO(newline="")
    csv.writer(text).writerows(rows)
    return text.getvalue().encode("utf-8")


def _layout(raw, name):
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        entry = archive.getinfo(name)
    directory = struct.unpack_from("<I", raw, len(raw) - 6)[0]
    index = directory
    while raw[index : index + 4] == b"PK\x01\x02":
        length, extra, comment = struct.unpack_from("<3H", raw, index + 28)
        name_bytes = raw[index + 46 : index + 46 + length]
        if name_bytes == name.encode("ascii"):
            return entry, directory, index
        index += 46 + length + extra + comment
    raise AssertionError("Fixture member missing from the central directory")


def _raw_deflate(data):
    stream = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    return stream.compress(data) + stream.flush()


def _replace_final_deflate(raw, payload):
    entry, directory, central = _layout(raw, _SHEET)
    local = entry.header_offset
    lengths = struct.unpack_from("<2H", raw, local + 26)
    data_at = local + 30 + sum(lengths)
    assert data_at + entry.compress_size == directory
    shift = len(payload) - entry.compress_size
    altered = bytearray(raw[:data_at] + payload + raw[directory:])
    struct.pack_into("<I", altered, local + 18, len(payload))
    struct.pack_into("<I", altered, central + shift + 20, len(payload))
    struct.pack_into("<I", altered, len(altered) - 6, directory + shift)
    return bytes(altered)


class ReturnedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix="qcam-returned-test-")
        cls.addClassCleanup(temporary.cleanup)
        root = Path(temporary.name)

        def generate(spec):
            folder, _ = project.generate(spec, root, mode="portable")
            return {file.name: file.read_bytes() for file in folder.iterdir()}

        current = generate(_FLANGE)
        previous = generate(dict(_FLANGE, diameter=82))
        blank = generate(dict(kind="flange", diameter=40, thickness=4))
        cls.digest = sha256(current["model.stl"]).hexdigest()
        cls.blank_digest = sha256(blank["model.stl"]).hexdigest()
        cls.reference = handoff.build(current, 2, prior=(1, previous))
        cls.pin_reference = handoff.build(current, 2, prior=(1, previous), pin_diameter_mm=5.8)
        cls.stale = handoff.build(previous, 1)
        cls.no_sheet = handoff.build(blank, 2)
        cls.original = _members(cls.reference)
        rows = _cells(cls.original[_SHEET])
        rows[1][5:] = ["32", "31.99", "32.01"]
        cls.measured = _sheet_bytes(rows)

    def package(self, sheet=None, **kwargs):
        files = [(name, data) for name, data in self.original.items() if name != _SHEET]
        files.append((_SHEET, self.measured if sheet is None else sheet))
        return _archive(files, **kwargs)

    def read(self, raw=None, *, reference=None, spec=None, revision=2, digest=None):
        return returned.worksheet(
            self.package() if raw is None else raw,
            self.reference if reference is None else reference,
            _FLANGE if spec is None else spec,
            revision,
            self.digest if digest is None else digest,
        )

    def test_v1_v2_and_normal_zip_metadata_preserve_exact_worksheet_bytes(self):
        extras = (
            struct.pack("<HHBI", 0x5455, 5, 1, 1740000000)
            + struct.pack("<HH5B", 0x7875, 5, 1, 1, 20, 1, 20)
            + struct.pack("<HHIHH3Q", 0x000A, 32, 0, 1, 24, 0, 0, 0)
        )
        for version, reference in [(1, self.reference), (2, self.pin_reference)]:
            files = _members(reference)
            self.assertEqual(handoff.verify(reference, 2, self.digest)["version"], version)
            self.assertEqual("mounting.csv" in files, version == 2)
            sheet = b"\xef\xbb\xbf" + self.measured.replace(b"\r\n", b"\n")
            files[_SHEET] = sheet
            for method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                for streaming in (False, True):
                    with self.subTest(version=version, method=method, streaming=streaming):
                        rebuilt = _archive(
                            reversed(list(files.items())),
                            method=method,
                            streaming=streaming,
                            extra=extras,
                            attributes={_SHEET: 0x20},
                        )
                        self.assertEqual(self.read(rebuilt, reference=reference), sheet)
                        self.assertEqual(inspection.review(sheet, _FLANGE, 2, self.digest)["inside"], 1)

    def test_descriptor_signature_is_optional(self):
        raw = self.package(streaming=True)
        _, directory, _ = _layout(raw, _SHEET)
        descriptor = directory - 16
        self.assertEqual(raw[descriptor : descriptor + 4], b"PK\x07\x08")
        unsigned = bytearray(raw[:descriptor] + raw[descriptor + 4 :])
        struct.pack_into("<I", unsigned, len(unsigned) - 6, directory - 4)
        self.assertEqual(self.read(bytes(unsigned)), self.measured)

    def test_partial_input_is_evidence_but_blank_worksheet_is_rejected(self):
        header, row, *_ = _cells(self.original[_SHEET])
        row[-2] = "0"
        limits_only = _sheet_bytes([header, row])
        self.assertEqual(self.read(self.package(limits_only)), limits_only)
        row[-2] = ""
        row[-3] = "32"
        actual_only = _sheet_bytes([header, row])
        self.assertEqual(self.read(self.package(actual_only)), actual_only)
        blank_packages = [
            self.reference,
            self.package(_sheet_bytes([header])),
            self.package(self.original[_SHEET]),
        ]
        for raw in blank_packages:
            with self.assertRaisesRegex(ValueError, "reading or limit"):
                self.read(raw)

    def test_other_members_must_match_including_manifest_and_mounting(self):
        files = _members(self.pin_reference)
        files[_SHEET] = self.measured
        for name, data in files.items():
            if name == _SHEET:
                continue
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "unchanged"):
                changed = dict(files)
                changed[name] = data[:-1] + bytes([data[-1] ^ 1])
                self.read(_archive(changed.items()), reference=self.pin_reference)

    def test_flat_unique_member_names_are_required(self):
        unchanged = [(name, data) for name, data in self.original.items() if name != _SHEET]
        valid = unchanged + [(_SHEET, self.measured)]
        cases = {
            "missing worksheet": unchanged,
            "added file": valid + [("extra.csv", b"extra")],
            "renamed": unchanged + [("observations.csv", self.measured)],
            "path": unchanged + [("../inspection.csv", self.measured)],
            "Windows path": unchanged + [("nested\\inspection.csv", self.measured)],
            "directory": unchanged + [("inspection.csv/", self.measured)],
            "duplicate accounting for exact count": valid[1:] + [valid[1]],
        }
        for case, files in cases.items():
            with self.subTest(case=case), self.assertRaises(ValueError):
                self.read(_archive(files))

    def test_unsupported_or_unsafe_zip_entries_are_rejected(self):
        packages = {
            "symlink": self.package(attributes={_SHEET: (stat.S_IFLNK | 0o777) << 16}),
            "directory": self.package(attributes={_SHEET: 0x10}),
            "Windows reparse point": self.package(attributes={_SHEET: 0x400}),
            "fifo": self.package(attributes={_SHEET: (stat.S_IFIFO | 0o644) << 16}),
            "extra field": self.package(extra=struct.pack("<HH", 0x7075, 0)),
            "compression": self.package(method=zipfile.ZIP_BZIP2),
        }
        raw = self.package()
        entry, _, central = _layout(raw, _SHEET)
        for case, flag in (("encryption", 1), ("strong encryption", 64)):
            data = bytearray(raw)
            struct.pack_into("<H", data, entry.header_offset + 6, flag)
            struct.pack_into("<H", data, central + 8, flag)
            packages[case] = bytes(data)
        for case, package in packages.items():
            with self.subTest(case=case), self.assertRaises(ValueError):
                self.read(package)

    def test_crc_inconsistent_headers_and_bad_deflate_end_are_rejected(self):
        raw = self.package()
        entry, directory, central = _layout(raw, _SHEET)
        bad_crc = bytearray(raw)
        for offset in (entry.header_offset + 14, central + 16):
            struct.pack_into("<I", bad_crc, offset, entry.CRC ^ 1)
        bad_local_name = bytearray(raw)
        bad_local_name[entry.header_offset + 30] = ord("X")
        bad_offset = bytearray(raw)
        struct.pack_into("<I", bad_offset, central + 42, 0xFFFFFFFF)
        bad_count = bytearray(raw)
        struct.pack_into("<2H", bad_count, len(raw) - 14, 1, 1)
        compressed = raw[directory - entry.compress_size : directory]
        bad_descriptor = bytearray(self.package(streaming=True))
        _, stream_directory, _ = _layout(bad_descriptor, _SHEET)
        self.assertEqual(bad_descriptor[stream_directory - 16 : stream_directory - 12], b"PK\x07\x08")
        bad_descriptor[stream_directory - 12] ^= 1
        packages = {
            "CRC": bytes(bad_crc),
            "local name": bytes(bad_local_name),
            "out-of-range local header": bytes(bad_offset),
            "false member count": bytes(bad_count),
            "bad streaming descriptor": bytes(bad_descriptor),
            "truncated ZIP": raw[:-1],
            "trailing ZIP junk": raw + b"junk",
            "truncated deflate": _replace_final_deflate(raw, compressed[:-1]),
            "deflate junk": _replace_final_deflate(raw, compressed + b"x"),
            "second deflate stream": _replace_final_deflate(raw, compressed + _raw_deflate(b"second")),
            "size spoof": _replace_final_deflate(raw, _raw_deflate(self.measured + b"x" * 250000)),
            "worksheet larger than cap": self.package(b"x" * (inspection.MAX_BYTES + 1)),
        }
        for case, package in packages.items():
            with self.subTest(case=case), self.assertRaises(ValueError):
                self.read(package)
        with patch.object(returned, "MAX_BYTES", len(raw) - 1):
            with self.assertRaisesRegex(ValueError, "at most"):
                self.read(raw)

    def test_old_return_points_to_the_selected_revision_and_comparison(self):
        with self.assertRaisesRegex(ValueError, "revision and comparison"):
            self.read(raw=self.stale)

    def test_stale_package_spec_and_malformed_measurements_are_rejected(self):
        cases = {
            "prior reference": dict(reference=self.stale),
            "prior returned archive": dict(raw=self.stale),
            "pin attachment dropped": dict(reference=self.pin_reference),
            "different revision": dict(revision=3),
            "different digest": dict(digest="0" * 64),
            "wrong dimensions with identical openings": dict(spec=dict(_FLANGE, diameter=82)),
            "no inspection worksheet": dict(
                reference=self.no_sheet,
                digest=self.blank_digest,
                spec=dict(kind="flange", diameter=40, thickness=4),
            ),
        }
        for case, args in cases.items():
            with self.subTest(case=case), self.assertRaises(ValueError):
                self.read(**args)
        for field, value in ((0, "1"), (1, "f" * 64), (4, "33"), (5, "=32"), (5, "NaN"), (6, "32.02")):
            rows = _cells(self.measured)
            rows[1][field] = value
            with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, "CSV line 2"):
                self.read(self.package(_sheet_bytes(rows)))

    def test_completed_return_does_not_pass_the_original_package_check(self):
        altered = {**self.original, _SHEET: self.measured}
        raw = handoff._archive(altered)
        self.assertEqual(self.read(raw), self.measured)
        self.assertEqual(handoff.verify(self.reference, 2, self.digest)["version"], 1)
        with self.assertRaises(ValueError):
            handoff.verify(raw, 2, self.digest)
