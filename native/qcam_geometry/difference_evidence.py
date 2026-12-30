"""Shared numeric checks for the desktop and its isolated STEP worker."""
from array import array
from bisect import bisect_left, bisect_right
from hashlib import sha256
import json
import math
import sys


def assessable(fixed, placed, offset, band, before_faces, after_faces):
    """Reject barely distinct support planes where a Boolean can snap a sliver away."""
    if any(fixed[i] > placed[i + 3] + band or placed[i] > fixed[i + 3] + band
           for i in range(3)):
        return True  # A clear separating axis makes the other axes irrelevant.
    for i, shift in enumerate(offset):
        if 0 < abs(shift) <= band:
            return False
        # A large translation can also put two extrema almost in register.
        # Allow the roundoff of the STEP extrema themselves. An explicit
        # nonzero micro-shift was rejected above, even if addition lost it.
        for first in (fixed[i], fixed[i + 3]):
            for second in (placed[i], placed[i + 3]):
                rounding = 64 * math.ulp(max(1., abs(first), abs(second), abs(shift)))
                if rounding < abs(first - second) <= band:
                    return False
    # Barely translated internal openings can lose two opposing slivers
    # even when both cuts are nonempty and their mass balance is perfect.
    # Compare sorted supports of like analytical faces in O(F log F).
    # This can conservatively decline unrelated faces near the same plane.
    def supports(faces, kind, axis):
        for face in faces:
            if face["kind"] == kind:
                yield face["bounds"][axis]
                yield face["bounds"][axis + 3]

    scale = max(1., *(abs(n) for point in (fixed, placed, offset) for n in point))
    epsilon = max(1e-10, 64 * math.ulp(scale))
    for kind in ("Plane", "Cylinder"):
        for i, shift in enumerate(offset):
            anchors = sorted(supports(before_faces, kind, i))
            if not anchors:
                continue
            for value in supports(after_faces, kind, i):
                placed_value = value + shift
                below = bisect_left(anchors, placed_value - epsilon) - 1
                above = bisect_right(anchors, placed_value + epsilon)
                if ((below >= 0 and placed_value - anchors[below] <= band)
                        or (above < len(anchors) and anchors[above] - placed_value <= band)):
                    return False
    return True


def contains(outer, inner):
    """A zero directional cut requires containment of the tight source bounds."""
    for i, (a, b) in enumerate(zip(outer, inner)):
        delta = a - b if i < 3 else b - a
        if delta > 64 * math.ulp(max(1., abs(a), abs(b))):
            return False
    return True


def _mesh_id(vertices, triangles):
    if not vertices and not triangles:
        return ""
    digest = sha256()
    for code, items in (("d", vertices), ("I", triangles)):
        data = array(code, items)
        if sys.byteorder == "big":
            data.byteswap()
        digest.update(len(data).to_bytes(8, "little"))
        digest.update(data)
    return digest.hexdigest()


def receipt(result, prior=()):
    """Bind ordered evidence and optional draw data to the exact worker request.

    A viewer may omit an entire mesh. Its original digest remains in the
    measurement receipt. This checks consistency, not author or provenance.
    """
    evidence = {k: v for k, v in result.items() if k not in ("_receipt", "added", "removed")}
    meshes = []
    for side in ("added", "removed"):
        entries = evidence[side] = []
        for region in result[side]:
            mesh = _mesh_id(region["vertices"], region["triangles"])
            if not mesh and prior:
                mesh = prior[1 + len(meshes)]
            meshes.append(mesh)
            entries.append((region["volume_mm3"], region["bounds_mm"], region["before_faces"],
                            region["after_faces"], mesh))
    encoded = json.dumps(evidence, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return (sha256(encoded.encode("ascii")).hexdigest(), *meshes)
