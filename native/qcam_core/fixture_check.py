"""An immutable query for one imported fixture at one explicitly displayed pose."""
from hashlib import sha256
import json

from . import setup_project as setup, solid_overlap as solid


def center(body):
    bounds = body.mesh["bounds"]
    return tuple((a+b)/2 for a,b in zip(bounds[:3], bounds[3:]))


def source_offset(primary, fixture):
    return tuple(v-p for v,p in zip(center(fixture),center(primary)))


def query(primary, fixture, offset, *, study=None, index=None):
    """Offsets are world-axis millimetres relative to the primary bounds center."""
    setup.require(not primary.mesh.get("components") and not fixture.mesh.get("components"),
                  "Choose two single STEP solids.")
    setup.vector(offset)
    pose = dict(asset_key=fixture.key, id="fixture",
                center_mm=[p+d for p,d in zip(center(primary),offset)],
                rotation_deg=[0.,0.,0.])
    raw = solid.request(primary.index, pose, 0, fixture.mesh["bounds"])
    if index is None:
        return raw
    setup.require(study and study.source_key == primary.key
                  and study.geometry == primary.index.geometry_digest
                  and type(index) is int and 0 <= index < len(study.choices),
                  "Reopen the simulation before checking a pocket.")
    choice = study.choices[index]
    setup.require(choice.pocket and choice.disk, "Choose a rectangular pocket with a modeled volume.")
    h = choice.hole
    data = json.loads(raw)
    data["envelope"] = dict(profile="pocket/1", source=h.key, library=study.library.sha256,
                            disk=choice.disk.guid, origin=h.center, direction=h.direction,
                            length=h.length, width=h.width, depth=choice.limit_depth,
                            radius=choice.limit_radius, volume=choice.volume-choice.residual)
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def matches(raw, result):
    return raw is not None and result.request_id == sha256(raw).hexdigest()
