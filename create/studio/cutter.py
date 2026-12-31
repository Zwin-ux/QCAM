"""Run the sealed N48 nominal cutter comparison on local byte snapshots."""

from hashlib import sha256
from io import BytesIO
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import select
import signal
import stat
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import zipfile


ROOT = Path(__file__).resolve().parents[1]
SOURCE_SHA256 = "96991e0355a1926bfa0bc3f2bc7e51810d07405ac86045504f6259399ad7a8b4"
MAX_LIBRARY = 8 * 1024 * 1024  # Sealed N48 Fusion library limit.
MAX_STEP = 3 * 1024 * 1024  # Desktop verified-artifact limit.
_MAX_ARCHIVE = 32 * 1024 * 1024
_MAX_REPORT = 4 * 1024 * 1024
_REQUEST = struct.Struct(">4sBII")
_MAGIC = b"QCC1"
_SUFFIXES = (".tools", ".json")
_ANALYSIS_TIMEOUT = 45
_INPUT_TIMEOUT = 15
_CANCELLED = False

_SHA = re.compile(r"[0-9a-f]{64}")
_GUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_KEY = re.compile(r"(?:feature|slot):[0-9]{1,6}")
_LINE = re.compile(r"[A-Za-z0-9 .,()+·-]{1,180}")
_SCOPE = "Local nominal volumes assume each opening starts filled. Other faces are unassessed."
_FIELDS = frozenset(
    {
        "feature",
        "feature_key",
        "kind",
        "status",
        "nominal_mm3",
        "remaining_mm3",
        "reason",
        "tool_guid",
        "row",
        "ties",
        "holder_available",
        "holder_issue",
    }
)
_FRAME = frozenset({"center_mm", "axis", "depth_mm"})
_SUPPORTED_KINDS = frozenset({"Through hole", "Blind hole", "Through slot", "Blind slot", "Pocket"})
_ISSUE = "Could not verify the nominal cutter coverage result."
_INPUT_ERROR = "Choose a verified STEP model and a Fusion tool library within the size limits."
_READER_ERROR = "A trusted local Create Mill STEP reader is required for cutter coverage."
_SOURCE_ERROR = "The verified local N48 cutter analyzer is unavailable."
_NATIVE_ERROR = "Check the single solid STEP model and Fusion library before trying cutter coverage."


class _Unavailable(Exception):
    """Fixed user-facing worker errors."""


class _Cancelled(Exception):
    pass


class _TimedOut(Exception):
    pass


def archive_path():
    return ROOT / "analysis" / "QCAM-N48-Source.zip"


def request(step, library, suffix):
    """Encode one model and library in the worker's bounded binary envelope."""
    if (
        type(step) is not bytes
        or not 0 < len(step) <= MAX_STEP
        or type(library) is not bytes
        or not 0 < len(library) <= MAX_LIBRARY
        or type(suffix) is not str
        or suffix not in _SUFFIXES
    ):
        raise ValueError(_INPUT_ERROR)
    return _REQUEST.pack(_MAGIC, _SUFFIXES.index(suffix), len(step), len(library)) + step + library


def _unpack(raw):
    if len(raw) < _REQUEST.size:
        raise ValueError(_INPUT_ERROR)
    magic, code, step_size, library_size = _REQUEST.unpack_from(raw)
    offset = _REQUEST.size + step_size
    if (
        magic != _MAGIC
        or code >= len(_SUFFIXES)
        or not 0 < step_size <= MAX_STEP
        or not 0 < library_size <= MAX_LIBRARY
        or len(raw) != offset + library_size
    ):
        raise ValueError(_INPUT_ERROR)
    return raw[_REQUEST.size : offset], raw[offset:], _SUFFIXES[code]


def _is_text(value, pattern):
    return type(value) is str and pattern.fullmatch(value) is not None


def _require(condition):
    if not condition:
        raise ValueError(_ISSUE)


def _fields(record, names):
    return type(record) is dict and record.keys() == names


def _number(value, low=-1e18, high=1e18):
    return type(value) in (int, float) and low <= value <= high


def _count(value, low=0, high=10000):
    return type(value) is int and low <= value <= high


def _vector(values):
    return type(values) is list and len(values) == 3 and all(_number(value) for value in values)


def _payload_dimensions(record, kind, status):
    required = _FIELDS | _FRAME
    if kind in ("Through hole", "Blind hole"):
        required |= {"diameter_mm"}
        _require(_number(record.get("diameter_mm"), 0) and record["diameter_mm"] > 0)
    else:
        required |= {"width_mm", "length_mm"}
        width, length = record.get("width_mm"), record.get("length_mm")
        _require(_number(width, 0) and _number(length, 0) and 0 < width <= length)
        if kind in ("Through slot", "Blind slot"):
            _require(width < length)
        if kind == "Pocket":
            required |= {"radius_mm", "pocket_residual"}
            _require(_number(record.get("radius_mm"), 0, width / 2))
            split = record.get("pocket_residual")
            if status == "unresolved":
                _require(split is None)
            else:
                _require(
                    _fields(split, {"reach_mm", "depth_gap_mm", "radius_mm", "depth_mm3", "corners_mm3"})
                    and all(_number(value, 0) for value in split.values())
                )
                _require(
                    math.isclose(
                        split["depth_mm3"] + split["corners_mm3"],
                        record["remaining_mm3"],
                        rel_tol=1e-9,
                        abs_tol=1e-12,
                    )
                )
        if kind == "Through slot" and status == "full":
            required |= {"slot_sweep"}
            sweep = record.get("slot_sweep")
            _require(
                _fields(sweep, {"mode", "center_offset_mm"})
                and sweep["mode"] in ("straight", "offset")
                and _number(sweep["center_offset_mm"], 0)
                # Full N48 offset sweeps need a cutter at least half the slot width.
                and sweep["center_offset_mm"] <= width / 4
                and (sweep["mode"] == "straight") == (sweep["center_offset_mm"] == 0)
            )
    _require(
        _fields(record, required)
        and _vector(record["center_mm"])
        and _vector(record["axis"])
        and abs(math.hypot(*record["axis"]) - 1) <= 1e-8
        and _number(record["depth_mm"], 0)
        and record["depth_mm"] > 0
    )


def _feature(record, index):
    _require(type(record) is dict and _FIELDS <= record.keys())
    kind, status = record["kind"], record["status"]
    _require(
        _count(record["feature"], index, index)
        and _is_text(record["feature_key"], _KEY)
        and type(kind) is str
        and kind in _SUPPORTED_KINDS | {"Bore segment"}
        and status in ("full", "partial", "unresolved", "unsupported")
    )
    assigned = status in ("full", "partial")
    if assigned:
        _require(
            _count(record["row"], 1)
            and _count(record["ties"], 1)
            and _is_text(record["tool_guid"], _GUID)
            and type(record["holder_available"]) is bool
            and (
                record["holder_issue"] is None
                if record["holder_available"]
                else _is_text(record["holder_issue"], _LINE)
            )
        )
    else:
        _require(
            all(record[key] is None for key in ("row", "tool_guid", "holder_available", "holder_issue"))
            and _count(record["ties"], 0, 0)
        )

    _require(record["reason"] is None if status == "full" else _is_text(record["reason"], _LINE))
    nominal, remaining = record["nominal_mm3"], record["remaining_mm3"]
    if status == "unsupported":
        _require(_fields(record, _FIELDS) and nominal is None and remaining is None)
        return
    _require(
        kind in _SUPPORTED_KINDS and _number(nominal, 0) and nominal > 0 and _number(remaining, 0, nominal)
    )
    if status == "full":
        _require(remaining == 0)
    elif status == "unresolved":
        _require(remaining == nominal)
    else:
        _require(kind == "Pocket" and remaining > 0)
    _payload_dimensions(record, kind, status)


def validate_report(report, step_sha256, library_sha256):
    """Check the complete N48 analyze object against the two expected sources."""
    _require(_is_text(step_sha256, _SHA) and _is_text(library_sha256, _SHA))
    _require(
        _fields(
            report,
            {
                "command",
                "features",
                "length_unit",
                "volume_unit",
                "scope",
                "sources_sha256",
                "unclassified_faces",
            },
        )
    )
    _require(
        report["command"] == "analyze"
        and report["length_unit"] == "mm"
        and report["volume_unit"] == "mm3"
        and report["scope"] == _SCOPE
        and _count(report["unclassified_faces"], high=8000)
    )
    sources, features = report["sources_sha256"], report["features"]
    _require(
        _fields(sources, {"part", "library", "geometry"})
        and sources["part"] == step_sha256
        and sources["library"] == library_sha256
        and _is_text(sources["geometry"], _SHA)
        and type(features) is list
        and len(features) <= 8000
    )
    keys = set()
    for index, row in enumerate(features, 1):
        _feature(row, index)
        key = row["feature_key"]
        _require(key not in keys)
        keys.add(key)


def _verified_reader():
    if "QCAM_READER_PYTHON" in os.environ:
        candidate = os.environ["QCAM_READER_PYTHON"]
    else:
        try:
            from engine import desktop
        except ImportError:
            raise _Unavailable(_READER_ERROR) from None
        candidate = desktop.local_python()
    if not candidate:
        raise _Unavailable(_READER_ERROR)
    path = Path(candidate)
    try:
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError()
        target = path.resolve(strict=True)
        current_user = os.getuid()
        for parent in set(path.parents) | set(target.parents):
            info = parent.stat()
            public_temp = info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid not in (0, current_user)
                or (info.st_mode & 0o022 and not public_temp)
            ):
                raise ValueError()
        info = target.stat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid not in (0, current_user)
            or info.st_mode & 0o022
            or not os.access(path, os.X_OK)
        ):
            raise ValueError()
    except (OSError, RuntimeError, ValueError):
        raise _Unavailable(_READER_ERROR) from None
    # Keep the venv entry point. Its resolved binary alone would lose venv metadata.
    return str(path)


def _extract_source(destination):
    try:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(archive_path(), flags), "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MAX_ARCHIVE:
                raise ValueError()
            raw = source.read(_MAX_ARCHIVE + 1)
        if sha256(raw).hexdigest() != SOURCE_SHA256:
            raise ValueError()
        with zipfile.ZipFile(BytesIO(raw)) as archive:
            names = archive.read("ALLOWLIST.txt").decode("utf-8").splitlines()
            if names != archive.namelist() or names != sorted(set(names)):
                raise ValueError()
            for entry in archive.infolist():
                _checkpoint()
                name = entry.filename
                path = PurePosixPath(name)
                if (
                    not path.parts
                    or path.is_absolute()
                    or ".." in path.parts
                    or "\\" in name
                    or path.as_posix() != name
                    or stat.S_ISLNK(entry.external_attr >> 16)
                ):
                    raise ValueError()
                if path.parts[0] in {"qcam_core", "qcam_geometry", "qcam_native"} or name in {
                    "launch.py",
                    "requirements.txt",
                    "requirements-reader.txt",
                    "resources.json",
                    "tools/spindle.py",
                }:
                    target = destination.joinpath(*path.parts)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("xb") as file:
                        file.write(archive.read(entry))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        raise _Unavailable(_SOURCE_ERROR) from None


def _cancel(_signum, _frame):
    global _CANCELLED
    _CANCELLED = True


def _checkpoint(deadline=None):
    if _CANCELLED:
        raise _Cancelled()
    if deadline is None:
        return None
    delay = deadline - monotonic()
    if delay <= 0:
        raise _TimedOut()
    return min(0.1, delay)


def _read_bounded(fd, limit, deadline):
    data = bytearray()
    while len(data) <= limit:
        ready, _, _ = select.select([fd], [], [], _checkpoint(deadline))
        if ready:
            block = os.read(fd, min(64 * 1024, limit + 1 - len(data)))
            if not block:
                return bytes(data)
            data.extend(block)
    raise ValueError()


def _run_cli(command, cwd, env):
    _checkpoint()
    deadline = monotonic() + _ANALYSIS_TIMEOUT
    with subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as process:
        try:
            raw = _read_bounded(process.stdout.fileno(), _MAX_REPORT, deadline)
            while True:
                try:
                    return process.wait(timeout=_checkpoint(deadline)), raw
                except subprocess.TimeoutExpired:
                    pass
        finally:
            # The source runner and its reader stay in one process group.
            if process.returncode is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def _json_object(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError()
    return values


def _analysis(step, library, suffix, reader):
    with TemporaryDirectory(prefix="qcam-create-cutter-") as private:
        root = Path(private).resolve()
        home, tmp, source = root / "home", root / "tmp", root / "source"
        for directory in (home, tmp, source):
            directory.mkdir(mode=0o700)
        _extract_source(source)
        part_file, library_file = root / "model.step", root / ("library" + suffix)
        part_file.write_bytes(step)
        library_file.write_bytes(library)
        part_hash, library_hash = sha256(step).hexdigest(), sha256(library).hexdigest()
        command = [
            sys.executable,
            "-IB",
            str(source / "tools" / "spindle.py"),
            "analyze",
            "--part",
            str(part_file),
            "--library",
            str(library_file),
            "--part-sha256",
            part_hash,
            "--library-sha256",
            library_hash,
        ]
        env = {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "TMPDIR": str(tmp),
            "TMP": str(tmp),
            "TEMP": str(tmp),
            "XDG_CACHE_HOME": str(home / "cache"),
            "PATH": os.defpath,
            "LANG": "C",
            "QCAM_READER_PYTHON": reader,
        }
        code, data = _run_cli(command, root, env)
        result = json.loads(data, object_pairs_hook=_json_object)
        if code:
            message = result.get("error") if type(result) is dict else None
            if message == "Set QCAM_READER_PYTHON to the trusted local reader.":
                raise _Unavailable(_READER_ERROR)
            if message == "Use Python -IB and a verified QCAM checkout.":
                raise _Unavailable(_SOURCE_ERROR)
            raise _Unavailable(_NATIVE_ERROR)
        validate_report(result, part_hash, library_hash)
        return result


def main():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    os.umask(0o077)
    signal.signal(signal.SIGTERM, _cancel)
    signal.signal(signal.SIGINT, _cancel)
    try:
        try:
            raw = _read_bounded(
                sys.stdin.fileno(), _REQUEST.size + MAX_STEP + MAX_LIBRARY, monotonic() + _INPUT_TIMEOUT
            )
            step, library, suffix = _unpack(raw)
        except (ValueError, _TimedOut):
            raise _Unavailable(_INPUT_ERROR) from None
        if sys.version_info < (3, 10):
            raise _Unavailable("The local N48 cutter analyzer needs Python 3.10 or newer.")
        report = _analysis(step, library, suffix, _verified_reader())
        _checkpoint()
        result, code = {"report": report}, 0
    except _Cancelled:
        result, code = {"error": "Cutter coverage was canceled."}, 130
    except _TimedOut:
        result, code = {"error": "The cutter coverage check timed out."}, 0
    except _Unavailable as error:
        result, code = {"error": str(error)}, 0
    except (OSError, ValueError, RecursionError):
        result, code = {"error": _ISSUE}, 0
    try:
        print(json.dumps(result, separators=(",", ":"), allow_nan=False))
    except BrokenPipeError:
        return 130
    return code


if __name__ == "__main__":
    raise SystemExit(main())
