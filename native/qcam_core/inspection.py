"""Descriptive facts and a model-bound static view for portable review receipts."""
from dataclasses import asdict, dataclass
from math import dist, fsum, isfinite
import re

from . import openings, part, part_review, setup_project as core

READER_DIGEST = part._WORKER_SHA  # part._worker verifies the exact reader before every import.

PRODUCTS = ("Fusion", "Mastercam", "SOLIDWORKS CAM", "HSMWorks", "FreeCAD CAM")
REFERENCES = ("NGC", "Classic")
STATES = ("absent", "null", "present", "unread", "unsupported")
CAPTION = {r: "Haas VF-2SS / " + r for r in REFERENCES}
MAX_COUNT = 999999999


def reference_caption(key):
    # Only the display boundary accepts older study captions.
    if key in ("CHC", "VF-2SS / CHC"):
        key = "Classic"
    return CAPTION.get(key, "Unspecified")


@dataclass(frozen=True)
class Count:
    state: str = "absent"
    value: int | None = None

    def __post_init__(self):
        core.require(self.state in STATES, "Invalid count state.")
        core.require((type(self.value) is int and 0 <= self.value <= MAX_COUNT)
                     if self.state == "present" else self.value is None,
                     "Count must be a whole number from 0 to 999999999.")

    def record(self):
        data = {"state": self.state}
        if self.state in ("null", "present"):
            data["value"] = self.value
        return data

    @property
    def display(self):
        return str(self.value) if self.state == "present" else (
            "Unknown" if self.state == "null" else self.state.capitalize())


def _text(text, limit):
    core.require(isinstance(text, str) and len(text) <= limit and text.isprintable(),
                 "Use short plain text without control characters.")


@dataclass(frozen=True)
class Declaration:
    """A separately transcribed source document. It never populates the selected labels."""
    origin: str
    revision: str
    product: str | None
    reference: str | None
    version: str = ""
    support: str = "unknown"
    reason: str = ""

    def __post_init__(self):
        for s in (self.origin, self.revision, self.version, self.reason):
            _text(s, 120)
        core.require(self.origin.strip() and self.revision.strip(),
                     "Enter the document name and revision.")
        core.require(self.product in (None, *PRODUCTS) and self.reference in (None, *REFERENCES),
                     "Unknown document label.")
        core.require(self.support in ("unknown", "declared", "unread", "unsupported") and
                     (self.support not in ("unread", "unsupported") or self.reason.strip()),
                     "Enter a reason for unread or unsupported information.")


PLANES = ("3D", "XY", "XZ", "YZ")
MAX_PINS = 24


def anchors(body):
    """Keys of unambiguous hole openings and verified slot midpoints."""
    for i, feature in enumerate(body.mesh["features"]):
        key = f"feature:{i}"
        center = body.index.items[key].center_mm
        if center is None:
            continue
        if feature["kind"] in ("Through hole", "Blind hole"):
            yield key
        elif feature["kind"] == "Slot" and len(feature.get("ends_xy", ())) == 2:
            left, right = feature["ends_xy"]
            if dist(center[:2], [(x+y)/2 for x,y in zip(left,right)]) <= 1e-6:
                yield key


@dataclass(frozen=True)
class Spacing:
    """Store exact anchor identities. Never deserialize a measured number as truth."""
    source: str
    geometry: str
    start: str
    end: str
    plane: str = "3D"
    name: str = ""

    def __post_init__(self):
        core.require(type(self.source) is str and re.fullmatch("step:[0-9a-f]{64}", self.source))
        core.require(type(self.geometry) is str and re.fullmatch("[0-9a-f]{64}", self.geometry))
        core.require(all(type(k) is str and re.fullmatch("feature:[0-9]{1,9}", k)
                         for k in (self.start, self.end)))
        core.require(self.start != self.end, "Choose two different feature centers.")
        core.require(self.plane in PLANES, "Choose a model projection.")
        _text(self.name, 48)
        core.require(self.name == self.name.strip())

    @classmethod
    def make(cls, body, a, b, plane="3D", name=""):
        return cls(body.key, body.index.geometry_digest, a, b, plane, name.strip())

    def resolve(self, body, valid=None):
        core.require((self.source, self.geometry) == (body.key, body.index.geometry_digest),
                     "A measurement belongs to a different STEP revision.")
        keys = (self.start, self.end)
        if valid is None:
            valid = set(anchors(body))
        core.require(all(k in valid for k in keys), "Missing or unsupported feature center.")
        items = [body.index.items[k] for k in keys]
        a, b = [i.center_mm for i in items]
        dx, dy, xy = part_review.measure_xy(body.index, *keys)
        delta = [dx, dy, b[2]-a[2]]
        if self.plane == "3D":
            value = dist(a,b)
        elif self.plane == "XY":
            value = xy
        else:
            value = dist([a["XYZ".index(c)] for c in self.plane],
                         [b["XYZ".index(c)] for c in self.plane])
        core.require(isfinite(value))
        return dict(**asdict(self), endpoints=[list(a),list(b)], labels=[i.label for i in items],
                    delta_mm=delta, value=value, units="mm")


def rim_witness(body, row):
    """Closest points of two disjoint coplanar circular entry rims, in A to B order."""
    if (row["plane"] != "3D" or row["source"] != body.key
            or row["geometry"] != body.index.geometry_digest):
        return None
    try:
        by_key = {feature.key: feature for feature in openings.scan_openings(body)}
        a, b = by_key[row["start"]], by_key[row["end"]]
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    if (a.key == b.key or a.reason or b.reason or a.kind != "Through hole"
            or b.kind != "Through hole" or dist(a.axis, b.axis) > 1e-8):
        return None
    delta = [y-x for x, y in zip(a.center, b.center)]
    if abs(fsum(d*n for d, n in zip(delta, a.axis))) > 1e-6:
        return None
    length=dist(a.center,b.center)
    gap=length-(a.diameter+b.diameter)/2
    if not isfinite(gap) or gap<=1e-5:
        return None
    direction=[d/length for d in delta]
    first=[v+u*a.diameter/2 for v,u in zip(a.center,direction)]
    last=[v-u*b.diameter/2 for v,u in zip(b.center,direction)]
    return gap,[first,last]


def rim_gap(body,row):
    """Gap between two complete circular entry rims on a common plane."""
    witness=rim_witness(body,row)
    return witness[0] if witness else None


def pinned(body, pins):
    if not pins:
        return []
    valid = set(anchors(body))
    return [pin.resolve(body, valid) for pin in pins]


def caption(row):
    projection = row["plane"] + (" projected" if row["plane"] != "3D" else "")
    return f'{row["value"]:.3f} mm   ·   {projection}'


def offsets(row):
    return "   ".join(f"Δ{axis} {round(value,3) or 0.:.3f}"
                      for axis,value in zip("XYZ", row["delta_mm"]))+" mm"


@dataclass(frozen=True)
class Inspection:
    product: str | None = None
    reference: str | None = None
    declaration: Declaration | None = None
    count: Count = Count()
    section: str | None = None
    annotations: bool = True
    zoom: float = 1.0
    note: str = ""
    explicit_measurements: bool = False
    pins: tuple[Spacing, ...] = ()
    isolate: bool = False
    hidden: tuple[str, ...] = ()

    def __post_init__(self):
        core.require(self.product in (None, *PRODUCTS) and self.reference in (None, *REFERENCES),
                     "Unknown review label.")
        core.require(self.declaration is None or type(self.declaration) is Declaration)
        core.require(type(self.count) is Count and self.section in (None, "X", "Y", "Z"))
        core.require(type(self.annotations) is bool and type(self.zoom) is float and
                     isfinite(self.zoom) and 0.4 <= self.zoom <= 5.0, "Invalid review view.")
        _text(self.note, 240)
        core.require(type(self.explicit_measurements) is bool)
        core.require(type(self.isolate) is bool)
        core.require(type(self.hidden) is tuple and len(self.hidden)<=255 and
                     all(type(k) is str and len(k)<=60 for k in self.hidden) and
                     tuple(sorted(set(self.hidden)))==self.hidden,"Invalid component visibility.")
        core.require(type(self.pins) is tuple and len(self.pins) <= MAX_PINS and
                     all(type(v) is Spacing for v in self.pins), "Invalid pinned measurements.")
        core.require(len({(v.start,v.end,v.plane) for v in self.pins}) == len(self.pins),
                     "This measurement is already pinned.")

    def record(self):
        data = {**asdict(self), "count": self.count.record()}
        if not self.isolate:
            del data["isolate"]
        if self.hidden:
            data["hidden"]=list(self.hidden)
        else:
            del data["hidden"]
        if not self.explicit_measurements:
            del data["explicit_measurements"]
        if self.pins:
            data["pins"] = list(data["pins"])
        else:
            del data["pins"]  # Keep unmeasured receipt bytes unchanged.
        return data

    @classmethod
    def restore(cls, data):
        core.require(type(data) is dict)
        rows = data.get("pins", [])
        hidden = data.get("hidden", [])
        core.require(type(hidden) is list and len(hidden)<=255)
        core.require(type(rows) is list and len(rows) <= MAX_PINS)
        try:
            obj = cls(**{**data, "declaration": None if data["declaration"] is None
                         else Declaration(**data["declaration"]), "count": Count(**data["count"]),
                         "pins": tuple(Spacing(**row) for row in rows),"hidden":tuple(hidden)})
        except (KeyError, TypeError):
            raise core.SetupError("Invalid review settings.") from None
        core.require(core._json(obj.record()) == core._json(data), "Incomplete review settings.")
        return obj

    @property
    def comparison(self):
        d = self.declaration
        if not d:
            return "No document"
        pairs = [(a,b) for a,b in ((self.product,d.product), (self.reference,d.reference))
                 if a is not None and b is not None]
        if any(a != b for a,b in pairs):
            return "Labels differ"
        return "Labels agree" if len(pairs) == 2 else "Incomplete labels"


def header(body, *, names=False):
    """Read declarations only. Extra display fields stay outside older receipt bytes."""
    raw = body.raw[:65536]
    text = raw.decode("latin-1")
    out = {"format": "STEP", "file": body.name, "sha256": body.key[5:], "units": body.unit,
           "reader": body.mesh["schema"], "reader_sha256": READER_DIGEST, "header": "unread"}
    if "components" in body.mesh:
        # Existing reviews preserve their original reader provenance only
        # after recomputing the legacy geometry and matching its exact digest.
        if body.assembly_v2:
            out.update(reader="qcam.xde/2",reader_sha256=part._ASSEMBLY_SHA,base_reader_sha256=READER_DIGEST,
                       bounds="Component extrema. Interior faces may use conservative envelopes.")
        else:
            out.update(reader="qcam.xde/1",reader_sha256=part._ASSEMBLY_V1_SHA,base_reader_sha256=READER_DIGEST)
    # Stop at the first header terminator. Unusual quoting or an incomplete record stays unread.
    start = re.match(r"\s*ISO-10303-21\s*;\s*HEADER\s*;", text, re.I)
    if not start:
        return out
    tokens = re.compile(r"\s+|/\*.*?\*/|'(?:''|[^'])*'|[A-Za-z_0-9]+|.", re.S)
    fields, depth, active, done = [], 0, False, False
    for match in tokens.finditer(text, start.end()):
        token = match.group()
        if token.isspace() or token.startswith("/*"):
            continue
        if token.upper() == "ENDSEC":
            break
        if not active:
            if token.upper() == "FILE_NAME":
                active = True
            continue
        if token == "(":
            depth += 1
            if depth == 1:
                fields.append([])
        elif token == ")":
            depth -= 1
            if depth == 0:
                done = True
                break
        elif token == "," and depth == 1:
            fields.append([])
        elif depth == 1:
            fields[-1].append(token)
        if depth < 0 or len(fields)>7:
            break
    if not done or len(fields) != 7:
        return out
    fields_read = {}
    for key, index in (("preprocessor",4), ("originating_system",5)):
        values = fields[index]
        if len(values) != 1 or not re.fullmatch(r"'(?:''|[^'])*'", values[0]):
            return out
        value = values[0][1:-1].replace("''","'")
        if not value.isprintable() or len(value)>200:
            return out
        fields_read[key] = value or None
    out.update(fields_read)
    out["header"] = "read"
    if names:
        for key, index in (("declared_file",0), ("declared_time",1)):
            values=fields[index]
            if len(values)!=1 or not re.fullmatch(r"'(?:''|[^'])*'", values[0]):
                continue
            value=values[0][1:-1].replace("''","'")
            if key=="declared_file":
                # A declaration can contain a private absolute path. Never resolve it.
                value=re.split(r"[/\\:]",value)[-1]
            if value and value.isprintable() and len(value)<=255:
                out[key]=value
    return out


def spans(body):
    """First and last distinct feature centers per family. Distances use native model coordinates."""
    groups = {}
    for i, feature in enumerate(body.mesh["features"]):
        key = f"feature:{i}"
        item = body.index.items[key]
        if item.center_mm is not None:
            groups.setdefault(feature["kind"], []).append((key,item.center_mm))
    result = []
    for kind, entries in groups.items():
        (ka,a),(kb,b) = entries[0],entries[-1]
        if ka == kb or dist(a,b)<1e-7:
            continue
        result.append(dict(kind=kind, keys=[ka,kb], endpoints=[list(a), list(b)],
                           value=dist(a,b), units="mm", precision=2))
        if len(result)==2:
            break
    return result


def plane(doc):
    state = doc.inspection
    if state is None or not state.section:
        return None
    core.require(doc.fixture is None and doc.view=="model", "Sections require a single 3D document.")
    axis="XYZ".index(state.section)
    bounds=(doc.primary.index.items[doc.selection].bounds_mm if state.isolate
            else doc.primary.mesh["bounds"])
    return (axis,(bounds[axis]+bounds[axis+3])/2, -1 if axis==1 else 1)


def facts(doc):
    state=doc.inspection
    section=plane(doc)
    body=doc.primary
    return dict(observed=header(body), selection=dict(product=state.product,reference=state.reference),
                comparison=state.comparison, source_status="unverified",
                view=dict(model=body.key, geometry=body.index.geometry_digest,
                          **({"isolated":doc.selection if state.isolate else None,
                              "hidden":list(state.hidden)} if doc.components else {}),
                          camera=dict(projection=doc.view,zoom=state.zoom), selected=doc.selection,
                          section=None if section is None else dict(axis=state.section,position_mm=section[1],
                                                                   keep="below" if section[2]>0 else "above"),
                          annotations=state.annotations,
                          measurements=pinned(body,state.pins) if state.explicit_measurements or state.pins
                          else spans(body)),
                document=asdict(state.declaration) if state.declaration else None,
                count=state.count.record(),note=state.note)
