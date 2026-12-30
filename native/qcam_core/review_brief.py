"""A portable, recomputable observation of one primary STEP and one inventory revision."""
from __future__ import annotations
import base64
from collections import Counter
from dataclasses import dataclass
import json
import stat
from pathlib import Path

from . import inspection, catalog, interchange, library_review as library, setup_project as core, structure

SCHEMA = "qcam.review-brief/1"
PINNED = "qcam.review-brief/2"
INSPECTED = "qcam.review-brief/3"
DRAFT = "qcam.review-draft/1"
PENDING = "qcam.review-draft/2"
LIMIT = core.LIMIT + (10 << 20)
PAIR_LIMIT = 100000
DIMENSIONS = ("width", "length", "depth", "diameter", "corner_radius")


@dataclass(frozen=True)
class Inventory:
    name: str
    raw: bytes
    mapping: bytes | None
    records: library.Library
    positions: tuple
    omissions: tuple
    mapping_sha256: str | None

    def source(self):
        return {"name": self.name, "sha256": core.digest(self.raw),
                "data": base64.b64encode(self.raw).decode("ascii"),
                "mapping": json.loads(self.mapping) if self.mapping else None}


def inventory(name, data, mapping=None):
    """Retain the selected bytes and explicit CSV decisions for cold replay."""
    core.label(name,255)
    suffix = Path(name).suffix.lower()
    core.require(type(data) is bytes and 0 < len(data) <= library.MAX_LIBRARY,
                 "Select an inventory up to 1 MiB.")
    if suffix == ".csv":
        core.require(isinstance(mapping,dict), "Confirm CSV columns, categories and units.")
        config = core._json(mapping)
        core.require(len(config) <= 2 << 20, "CSV mapping too large.")
        mapped = interchange.map_inventory(data, json.loads(config))
        records = library.read_library(mapped.normalized_bytes)
        missing = tuple((r.row,r.reason) for r in mapped.omissions)
        return Inventory(name,data,config,records,mapped.accepted_rows,missing,mapped.mapping_sha256)
    core.require(suffix == ".json" and mapping is None, "Choose a QCAM library JSON or CSV.")
    records = library.read_library(data)
    missing = tuple((r["position"], r["reason"]) for r in records.skipped)
    omitted = {pos for pos,_ in missing}
    positions = tuple(i for i in range(1,1+len(records.rows)+len(omitted)) if i not in omitted)
    return Inventory(name,data,None,records,positions,missing,None)


def observe(doc, stock=None, pin=None):
    """All facts are computed from the loaded inputs. No external lookups or scoring."""
    body = doc.primary
    mesh = body.mesh
    features = mesh["features"]
    rows = None
    source = None
    if stock:
        lib = stock.records
        source = dict(name=stock.name, source_sha256=core.digest(stock.raw),
                      normalized_sha256=lib.raw_sha256, mapping_sha256=stock.mapping_sha256,
                      library_id=lib.library_id, revision=lib.revision, units=lib.units,
                      records=[dict(id=r.id, position=pos, label=r.label, kind=r.kind,
                                    number=r.number, nominal_mm=str(r.nominal_mm))
                               for pos,r in zip(stock.positions,lib.rows.values())],
                      omissions=[dict(position=p,reason=reason) for p,reason in stock.omissions])
        if not doc.components and len(features)*len(lib.rows) <= PAIR_LIMIT:
            rows = library.coverage(mesh,body.index,lib)
    observations = []
    for i, f in enumerate(features):
        key = f"feature:{i}"
        item = body.index.items[key]
        row = rows[key] if rows is not None else None
        status = row["status"] if row else ("limit" if stock else "missing")
        observations.append(dict(key=key, label=item.label, kind=f["kind"],
            face_ids=list(item.face_ids), dimensions_mm={k:f[k] for k in DIMENSIONS if k in f},
            comparison=status, record_ids=list(row["row_ids"]) if row else [],
            basis=row["reason"] if row else ("Comparison limit exceeded." if stock else "No inventory.")))
    material = doc.material or None
    issues = []
    def add(topic, reason, keys=()):
        issues.append(dict(topic=topic, reason=reason, features=list(keys)))
    if not material and not doc.components:
        add("material","Confirm the material")
    if not stock and not doc.components:
        add("inventory","Attach the inventory revision")
    elif stock and stock.omissions:
        add("inventory","Review omitted records")
    if doc.components:
        add("geometry","Inspect the source assembly and its instances")
    elif not observations:
        add("geometry","Inspect the unclassified solid")
    for status,reason in (("none","Check unmatched dimensions"),("ambiguous","Resolve duplicate matches"),
                          ("unassessed","Inspect unassessed features"),
                          ("limit","Narrow the inventory for comparison")):
        keys = [r["key"] for r in observations if r["comparison"]==status]
        if keys:
            add("geometry",reason,keys)
    if not issues:
        add("geometry","Review nominal matches", [r["key"] for r in observations])
    revision = dict(primary=body.key, fixture=doc.fixture.key if doc.fixture else None,
                    settings=doc.settings(), inventory=source and source["source_sha256"],
                    mapping=source and source["mapping_sha256"])
    extra = {}
    if doc.components:
        revision["structure"] = body.index.geometry_digest
        extra["assembly"] = dict(**structure.summary(doc.components),nodes=doc.components,
                                 volume_basis="Sum of solids in all occurrences. Overlap is counted.")
    reference = dict(id=core.REFERENCE_ID, label=core.REFERENCE, compatibility="E0",
                     status="Unverified",scope="Informational only")
    if doc.inspection is not None:
        info = inspection.facts(doc)
        extra["inspection"] = info
        revision["inspection"] = core.digest(core._json(info))
        revision["inventory_name"] = stock.name if stock else None
        revision["fixture_name"] = doc.fixture.name if doc.fixture else None
        reference.update(id=doc.inspection.reference,
                         label=inspection.reference_caption(doc.inspection.reference))
    if pin is not None:
        core.require(isinstance(pin, catalog.Snapshot), "Choose a catalog revision.")
        revision["catalog_snapshot"] = pin.sha256
        extra["catalog"] = dict(item=pin.record(), sha256=pin.sha256,
                                scope="Descriptive snapshot only. No live status or comparison.")
    return dict(**extra, source=dict(name=body.name, sha256=body.key[5:], unit=body.unit,
                            geometry_sha256=body.index.geometry_digest),
                revision_sha256=core.digest(core._json(revision)),
                geometry=dict(size_mm=mesh["size"], bounds_mm=mesh["bounds"],
                              volume_mm3=mesh["volume"], faces=len(mesh["faces"]),
                              counts=dict(Counter(f["kind"] for f in features)), features=observations),
                material=dict(value=material,basis="setup.material" if material else "unknown"),
                inventory=source, proposal=issues,
                reference=reference,
                scope=("STEP assembly. Inventory is descriptive only." if doc.components else
                       "Primary solid. Equality of category and nominal dimension only."))


@dataclass(frozen=True)
class Pending:
    """A local recovery hint. Opening a draft grants no access to this location."""
    path: Path
    digest: str

    def __post_init__(self):
        name = str(self.path)
        core.require(isinstance(self.path, Path) and self.path.is_absolute()
                     and not name.startswith(("//", "\\\\")) and ".." not in self.path.parts
                     and self.path.suffix.lower() == ".qbrief" and len(name) <= 4096
                     and name.isprintable(), "Invalid recovery location.")
        core.require(type(self.digest) is str and len(self.digest) == 64
                     and all(c in "0123456789abcdef" for c in self.digest), "Invalid recovery digest.")

    def record(self):
        return {"destination": str(self.path), "sha256": self.digest}

    @classmethod
    def restore(cls, value):
        core.require(type(value) is dict and type(value.get("destination")) is str)
        return cls(Path(value["destination"]), value["sha256"])


def encode(doc, stock, pin=None, *, draft=False, pending=None):
    core.require(not draft or doc.inspection is not None)
    payload = dict(schema=SCHEMA, setup=json.loads(core.encode(doc,review=True)),
                   inventory=stock.source() if stock else None, evidence=observe(doc,stock,pin))
    if pin is not None:
        payload.update(schema=PINNED, catalog=pin.record())
    if doc.inspection is not None:
        payload.update(schema=DRAFT if draft else INSPECTED,inspection=doc.inspection.record())
    if pending is not None:
        core.require(draft and isinstance(pending, Pending), "Only a local recovery draft can hold a pending save.")
        core.require(core.digest(encode(doc, stock, pin)) == pending.digest,
                     "The pending save does not match this revision.")
        payload.update(schema=PENDING, pending=pending.record())
    canonical = core._json(payload)
    core.require(len(canonical) < LIMIT-128, "Review exceeds the portable receipt limit.")
    return core._json(dict(payload=payload,sha256=core.digest(canonical)))+b"\n"


def decode_complete(raw, reader, cancel, *, draft=False, with_pending=False, active=None):
    try:
        core.require(type(raw) is bytes and 0 < len(raw) <= LIMIT)
        envelope=json.loads(raw.decode("utf-8"),object_pairs_hook=core._unique,
                            parse_constant=lambda _: core.require(False))
        payload=envelope["payload"]
        supported = (DRAFT, PENDING) if draft else (SCHEMA, PINNED, INSPECTED)
        core.require(payload["schema"] in supported and
                     core.digest(core._json(payload))==envelope["sha256"], "Review checksum mismatch.")
        current = payload["schema"] in (INSPECTED, DRAFT, PENDING)
        pending = Pending.restore(payload["pending"]) if payload["schema"] == PENDING else None
        core.require(with_pending or pending is None, "Open this recovery draft in Workspace to check the destination.")
        state = inspection.Inspection.restore(payload["inspection"]) if current else None
        pin = (catalog.Snapshot.restore(payload["catalog"])
               if payload["schema"] == PINNED or (current and "catalog" in payload) else None)
        record=payload["inventory"]
        stock=None
        if record is not None:
            core.require(type(record["data"]) is str and len(record["data"])<=4*((library.MAX_LIBRARY+2)//3))
            data=base64.b64decode(record["data"],validate=True)
            core.require(core.digest(data)==record["sha256"], "Inventory checksum mismatch.")
            stock=inventory(record["name"], data, record["mapping"])
        doc=core.decode(core._json(payload["setup"]),reader,cancel,inspection=state,active=active)
        # Rebuild geometry, links and open questions, even if the outer digest was recomputed.
        core.require(core._json(envelope)+b"\n"==encode(doc,stock,pin,draft=draft,pending=pending),
                     "Review evidence differs from the embedded sources.")
        return (doc,stock,pin,pending) if with_pending else (doc,stock,pin)
    except core.SetupError:
        raise
    except (ValueError,KeyError,TypeError,RecursionError,OverflowError,UnicodeError,ArithmeticError):
        raise core.SetupError("Invalid review receipt. Previous project retained.") from None


def decode(raw,reader,cancel):
    doc,stock,pin = decode_complete(raw,reader,cancel)
    core.require(pin is None, "This review requires catalog snapshot support.")
    return doc,stock


def load_complete(path,reader,cancel,*,with_pending=False,active=None):
    raw=core.read_bounded(path,LIMIT)
    draft=Path(path).suffix.lower()==".qdraft"
    doc,stock,pin,*pending=decode_complete(raw,reader,cancel,draft=draft,with_pending=with_pending,active=active)
    core.require(core.read_bounded(path,LIMIT)==raw,"Review changed during open.")
    return (doc,None if draft else core.digest(raw),stock,pin,*pending)


def load(path,reader,cancel):
    doc,stamp,stock,pin = load_complete(path,reader,cancel)
    core.require(pin is None, "This review requires catalog snapshot support.")
    return doc,stamp,stock


def checkpoint(path, doc, stock, pin, *, pending=None):
    """A separate, explicit recovery file can never stand in for a committed receipt."""
    path = Path(path)
    core.require(path.suffix.lower()==".qdraft", "Use the .qdraft extension.")
    raw = encode(doc, stock, pin, draft=True, pending=pending)
    core._write_snapshot(path, raw, None, LIMIT)
    core.require(core.read_bounded(path, LIMIT)==raw, "Cannot verify recovery draft.")


class PublicationError(core.SetupError):
    def __init__(self, status, path, digest):
        self.status, self.path, self.digest = status, path, digest
        self.pending = Pending(path.absolute(), digest)
        note = {"absent": "No file was found at the destination.",
                "published": "Matching bytes were found. Check the destination to confirm.",
                "conflict": "A different file occupies this name.",
                "uncertain": "The destination could not be verified. Check it before saving again."}
        super().__init__("Save interrupted. " + note[status] + " Draft retained.")


def reconcile(path, digest):
    """Read only on explicit request. A missing parent or changing file proves nothing."""
    path = Path(path)
    try:
        parent = path.parent.stat()
        if not stat.S_ISDIR(parent.st_mode):
            return "uncertain"
        try:
            before = path.lstat()
        except FileNotFoundError:
            if not parent.st_ino:
                return "uncertain"
            now = path.parent.stat()
            if (parent.st_dev, parent.st_ino) != (now.st_dev, now.st_ino):
                return "uncertain"
            try:
                path.lstat()
            except FileNotFoundError:
                return "absent"
            return "uncertain"
        if not stat.S_ISREG(before.st_mode):
            return "uncertain"
        # A stable regular file of another length/content is a conflict, even if empty.
        if 0 < before.st_size <= LIMIT:
            first = core.read_bounded(path, LIMIT)
            if first != core.read_bounded(path, LIMIT):
                return "uncertain"
            exact = core.digest(first) == digest
        else:
            exact = False
        if core.part._stamp(before) != core.part._stamp(path.lstat()):
            return "uncertain"
        return "published" if exact else "conflict"
    except (OSError, ValueError, RuntimeError):
        return "uncertain"


def save(path,doc,stock,expected=None,*,pin=None,preview=None):
    path=Path(path)
    core.require(path.suffix.lower()==".qbrief","Use the .qbrief extension.")
    if expected is not None:
        core.require(doc.inspection is None, "Save an inspection as a new review.")
        # A new pin must produce a separate review. Never replace earlier evidence in place.
        raw=core.read_bounded(path,LIMIT)
        core.require(core.digest(raw)==expected,"Project changed on disk. Use Save As to keep your edits.")
        try:
            prior=json.loads(raw.decode("utf-8"),object_pairs_hook=core._unique)["payload"]
            core.require(prior["schema"] in (SCHEMA,PINNED), "Save a new review.")
            core.require(("catalog" not in prior if pin is None else prior["catalog"]==pin.record()),
                         "Different catalog revision. Save a new review receipt.")
        except (KeyError, TypeError, AttributeError, RecursionError, json.JSONDecodeError):
            raise core.SetupError("Unable to verify prior review. Save a new receipt.") from None
    data = encode(doc,stock,pin)
    if doc.inspection is None:
        return core._write_snapshot(path,data,expected,LIMIT)
    digest = core.digest(data)
    path = path.absolute()
    Pending(path, digest)  # Validate that the destination can be recorded before publication.
    core.require(preview == digest, "The review changed. Preview the current revision again.")
    try:
        path.lstat()
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise PublicationError("uncertain",path,digest) from exc
    else:
        outcome = reconcile(path, digest)
        if outcome == "conflict":
            raise PublicationError(outcome,path,digest)
        raise core.SetupError("That name is taken. Choose a new name for this revision.")
    try:
        result = core._write_snapshot(path,data,None,LIMIT)
        core.require(result == digest and core.digest(core.read_bounded(path,LIMIT)) == digest)
    except (OSError, RuntimeError, core.SetupError) as exc:
        raise PublicationError(reconcile(path,digest),path,digest) from exc
    return result
