"""Projected nominal revision overlays for round through holes and plate slots."""

import math
from typing import NamedTuple

from studio import angle_review, revisions


_AMBER = "#b56715"
_BLUE = "#143ef2"
_MIN_MINOR_RADIUS_PX = 0.5


class Outline(NamedTuple):
    id: str
    previous: bool
    center: tuple[float, float]
    u: tuple[float, float]
    v: tuple[float, float]


class SlotOutline(NamedTuple):
    id: str
    previous: bool
    center: tuple[float, float]
    u: tuple[float, float]
    v: tuple[float, float]
    length_over_width: float


def _basis(project, center, radius, upright=False):
    x, y, z = center
    cx, cy = project((x, y, z))
    px, py = project((x + radius, y, z))
    cross_axis = (x, y, z + radius) if upright else (x, y + radius, z)
    qx, qy = project(cross_axis)
    u, v = (px - cx, py - cy), (qx - cx, qy - cy)

    # The axis lengths of the projected ellipse are the singular values of [u v].
    # Compare the determinant (their product) to the major radius times the limit.
    uu, vv = u[0] ** 2 + u[1] ** 2, v[0] ** 2 + v[1] ** 2
    uv = u[0] * v[0] + u[1] * v[1]
    major = math.sqrt((uu + vv + math.hypot(uu - vv, 2 * uv)) / 2)
    determinant = abs(u[0] * v[1] - u[1] * v[0])
    if not determinant or determinant < _MIN_MINOR_RADIUS_PX * major:
        return None
    return (cx, cy), u, v


def _outline(project, opening, previous):
    basis = _basis(project, opening["center"], opening["diameter"] / 2, upright=not opening["axis"][2])
    return Outline(opening["id"], previous, *basis) if basis else None


def _angle_marks(project, before, after):
    report = angle_review.compare(before, after)
    result = []
    for side, previous in (("before", True), ("after", False)):
        for face, details in report["faces"].items():
            for row in details["rows"]:
                opening = row[side]
                if opening is None or not row["outline_changed"]:
                    continue
                basis = _basis(project, opening["entry_mm"], opening["diameter_mm"] / 2, face == "upright")
                if basis:
                    result.append(Outline(row["id"], previous, *basis))
    return result


def projected_marks(project, before, after):
    """Return previous then current outlines using a pure XYZ → screen XY callback.

    Each outline maps a unit circle through two projected in-plane radii, u and v.
    Edge-on and subpixel minor diameters are omitted. The projected entry faces
    are nominal and this overlay does not test occlusion against a rendered solid.
    """
    if before is None or after is None:
        return []
    if before["kind"] == after["kind"] == "angle":
        return _angle_marks(project, before, after)
    delta = revisions.compare(before, after)
    previous_ids = set(delta["removed"] + delta["changed"])
    current_ids = set(delta["added"] + delta["changed"])
    result = []
    for spec, ids, previous in ((before, previous_ids, True), (after, current_ids, False)):
        if not ids:
            continue
        for opening in revisions.openings(spec):
            if opening["id"] in ids:
                outline = _outline(project, opening, previous)
                if outline is not None:
                    result.append(outline)
    return result


def slot_change(before, after):
    """Classify a centered plate slot's change, including a new top entry plane."""
    if before is None or after is None or before["kind"] != "plate" or after["kind"] != "plate":
        return None
    if not before["slot_width"]:
        return "added" if after["slot_width"] else None
    if not after["slot_width"]:
        return "removed"
    if any(before[key] != after[key] for key in ("slot_length", "slot_width", "thickness")):
        return "changed"
    return None


def projected_slots(project, before, after):
    """Return previous then current plate capsule outlines in the actual top planes."""
    if not slot_change(before, after):
        return []
    result = []
    for spec, previous in ((before, True), (after, False)):
        width = spec["slot_width"]
        if width:
            basis = _basis(project, (0.0, 0.0, spec["thickness"]), width / 2)
            if basis:
                result.append(SlotOutline("center_slot", previous, *basis, spec["slot_length"] / width))
    return result


def draw(painter, project_point, before, after):
    """Paint revision outlines with an XYZ → QPointF projector in logical pixels."""

    def project(xyz):
        point = project_point(xyz)
        return point.x(), point.y()

    outlines = projected_marks(project, before, after)
    slots = projected_slots(project, before, after)
    if not outlines and not slots:
        return

    from PySide6 import QtCore, QtGui

    circle = QtGui.QPainterPath()
    circle.addEllipse(QtCore.QRectF(-1, -1, 2, 2))
    paths = []
    for outline in outlines:
        transform = QtGui.QTransform(*outline.u, *outline.v, *outline.center)
        paths.append((outline.previous, transform.map(circle)))
    for slot in slots:
        half = slot.length_over_width
        capsule = QtGui.QPainterPath()
        capsule.addRoundedRect(QtCore.QRectF(-half, -1, 2 * half, 2), 1, 1)
        transform = QtGui.QTransform(*slot.u, *slot.v, *slot.center)
        paths.append((slot.previous, transform.map(capsule)))
    paths.sort(key=lambda item: not item[0])
    painter.save()
    try:
        painter.setBrush(QtCore.Qt.NoBrush)
        painter.setPen(QtGui.QPen(QtGui.QColor("white"), 3.7))
        for _, path in paths:
            painter.drawPath(path)
        for previous, path in paths:
            color = _AMBER if previous else _BLUE
            style = QtCore.Qt.DashLine if previous else QtCore.Qt.SolidLine
            painter.setPen(QtGui.QPen(QtGui.QColor(color), 1.65, style))
            painter.drawPath(path)
    finally:
        painter.restore()
