"""Navigation within two pinned LinuxCNC records, independent of program assessment.

Markers are one-based comment rows. Motion ranges are zero-based and half-open.
A radius range starts at the marked arc and includes subsequent moves up to the
next radius or level end. These ranges do not establish material contact.
"""

from bisect import bisect_right
from dataclasses import dataclass

from .mill_curves import ORDER
from .mill_reference import paired, parse_record


@dataclass(frozen=True, slots=True)
class Landmark:
    """For a contour, partner is the first motion of its match in the other plane."""

    kind: str
    label: str
    marker: int
    first: int
    stop: int
    partner: int | None = None


_LATCH = "cam-nisley/cam.ngc"
_CORNERS = "inside-corners/test.ngc"
_SECTIONS = {
    "--- Cut shaft": ("Shaft", 6, 5, "one pass CCW around shaft"),
    "--- Cut cam OD": ("Cam OD", 4, 2, "one pass CCW around shaft"),
    "--- Cut cam ID": ("Cam ID", 4, 5, "left side of air pass"),
}


def _latch(comments, motions):
    headings = [(row, text) for row, _, text in comments if text in _SECTIONS]
    if tuple(text for _, text in headings) != tuple(_SECTIONS):
        raise ValueError("Unexpected latch operation sequence.")
    result = []
    for i, (heading, text) in enumerate(headings):
        label, count, radii, anchor = _SECTIONS[text]
        end = headings[i + 1][0] if i + 1 < len(headings) else motions[-1].record
        section = [(r, n, t) for r, n, t in comments if heading < r < end]
        starts = [(r, n) for r, n, t in section if t == "to new Z level"]
        ends = [(r, n) for r, n, t in section if t == "next Z level"]
        if (len(starts) != count or len(ends) != count
                or any(end[1] != start[1] for end, start in zip(ends[:-1], starts[1:]))):
            raise ValueError("Incomplete latch levels.")
        # Cam ID has a traverse and an arc before its first level.
        result.append(Landmark("operation", label, heading, starts[0][1], ends[-1][1]))
        for level, ((row, first), (last, stop)) in enumerate(zip(starts, ends), 1):
            if first >= stop or motions[first].kind != "feed":
                raise ValueError("Missing entry feed for a latch level.")
            z = motions[first].end_mm[2]
            if any(m.units != "G21" or m.plane != "G17" or m.end_mm[2] != z
                   for m in motions[first:stop]):
                raise ValueError("Inconsistent latch level coordinates.")
            title = f"{label} · Level {level} · Z {z:.4f} mm"
            result.append(Landmark("level", title, row, first, stop))
            anchors = [(r, n) for r, n, t in section if row < r < last and t == anchor]
            if len(anchors) != radii:
                raise ValueError("Incomplete latch radius markers.")
            for j, (marker, start) in enumerate(anchors):
                limit = anchors[j + 1][1] if j + 1 < radii else stop
                if not first < start < limit or motions[start].kind != "arc":
                    raise ValueError("Missing arc at a latch radius marker.")
                radius = f"{title} · Radius {j + 1}"
                result.append(Landmark("radius", radius, marker, start, limit))
    return tuple(result)


def _local(motion, plane):
    # Compare the two in-plane axes only. Each contour has its own fixed normal.
    u, v, normal = ORDER[plane]
    start, end, arc = motion.start_mm, motion.end_mm, motion.arc
    if (motion.units != "G20" or motion.plane != plane or start is None
            or start[normal] != end[normal] or motion.kind not in ("feed", "arc")
            or (motion.kind == "arc") != (arc is not None)
            or (arc is not None and arc.plane != plane)):
        raise ValueError("Unexpected contour motion or plane.")
    return (motion.kind, (start[u], start[v]), (end[u], end[v]),
            (arc.center_uv, arc.turns) if arc else None)


def _corners(comments, motions):
    prefix = "interpreter: cutter radius compensation "
    on = prefix + "on "
    starts = [(r, n, t.removeprefix(on)) for r, n, t in comments if t.startswith(on)]
    ends = [(r, n) for r, n, t in comments if t == prefix + "off"]
    # The initial off marker belongs to setup. Both zero calls report left.
    if ([side for _, _, side in starts] != ["left", "right", "left"] * 2
            or len(ends) != 7 or ends[0][0] >= starts[0][0]):
        raise ValueError("Unexpected contour markers.")
    result = []
    for i, ((row, first, side), (last, stop)) in enumerate(zip(starts, ends[1:])):
        ordinal = i % 3
        if row >= last or stop - first != (39, 50, 51)[ordinal]:
            raise ValueError("Incomplete recorded contour.")
        plane = "XY" if i < 3 else "ZX"
        partner = starts[(i + 3) % 6][1]
        title = f"{plane} {ordinal + 1} · {side}"
        result.append(Landmark("contour", title, row, first, stop, partner))
    for xy, zx in zip(result[:3], result[3:]):
        # Identically printed inch values undergo the same conversion in both planes.
        for a, b in zip(motions[xy.first:xy.stop], motions[zx.first:zx.stop], strict=True):
            if _local(a, "G17") != _local(b, "G18"):
                raise ValueError("The recorded XY and ZX contours differ.")
    return tuple(result)


def landmarks(source_digest: str, raw: bytes) -> tuple[Landmark, ...]:
    """Return operation, level and radius anchors or paired XY and ZX contours."""
    pair = paired(source_digest) if type(source_digest) is str else None
    if pair is None or pair.path not in (_LATCH, _CORNERS):
        raise ValueError("This original has no published navigation landmarks.")
    motions = parse_record(source_digest, raw).motions
    records = [motion.record for motion in motions]
    comments = []
    prefix = ' N..... COMMENT("'
    for row, text in enumerate(raw.decode("ascii").splitlines(), 1):
        if text.startswith(prefix) and text.endswith('")'):
            # The first motion after a closing comment is the exclusive stop.
            comments.append((row, bisect_right(records, row), text[len(prefix):-2]))
    return _latch(comments, motions) if pair.path == _LATCH else _corners(comments, motions)
