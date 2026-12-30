"""Portable original STEP and replay evidence for a single plate edit."""

from dataclasses import dataclass, field
import json
from pathlib import Path
import subprocess

from . import bore_revision, part, part_review, plate_edit, setup_project
from .cutter_library import CutterLibrary
from .simulation import Study, simulate


_HEADER_LIMIT = 16_384
MAX_BYTES = _HEADER_LIMIT + 1 + setup_project.STEP_LIMIT
_VERSIONS = dict(schema="qcam.plate/1", rebuild="plate_edit/1", configuration="default")
_HEADER_FIELDS = {*_VERSIONS, "source", "revision", "header_sha256"}
_SOURCE_FIELDS = {"name", "unit", "size"}


@dataclass(frozen=True, slots=True)
class PlateProject:
    source: setup_project.Body
    study: Study
    index: int
    result: tuple[setup_project.Body, Study, int]
    _revision: str = field(repr=False)

    @property
    def record(self) -> dict:
        return json.loads(self._revision)


def _canonical(value):
    return bore_revision._canonical(value).encode("ascii")


def _source_fields(meta, size):
    setup_project.require(type(meta) is dict and meta.keys() == _SOURCE_FIELDS,
                          "Invalid plate source metadata.")
    name = setup_project.label(meta["name"], 255)
    setup_project.require(Path(name).suffix.lower() in (".step", ".stp"),
                          "The plate source must have a STEP basename.")
    setup_project.require(type(meta["unit"]) is str and meta["unit"] in setup_project.SOURCES,
                          "Unsupported plate source unit.")
    setup_project.require(type(meta["size"]) is int and meta["size"] == size
                          and 0 < size <= setup_project.STEP_LIMIT,
                          "Invalid plate source length.")


def _check_body(body, meta, revision):
    setup_project.require(not body.assembly_v2 and "components" not in body.mesh,
                          "A portable plate project requires one solid.")
    setup_project.require(body.key == "step:" + revision["source"]
                          and body.index.geometry_digest == revision["geometry"]
                          and body.mesh["units"] == meta["unit"],
                          "The plate source identity, units or indexed geometry changed.")


def pack(source, record) -> bytes:
    """Pack original STEP bytes and a caller-verified revision for later replay."""
    try:
        setup_project.require(isinstance(source, setup_project.Body)
                              and type(source.raw) is bytes, "Choose an original STEP body.")
        meta = dict(name=source.name, unit=source.mesh["units"], size=len(source.raw))
        _source_fields(meta, len(source.raw))
        revision = bore_revision.inspect_record(bore_revision.dumps(record))
        _check_body(source, meta, revision)
        setup_project.require(setup_project.digest(source.raw) == revision["source"]
                              and part_review.index_part(source.mesh, source.key).geometry_digest
                              == revision["geometry"], "The original STEP or indexed geometry changed.")
        header = dict(_VERSIONS, source=meta, revision=revision)
        header["header_sha256"] = setup_project.digest(_canonical(header))
        encoded = _canonical(header)
        setup_project.require(len(encoded) <= _HEADER_LIMIT, "Plate project header exceeds the limit.")
        return b"".join((encoded, b"\n", source.raw))
    except (AttributeError, IndexError, KeyError, TypeError, OverflowError, RecursionError):
        raise ValueError("Invalid plate project source or revision.") from None


def _unpack(data):
    setup_project.require(type(data) is bytes and 0 < len(data) <= MAX_BYTES,
                          "Invalid plate project length.")
    end = data.find(b"\n", 0, _HEADER_LIMIT + 1)
    setup_project.require(end > 0, "Expected a bounded plate project header.")
    encoded = data[:end]
    header = json.loads(encoded.decode("ascii"), object_pairs_hook=setup_project._unique)
    setup_project.require(type(header) is dict and header.keys() == _HEADER_FIELDS,
                          "Unexpected plate project fields.")
    setup_project.require(all(header[key] == version for key, version in _VERSIONS.items()),
                          "Unsupported plate project version or configuration.")
    setup_project.require(_canonical(header) == encoded, "Plate project header is not canonical.")
    checksum = header.pop("header_sha256")
    setup_project.require(checksum == setup_project.digest(_canonical(header)),
                          "Plate project header checksum mismatch.")
    meta = header["source"]
    _source_fields(meta, len(data) - end - 1)
    revision_text = bore_revision._canonical(header["revision"])
    revision = bore_revision.inspect_record(revision_text)
    raw = data[end + 1:]
    setup_project.require(setup_project.digest(raw) == revision["source"],
                          "Embedded STEP checksum mismatch.")
    return meta, revision, revision_text, raw


def restore(data, library, reader, cancel) -> PlateProject:
    """Import the embedded STEP and verify the revision through a fresh rebuild."""
    try:
        meta, revision, revision_text, raw = _unpack(data)
        setup_project.require(isinstance(library, CutterLibrary)
                              and library.sha256 == revision["library"],
                              "Connect the original Fusion library to reopen this plate.")
        part._cancelled(cancel)
        source = setup_project._body(meta["name"], raw, reader, cancel)
        _check_body(source, meta, revision)
        study = simulate(source, library)
        index, diameter = bore_revision.target(revision_text, study)
        child, updated, relocated, receipt = plate_edit.rebuild(
            source, study, index, diameter, reader, cancel
        )
        record = bore_revision.reopen(revision_text, receipt, study, updated)
        part._cancelled(cancel)
        return PlateProject(source, study, index, (child, updated, relocated),
                            bore_revision.dumps(record))
    except part.PartError as error:
        raise ValueError(error.message) from None
    except (OSError, subprocess.SubprocessError, AttributeError, KeyError, TypeError,
            ArithmeticError, IndexError, RecursionError):
        raise ValueError("Cannot verify the plate project. Check the original library and reader.") from None
