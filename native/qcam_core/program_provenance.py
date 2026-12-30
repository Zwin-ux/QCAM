"""Explicit, unverified producer metadata for one immutable Virtual Mill original."""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json

from . import setup_project
from .mill_source import MAX_BYTES as SOURCE_LIMIT, Snapshot

SCHEMA = "qcam.program-producer/1"
MAX_BYTES = 4096
LIMITS = {"producer": 80, "release": 80, "post": 80, "revision": 80,
          "settings": 240, "evidence": 160}


@dataclass(frozen=True, slots=True)
class Declaration:
    source_sha256: str
    source_bytes: int
    producer: str
    evidence: str
    release: str = ""
    post: str = ""
    revision: str = ""
    settings: str = ""

    def matches(self, snapshot: Snapshot) -> bool:
        return (type(snapshot) is Snapshot and type(snapshot.data) is bytes
                and type(self.source_bytes) is int
                and self.source_bytes == len(snapshot.data)
                and 0 < self.source_bytes <= SOURCE_LIMIT
                and self.source_sha256 == snapshot.digest == sha256(snapshot.data).hexdigest())

    def check(self, original: Snapshot):
        if not self.matches(original):
            raise ValueError("This record belongs to different original bytes.")
        for name, limit in LIMITS.items():
            value = getattr(self, name)
            try:
                setup_project.label(value, limit, optional=name not in ("producer", "evidence"))
            except ValueError:
                raise ValueError(f"Check {name}. Use up to {limit} characters without paths.") from None
            if not value.isprintable():
                raise ValueError(f"Check {name}. Enter a single line of printable text.")
        return self


def declare(original: Snapshot, *, producer, evidence, release="", post="", revision="", settings=""):
    """Unknown optional labels stay empty. Identity is derived from the loaded document."""
    return Declaration(original.digest, len(original.data), producer, evidence,
                       release, post, revision, settings).check(original)


def _encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def pack(record: Declaration, original: Snapshot) -> bytes:
    payload = dict(schema=SCHEMA, **asdict(record.check(original)))
    # The checksum detects edits. It cannot authenticate a declaration.
    payload["record_sha256"] = sha256(_encode(payload)).hexdigest()
    data = _encode(payload)
    if len(data) > MAX_BYTES:
        raise ValueError("Producer record exceeds its size limit.")
    return data


def unpack(data: bytes, original: Snapshot) -> Declaration:
    if type(data) is not bytes or not 0 < len(data) <= MAX_BYTES:
        raise ValueError("Choose a producer record up to 4 KiB.")
    try:
        payload = json.loads(data.decode("utf-8"))
        if type(payload) is not dict or set(payload) != {
                "schema", "record_sha256", "source_sha256", "source_bytes", *LIMITS}:
            raise ValueError
        record = declare(original, **{field: payload[field] for field in LIMITS})
    except (ValueError, RecursionError, OverflowError, TypeError, AttributeError):
        raise ValueError("Invalid producer record. Check the file and its labels.") from None
    if payload["source_sha256"] != original.digest or payload["source_bytes"] != len(original.data):
        raise ValueError("This record belongs to different original bytes.")
    # Canonical bytes reject duplicate fields, unsupported schema, changed text and wrong types.
    if pack(record, original) != data:
        raise ValueError("The producer record changed or uses an unsupported format.")
    return record
