"""Display a flat nominal part with selected through openings removed."""

from functools import lru_cache
import math
from typing import NamedTuple

import portable
import schema


class _Stock(NamedTuple):
    fixed: tuple[portable.Triangle, ...]
    floor: tuple[portable.FaceTriangle, ...] = ()
    floor_edges: tuple[portable.Edge, ...] = ()


def _openings(spec):
    radius = spec["hole_diameter"] / 2
    if spec["kind"] == "plate":
        openings = {}
        if spec["slot_width"]:
            openings[0] = ("slot", spec["slot_length"], spec["slot_width"])
        if radius:
            x = spec["length"] / 2 - spec["inset_x"]
            y = spec["width"] / 2 - spec["inset_y"]
            for bit, (u, v) in enumerate(((-x, -y), (-x, y), (x, -y), (x, y)), start=1):
                openings[bit] = ("circle", u, v, radius)
        return openings

    openings = {}
    if spec["bore_diameter"]:
        openings[0] = ("circle", 0.0, 0.0, spec["bore_diameter"] / 2)
    count, pitch_radius = spec["bolt_count"], spec["bolt_circle"] / 2
    for index in range(count):
        phase = index * math.tau / count
        openings[index + 1] = (
            "circle",
            pitch_radius * math.cos(phase),
            pitch_radius * math.sin(phase),
            radius,
        )
    return openings


def _ring(opening):
    if opening[0] == "slot":
        return portable._capsule(opening[1], opening[2])
    return portable._circle(opening[1], opening[2], opening[3])


@lru_cache(maxsize=4)
def _prepare(parameters, completed, active):
    spec = dict(parameters)
    if spec["kind"] == "flange":
        outer = portable._circle(0.0, 0.0, spec["diameter"] / 2)
    else:
        outer = portable._rounded_rectangle(spec["length"] / 2, spec["width"] / 2, spec["corner_radius"])
    web = [outer, *(_ring(opening) for opening in completed)]
    if active is None:
        return _Stock(tuple(portable._extrude(web, spec["thickness"])))

    cavity = _ring(active)
    # A shared X partition gives identical edges on opposite faces of each wall.
    columns = {x for ring in (*web, cavity) for x, _ in ring}
    bottom, top = portable._surface(web, columns), portable._surface([*web, cavity], columns)
    floor = portable._surface([cavity], columns)
    floor_edges = tuple((b, a) for a, b in portable._boundary(floor))
    pocket = set(floor_edges)
    full_edges = (edge for edge in portable._boundary(top) if edge not in pocket)
    lower = portable._embed(2, 0.0)
    upper = portable._embed(2, portable._coordinate(spec["thickness"]))
    fixed = (
        *portable._cap(bottom, lower, reverse=True),
        *portable._cap(top, upper, reverse=False),
        *portable._walls(full_edges, lower, upper),
    )
    return _Stock(fixed, tuple(floor), floor_edges)


def triangles(spec, mask, active_bit=None, fraction=0.0) -> list[portable.Triangle]:
    """Return display triangles in mm, with completed openings in ``mask``.

    Bit 0 is the flange center bore or the centered horizontal plate slot.
    Bolts are bits 1–16 in order from +X counterclockwise. Plate mounting holes
    are bits 1–4 in (-X,-Y), (-X,+Y), (+X,-Y), (+X,+Y) order. ``active_bit`` is
    an uncompleted opening index. Its flat-bottom recess advances from the top
    by ``fraction`` of the thickness, strictly between zero and one. Use
    ``None`` and zero for an inactive state. Only flanges and flat plates are
    supported. Invalid specs, masks and active states raise ValueError.
    """
    spec = schema.validate(spec)
    if spec["kind"] == "angle":
        raise ValueError("Display stock supports flanges and flat plates.")
    openings = _openings(spec)
    allowed = sum(1 << bit for bit in openings)
    if type(mask) is not int or mask < 0 or mask & ~allowed:
        raise ValueError("The completed mask must contain only openings on this part.")
    if type(fraction) not in (int, float):
        raise ValueError("Use a numeric active depth fraction.")
    if active_bit is None:
        if fraction != 0:
            raise ValueError("An inactive display state has zero depth fraction.")
    elif (
        type(active_bit) is not int
        or active_bit not in openings
        or mask & (1 << active_bit)
        or not 0 < fraction < 1
    ):
        raise ValueError("Use an uncompleted opening and a depth fraction between zero and one.")

    completed = tuple(opening for bit, opening in openings.items() if mask & (1 << bit))
    stock = _prepare(tuple(spec.items()), completed, openings.get(active_bit))
    if active_bit is None:
        return list(stock.fixed)

    top_z = portable._coordinate(spec["thickness"])
    # Keep a distinct floor for a positive fraction smaller than floating-point resolution.
    floor_z = min(top_z * (1 - fraction), math.nextafter(top_z, 0.0))
    floor = portable._embed(2, floor_z)
    top = portable._embed(2, top_z)
    return [
        *stock.fixed,
        *portable._cap(stock.floor, floor, reverse=False),
        *portable._walls(stock.floor_edges, floor, top),
    ]
