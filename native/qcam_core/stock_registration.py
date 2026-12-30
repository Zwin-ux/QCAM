"""Identity and placement only. Reopening always measures the original STEP pair."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re

from . import part as step_model
from . import setup_project, solid_difference, stock_comparison


MAX_BYTES = 1024
EXTENSION = ".qstock"
_SCHEMA = "qcam.stock-registration/1"
_FRAME = "part-model/exported-stock-translation"
_UNITS = "mm"
_HASH = re.compile(r"[0-9a-f]{64}")
_INVALID_RECORD = "Stock registration format or checksum is invalid."
_IDENTITY_FIELDS = frozenset({"step_sha256", "geometry_sha256"})


@dataclass(frozen=True, slots=True)
class Identity:
    step_sha256: str
    geometry_sha256: str


@dataclass(frozen=True, slots=True)
class Registration:
    part: Identity
    stock: Identity
    offset_mm: tuple[float, float, float]

    def __post_init__(self):
        _check_identities(self.part, self.stock)
        if type(self.offset_mm) is not tuple or len(self.offset_mm) != 3:
            raise ValueError("Stock registration needs three XYZ coordinates.")
        texts = tuple(axis_text(value) for value in self.offset_mm)
        offset = tuple(setup_project.from_field(text, _UNITS) for text in texts)
        object.__setattr__(self, "offset_mm", offset)


@dataclass(frozen=True, slots=True)
class Restored:
    part: setup_project.Body
    stock: setup_project.Body
    comparison: stock_comparison.Comparison


class SaveUnconfirmedError(ValueError):
    """Publication occurred, but the destination could not be verified."""


def axis_text(value: float) -> str:
    """Return fixed millimetre field text with an exact float round-trip."""
    value = setup_project.numeric(value)
    text = f"{value:.10f}".rstrip("0").rstrip(".") if value else "0"
    if setup_project.from_field(text, _UNITS) != value:
        raise ValueError("Stock registration requires exactly representable XYZ field values.")
    return text


def _check_identities(part: Identity, stock: Identity) -> None:
    for identity in (part, stock):
        if type(identity) is not Identity or any(
                type(value) is not str or _HASH.fullmatch(value) is None
                for value in (identity.step_sha256, identity.geometry_sha256)):
            raise ValueError(_INVALID_RECORD)
    if part.step_sha256 == stock.step_sha256:
        raise ValueError("Part and Stock must have different STEP fingerprints.")


def _canonical(data) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _encode(record: Registration) -> bytes:
    def fingerprints(identity):
        return {"step_sha256": identity.step_sha256, "geometry_sha256": identity.geometry_sha256}

    payload = {
        "schema": _SCHEMA, "frame": _FRAME, "units": _UNITS,
        "part": fingerprints(record.part), "stock": fingerprints(record.stock),
        "offset": [axis_text(value) for value in record.offset_mm],
    }
    return _canonical({"payload": payload, "sha256": sha256(_canonical(payload)).hexdigest()}) + b"\n"


def _reject_number(_):
    raise ValueError(_INVALID_RECORD)


def _identity(data) -> Identity:
    if type(data) is not dict or data.keys() != _IDENTITY_FIELDS:
        raise ValueError(_INVALID_RECORD)
    return Identity(data["step_sha256"], data["geometry_sha256"])


def parse(raw: bytes) -> Registration:
    """Validate the bounded canonical envelope without opening any files."""
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_BYTES or not raw.endswith(b"\n"):
        raise ValueError(_INVALID_RECORD)
    if any(byte < 32 or byte > 126 for byte in raw[:-1]):
        raise ValueError(_INVALID_RECORD)

    try:
        data = json.loads(raw.decode("ascii"), object_pairs_hook=setup_project._unique,
                          parse_int=_reject_number, parse_float=_reject_number,
                          parse_constant=_reject_number)
    except (ValueError, RecursionError):
        raise ValueError(_INVALID_RECORD) from None
    if type(data) is not dict or data.keys() != {"payload", "sha256"}:
        raise ValueError(_INVALID_RECORD)
    payload = data["payload"]
    if type(payload) is not dict or payload.keys() != {"schema", "frame", "units", "part", "stock", "offset"}:
        raise ValueError(_INVALID_RECORD)
    if (payload["schema"], payload["frame"], payload["units"]) != (_SCHEMA, _FRAME, _UNITS):
        raise ValueError("Stock registration version, coordinate frame or units are unsupported.")
    offset = payload["offset"]
    if type(offset) is not list or len(offset) != 3 or any(type(text) is not str for text in offset):
        raise ValueError(_INVALID_RECORD)
    record = Registration(_identity(payload["part"]), _identity(payload["stock"]),
                          tuple(setup_project.from_field(text, _UNITS) for text in offset))
    if _encode(record) != raw:
        raise ValueError(_INVALID_RECORD)
    return record


def _body_identity(body: setup_project.Body, role: str, cancel=None) -> Identity:
    try:
        evidence, _ = solid_difference._evidence(body, cancel)
    except solid_difference._INVALID as error:
        if isinstance(error, solid_difference.DifferenceError) and error.code == "cancelled":
            raise
        raise ValueError(f"{role} must be a current verified single-solid STEP.") from None
    # The evidence key comes from the raw byte hash and a freshly rebuilt index.
    return Identity(evidence["key"][5:], evidence["geometry"])


def _matches(part, stock, comparison, offset):
    return (type(comparison) is stock_comparison.Comparison
            and type(comparison.difference) is solid_difference.Result
            and comparison.offset == offset
            and solid_difference.matches(part, stock, comparison.difference, offset=offset))


def pack(part, stock, comparison, *, offset_mm) -> bytes:
    """Capture settings for a current accepted comparison of these snapshots."""
    if type(comparison) is not stock_comparison.Comparison:
        raise ValueError("Compare the current Part and Stock before saving a registration.")
    record = Registration(_body_identity(part, "Part"), _body_identity(stock, "Stock"), offset_mm)
    if not _matches(part, stock, comparison, record.offset_mm):
        raise ValueError("The measured comparison does not match the current Part, Stock and XYZ.")
    return _encode(record)


def _require_part(record, part, cancel=None):
    if type(record) is not Registration:
        raise ValueError(_INVALID_RECORD)
    if _body_identity(part, "Part", cancel) != record.part:
        raise ValueError("Part does not match this registration. Open the original STEP in CAM.")


def require_part(record: Registration, part: setup_project.Body) -> None:
    """Preflight the active Part before asking for the Stock file."""
    _require_part(record, part)


def _path(path: Path, suffixes: tuple[str, ...], message: str) -> Path:
    try:
        path = Path(path)
        encoded = os.fsencode(path)
    except (TypeError, ValueError):
        raise ValueError(message) from None
    if not path.is_absolute() or path.suffix.lower() not in suffixes or b"\0" in encoded:
        raise ValueError(message)
    return path


def remeasure(record: Registration, part: setup_project.Body, stock_path: Path, reader, cancel) -> Restored:
    """Reimport both sources and measure their registered pose in the isolated reader."""
    solid_difference._cancelled(cancel)
    _require_part(record, part, cancel)
    stock_path = _path(stock_path, (".step", ".stp"), "Choose an absolute Stock STEP path.")
    solid_difference._cancelled(cancel)
    try:
        fresh_part = setup_project._body(part.name, part.raw, reader, cancel)
    except step_model.PartError as error:
        if error.code == "cancelled":
            raise
        raise ValueError(f"Active Part STEP import failed. {error.message}") from None
    except OSError as error:
        raise OSError(error.errno, "Could not reimport the active Part STEP.") from None
    solid_difference._cancelled(cancel)
    if (fresh_part is part or _body_identity(fresh_part, "Part", cancel) != record.part
            or fresh_part.raw != part.raw):
        raise ValueError("Part geometry changed on reimport. Open the original STEP in CAM.")

    solid_difference._cancelled(cancel)
    try:
        stock = setup_project.import_step(stock_path, reader, cancel)
    except step_model.PartError as error:
        if error.code == "cancelled":
            raise
        raise ValueError(f"Stock STEP import failed. {error.message}") from None
    except OSError as error:
        raise OSError(error.errno, "Could not read the Stock STEP. Choose the original file.") from None
    except setup_project.SetupError:
        raise ValueError("Could not import the Stock STEP. Choose the original file.") from None
    solid_difference._cancelled(cancel)
    if _body_identity(stock, "Stock", cancel) != record.stock:
        raise ValueError("Stock STEP differs from this registration. Choose the original file.")

    solid_difference._cancelled(cancel)
    offset = record.offset_mm
    comparison = stock_comparison.assess(fresh_part, stock, reader, cancel, offset=offset)
    solid_difference._cancelled(cancel)
    if not _matches(fresh_part, stock, comparison, offset):
        raise solid_difference.DifferenceError("invalid_result")
    solid_difference._cancelled(cancel)
    if not _matches(part, stock, comparison, offset):
        raise ValueError("The active Part changed during comparison. Open the original STEP in CAM.")

    solid_difference._cancelled(cancel)
    try:
        latest_stock = setup_project.read_bounded(stock_path, setup_project.STEP_LIMIT)
    except OSError as error:
        raise OSError(error.errno, "Could not confirm the Stock STEP after measurement.") from None
    except setup_project.SetupError:
        raise ValueError("Could not confirm the Stock STEP after measurement.") from None
    if latest_stock != stock.raw:
        raise ValueError("Stock STEP changed during comparison. Choose the original file.")
    solid_difference._cancelled(cancel)
    return Restored(fresh_part, stock, comparison)


def _registration_path(path: Path) -> Path:
    return _path(path, (EXTENSION,), "Choose an absolute .qstock path.")


def read(path: Path) -> bytes:
    """Read the explicitly selected sidecar as one bounded regular-file snapshot."""
    try:
        return setup_project.read_bounded(_registration_path(path), MAX_BYTES)
    except OSError as error:
        raise OSError(error.errno, "Could not read the stock registration file.") from None


def write(path: Path, raw: bytes) -> tuple[int, ...]:
    """Confirm the published file and bytes, then return its post-link stamp."""
    path = _registration_path(path)
    parse(raw)
    try:
        identity = setup_project._write_snapshot(path, raw, None, MAX_BYTES, return_identity=True)
    except OSError as error:
        raise OSError(error.errno, "Could not confirm publication of the stock registration.") from None
    try:
        stamp = step_model._stamp(path.lstat())
        confirmed = (stamp[:2] == identity and read(path) == raw
                     and step_model._stamp(path.lstat()) == stamp)
    except (OSError, ValueError):
        confirmed = False
    if not confirmed:
        # A committed file may already exist. Never remove it on uncertainty.
        raise SaveUnconfirmedError("Save could not be confirmed. Check the destination or choose a new name.")
    return stamp
