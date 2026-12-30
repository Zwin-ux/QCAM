"""Path-free, unverified review declarations. No runtime or evidence-tier selection."""
import hashlib
import json
import re
import unicodedata

_MAX_BYTES = 64 * 1024
_SHA256 = re.compile(r"[0-9a-f]{64}")
_PRODUCTS = ("FUS", "MC", "SWC", "HSM", "FC")
_FAMILIES = ("NGC", "CHC")
_KEYS = {
    "artifact": {"kind", "raw_sha256", "revision_sha256", "setup_sha256"},
    "source": {"schema", "product", "build", "edition", "host", "post_id", "post_revision",
               "post_family", "post_sha256", "settings_sha256", "origin"},
    "target": {"schema", "revision", "model", "family", "release", "configuration_sha256",
               "options_sha256", "initial_state_sha256"},
}


class ProvenanceError(ValueError):
    """A fixed diagnostic that contains no imported strings or filesystem details."""


def _require(ok):
    if not ok:
        raise ProvenanceError("Invalid review context.")


def _object(pairs):
    out = {}
    for key, value in pairs:
        _require(key not in out)
        out[key] = value
    return out


def _reject_number(_):
    raise ProvenanceError("Invalid review context number.")


def _digest(value):
    _require(type(value) is str and _SHA256.fullmatch(value))


def _text(value):
    _require(type(value) is str and 0 < len(value) <= 128 and value == value.strip())
    # Check compatibility forms too, without changing the spelling or digest.
    for text in (value, unicodedata.normalize("NFKC", value)):
        _require(all(ch.isalnum() or unicodedata.category(ch).startswith("M")
                     or ch in " ._-+()#" for ch in text))
        _require(any(ch.isalnum() for ch in text))
        _require(".." not in text and not text.startswith("."))
        # Reject bare links and dotted filenames, retaining numeric build suffixes.
        _require(not re.search(r"[\w-]\.(?!(?:py|cps)\Z)[^\W\d_]{2,}\b", text))
        _require(not re.search(r"\bwww\.", text, re.I))


def _validate(m):
    _require(type(m) is dict and m.keys() == {"schema", *_KEYS})
    _require(m["schema"] == "qcam.review-context/1")
    for group, fields in _KEYS.items():
        _require(type(m[group]) is dict and m[group].keys() == fields)
        for key, value in m[group].items():
            if key.endswith("_sha256") and value is not None:
                _digest(value)
    a, s, t = m["artifact"], m["source"], m["target"]
    _require(a["kind"] in ("program", "step"))
    _digest(a["raw_sha256"])
    if a["kind"] == "step":
        _require(a["revision_sha256"] is None and a["setup_sha256"] is None)
    _require(s["schema"] == "qcam.cam-source/1" and s["origin"] in ("unknown", "declared"))
    _require(s["product"] in (None, *_PRODUCTS) and s["post_family"] in (None, *_FAMILIES))
    _require(t["schema"] == "qcam.control-profile/1")
    _require(type(t["revision"]) is int and t["revision"] == 1)
    _require(t["model"] in (None, "VF-2SS") and t["family"] in (None, *_FAMILIES))
    for value in (s["build"], s["edition"], s["host"], s["post_id"], s["post_revision"], t["release"]):
        if value is not None:
            _text(value)
    if s["post_family"] and t["family"] and s["post_family"] != t["family"]:
        raise ProvenanceError("Declared post and target control families disagree.")


def validate_manifest(data: bytes, artifact_sha256: str) -> dict:
    """Parse a bounded declaration and bind it to the caller's original byte digest."""
    _require(type(data) is bytes and len(data) <= _MAX_BYTES)
    _digest(artifact_sha256)
    try:
        m = json.loads(data.decode("utf-8"), object_pairs_hook=_object,
                       parse_constant=_reject_number, parse_float=_reject_number)
    except (ValueError, RecursionError):
        raise ProvenanceError("Invalid review context JSON.") from None
    _validate(m)
    if m["artifact"]["raw_sha256"] != artifact_sha256:
        raise ProvenanceError("Review context belongs to a different artifact.")
    return m


def review_digest(manifest: dict) -> str:
    """Canonical declaration identity, independent of object order and whitespace."""
    _validate(manifest)
    payload = json.dumps(manifest, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def row_id(manifest: dict) -> str | None:
    """Return only an explicitly declared pair. The post cannot fill in the target."""
    _validate(manifest)
    product = manifest["source"]["product"]
    target = manifest["target"]
    if not (product and target["model"] and target["family"]):
        return None
    return product + "-" + {"NGC": "N", "CHC": "C"}[target["family"]]


def evidence_status(manifest: dict) -> dict:
    """Missing keys use stable dotted names. STEP has no program revision or setup."""
    _validate(manifest)
    missing = []
    for group in _KEYS:
        for field, value in manifest[group].items():
            if group == "artifact" and manifest[group]["kind"] == "step":
                continue
            if value is None or (field == "origin" and value == "unknown"):
                missing.append(f"{group}.{field}")
    return dict(producer_tier="E0", reference_tier="E0", applicability="unknown",
                outcome="unverified", missing=sorted(missing))
