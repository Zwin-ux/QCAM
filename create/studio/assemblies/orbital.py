"""Original display-only microsatellite concept for civilian weather research."""

import math

from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon, BRepBuilderAPI_Transform
from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
from OCP.gp import gp_Pnt

from studio.assemblies.scene import transform


TITLE = "Orbital Weather Survey"
SUMMARY = (
    "A folded amber observation satellite concept with cobalt tile wings and a canted optical instrument."
)
VIEW = (-62, 26)
EDITABLE = {
    "group": "Survey instrument",
    "name": "Optical mounting plate",
    "spec": {
        "kind": "plate",
        "units": "mm",
        "length": 62.0,
        "width": 42.0,
        "thickness": 4.0,
        "corner_radius": 6.0,
        "hole_diameter": 4.2,
        "inset_x": 10.0,
        "inset_y": 10.0,
        "slot_length": 0.0,
        "slot_width": 0.0,
    },
}

_FOLD = "Folded enclosure"
_FRAME = "Titanium frame"
_FITTINGS = "Exterior fittings"
_OPTIC = EDITABLE["group"]
_TIP = 8.0
_INSTRUMENT_TILT = 110.0
_INSTRUMENT_Y = -61.5
_INSTRUMENT_Z = 48.5
_INSTRUMENT_STANDOFF = 2.0


def _octagon(x, y, c):
    return (
        (-x + c, -y),
        (x - c, -y),
        (x, -y + c),
        (x, y - c),
        (x - c, y),
        (-x + c, y),
        (-x, y - c),
        (-x, -y + c),
    )


def _folded(stations):
    loft = BRepOffsetAPI_ThruSections(True, True, 1e-7)
    loft.CheckCompatibility(False)
    for x, y, c, z, shift in stations:
        ring = BRepBuilderAPI_MakePolygon()
        for a, b in _octagon(x, y, c):
            ring.Add(gp_Pnt(a, b + shift, z))
        ring.Close()
        loft.AddWire(ring.Wire())
    loft.Build()
    if not loft.IsDone():
        raise ValueError("Could not form the folded exterior.")
    return loft.Shape()


def _in_frame(shape, position, rotation):
    return BRepBuilderAPI_Transform(shape, transform(position, rotation).Inverted(), False).Shape()


def _foil_band(s, x, y, corner, height):
    # An inset octagon leaves a constant-width folded lap around the shell.
    lap = 1.25
    inner = _octagon(x - lap, y - lap, corner - (2 - math.sqrt(2)) * lap)
    return s.cut(s.prism(_octagon(x, y, corner), height), s.prism(inner, height + 1))


def _body(s):
    belly = _folded(((38, 43, 12, 19, 0), (47, 54, 13, 30, 0)))
    wrap = _folded(((47, 54, 13, 30, 0), (48.5, 56, 12, 45, 0), (48.5, 56, 12, 79, 0), (43.0, 52, 14, 89, 4)))
    crown = _folded(((43, 52, 14, 89, 4), (37, 44, 11, 99, 7), (25, 34, 9, 110, 10)))
    corner_rail = s.box((6.3, 6.6, 60), r=1.6)
    corner_end = s.slab((11.2, 12, 4), r=2.6)
    corner_end_levels = (28.6, 87.45)
    underside_rail = s.slab((54, 5.6, 3.8), r=2.35)
    underside_lug = s.slab((10, 6.3, 4.8), r=2.5)
    underside_rail_z = 18.85
    underside_lug_z = 17.2

    def corner_pose(sign, front):
        return (sign * 47.15, front * 43.0, 58.0), (0, 0, front * sign * 17)

    fold_panel = s.prism(((-17, -12), (-8, -21.5), (17, -15), (19, 9), (6, 19), (-18, 14)), 1.1)
    crease = s.slab((1.0, 24.5, 0.52), r=0.4)
    rivet = s.cyl(1.55, 0.65)
    seated_end = s.cut(corner_end, s.move(rivet, (0, 0, 2.05)))
    corner_seats = []
    crown_seats = []
    cradle_seats = []
    folds = {}
    for sign in (-1, 1):
        y = sign * 35.5
        cradle_seats.append(s.move(underside_rail, (0, y, underside_rail_z)))
        cradle_seats.extend(s.move(underside_lug, (x, y, underside_lug_z)) for x in (-19, 19))
        for front in (-1, 1):
            position, rotation = corner_pose(sign, front)
            x, y, _ = position
            rail_seat = s.move(corner_rail, position, rotation)
            end_seats = [s.move(corner_end, (x, y, z)) for z in corner_end_levels]
            corner_seats.extend((rail_seat, *end_seats))
            crown_seats.append(end_seats[-1])
            cradle_seats.extend((rail_seat, end_seats[0]))

            panel_pose = (sign * 48.65, front * 24, 57.9), (0, 90 * sign, 0)
            edge_pose = (sign * 49.1, front * 23, 63.2), (front * 17, 90 * sign, 0)
            edge = s.move(crease, *edge_pose)
            panel = s.cut(fold_panel, _in_frame(edge, *panel_pose))
            folds[sign, front] = (panel, panel_pose, edge_pose, s.move(panel, *panel_pose), edge)

    foil_seats = [shape for _, _, _, panel, edge in folds.values() for shape in (panel, edge)]
    lower_z, upper_z = 38.0, 74.2
    lower_seam = _foil_band(s, 48.2, 55, 13, 1.6)
    # Rebate the top lap over the side panels, leaving its inboard web continuous.
    upper_seam = s.cut(
        _foil_band(s, 48.8, 56.3, 12, 1.45),
        *(s.move(panel, (0, 0, -upper_z)) for _, _, _, panel, _ in folds.values()),
    )
    belts = s.move(lower_seam, (0, 0, lower_z)), s.move(upper_seam, (0, 0, upper_z))
    belly = s.cut(belly, *cradle_seats)
    wrap = s.cut(wrap, *corner_seats, *belts, *foil_seats)
    crown_disk = s.prism(_octagon(19.5, 24, 7.3), 2.2)
    crown_deck_y, crown_deck_z = 11, 111.05
    crown = s.cut(crown, s.move(crown_disk, (0, crown_deck_y, crown_deck_z)), *crown_seats)
    s.add(_FRAME, "Underside titanium cradle", "silver", belly, explode=(0, 0, -20))
    s.add(_FOLD, "Folded amber wrap", "amber", wrap, explode=(0, 0, 3))
    s.add(_FOLD, "Folded crown panels", "amber", crown, explode=(0, 0, 29))
    s.add(_FOLD, "Lower foil seam", "copper", lower_seam, (0, 0, lower_z), explode=(0, 0, -5))
    s.add(_FOLD, "Upper foil seam", "copper", upper_seam, (0, 0, upper_z), explode=(0, 0, 11))

    for sign in (-1, 1):
        for front in (-1, 1):
            scatter = (sign * 23, 8 * front, 0)
            panel, panel_pose, edge_pose, placed_panel, _ = folds[sign, front]
            s.add(_FOLD, "Foil seam panel", "copper", panel, *panel_pose, scatter)
            s.add(_FOLD, "Foil folded edge", "amber", crease, *edge_pose, scatter)
            position, rotation = corner_pose(sign, front)
            x, y, rail_z = position
            seated_rail = s.cut(
                corner_rail,
                *(s.move(corner_end, (0, 0, z - rail_z), (0, 0, -rotation[2])) for z in corner_end_levels),
                *(s.move(rivet, (0, 0, z + 2.05 - rail_z)) for z in corner_end_levels),
                *(_in_frame(foil, position, rotation) for foil in (*belts, placed_panel)),
            )
            s.add(_FRAME, "Raised corner rail", "silver", seated_rail, position, rotation, scatter)
            for z in corner_end_levels:
                s.add(_FRAME, "Corner rail end", "slate", seated_end, (x, y, z), explode=scatter)
                s.add(_FRAME, "Corner rail fastener", "ink", rivet, (x, y, z + 2.05), explode=scatter)

    raised_deck = s.prism(_octagon(16.5, 22.8, 6.0), 1.55)
    insert_z = 112.79
    seated_disk = s.cut(crown_disk, s.move(raised_deck, (0, 0, insert_z - crown_deck_z)))
    s.add(
        _FITTINGS,
        "Raised crown deck",
        "silver",
        seated_disk,
        (0, crown_deck_y, crown_deck_z),
        explode=(0, 0, 37),
    )
    strips = s.slab((2.6, 19, 0.82), r=1.1)
    strip_x = (-8, 0, 8)
    witnesses = [(x, y) for x in (-14.5, 14.5) for y in (-4, 26)]
    face = s.cut(
        raised_deck,
        *(s.move(strips, (x, 14 - crown_deck_y, 113.97 - insert_z)) for x in strip_x),
        *(s.move(rivet, (x, y - crown_deck_y, 113.82 - insert_z)) for x, y in witnesses),
    )
    s.add(_FITTINGS, "Crown deck insert", "carbon", face, (0, crown_deck_y, insert_z), explode=(0, 0, 37))
    for x in strip_x:
        s.add(
            _FITTINGS,
            "Deck glint strip",
            "sky",
            strips,
            (x, 14, 113.97),
            explode=(0, 0, 37),
        )
    for x, y in witnesses:
        s.add(_FITTINGS, "Deck corner witness", "silver", rivet, (x, y, 113.82), explode=(0, 0, 37))

    trim = s.cut(
        underside_rail,
        *(s.move(underside_lug, (x, 0, underside_lug_z - underside_rail_z)) for x in (-19, 19)),
    )
    for sign in (-1, 1):
        s.add(
            _FRAME,
            "Underside rail",
            "slate",
            trim,
            (0, sign * 35.5, underside_rail_z),
            explode=(0, sign * 9, -23),
        )
        for x in (-19, 19):
            s.add(
                _FRAME,
                "Cradle lug",
                "silver",
                underside_lug,
                (x, sign * 35.5, underside_lug_z),
                explode=(0, sign * 9, -23),
            )
    return (wrap, belly, belts[0]), {
        sign: tuple(folds[sign, front][3] for front in (-1, 1)) for sign in (-1, 1)
    }


def _wing_position(sign, distance, y, normal):
    a = math.radians(_TIP)
    return (
        sign * (55 + distance * math.cos(a) - normal * math.sin(a)),
        y,
        (59 + distance * math.sin(a) + normal * math.cos(a)),
    )


def _wing(s, sign, foil_panels):
    group = "Port solar wing" if sign < 0 else "Starboard solar wing"
    tilt = (0, -sign * _TIP, 0)
    hinge_axis = (90, 0, 0)
    frame_shift = (sign * 21, 0, 4)
    panel_shift = (sign * 38, 0, 14)
    cell_shift = (sign * 40, 0, 21)
    wing_plate = s.slab((52.5, 76, 3.9), r=3)
    wing_insert = s.slab((48.75, 71, 1.1), r=2.95)
    cell = s.slab((14.85, 15.6, 0.92), r=0.85)
    cell_bus = s.move(s.slab((13.1, 0.62, 0.335), r=0.28), (0, 0, 0.0075))
    edge_bar = s.slab((45.5, 1.85, 1.3), r=0.72)
    edge_end = s.slab((3.5, 4.3, 1.05), r=1.26)
    boom = s.box((167, 5.2, 3.9), r=1)
    spar = s.box((42.5, 3.5, 3.6), r=1)
    pin = s.cyl(2.7, 1.35)
    cleat = s.box((14, 14, 9), r=2)
    rim_bead = s.cyl(5.3, 4.3)
    collar = s.cyl(6.2, 24.5)
    washer_offsets = (-11.4, 11.4)
    hinge_distance, hinge_normal = 7.5, -0.8
    pin_scale = 1.21
    hardware = (
        (collar, 0.0),
        *((rim_bead, offset) for offset in washer_offsets),
        *((pin, offset * pin_scale) for offset in washer_offsets),
    )

    # Pocket the carrier for the bonded bed and the existing canted brace.
    cross_rotation = (0, -sign * _TIP, 90)
    center = _wing_position(sign, 33, 0, 0)
    brace = s.move(spar, _wing_position(sign, 33, 0, -5.5), cross_rotation)
    wing_plate = s.cut(wing_plate, s.move(wing_insert, (0, 0, 2.35)), _in_frame(brace, center, tilt))

    # All six banks use the same shallow cell pockets and edge-hardware seats.
    tile_centers = tuple((x * 16.55, (y - 1.5) * 16.55) for x in (-1, 0, 1) for y in range(4))
    wing_insert = s.cut(
        wing_insert,
        *(s.move(cell, (x, y, 3.2 - 2.35)) for x, y in tile_centers),
        *(s.move(edge_bar, (0, y, 2.88 - 2.35)) for y in (-35.25, 35.25)),
        *(s.move(edge_end, (x, y, 2.85 - 2.35)) for x in (-24, 24) for y in (-35.25, 35.25)),
    )
    edge_bar = s.cut(edge_bar, *(s.move(edge_end, (x, 0, 2.85 - 2.88)) for x in (-24, 24)))

    def hinge_relief(piece, distance, y, normal):
        # Y is shared by the wing and the hinge. Local X is mirrored at port.
        relief = (
            s.move(shape, (sign * (hinge_distance - distance), offset - y, hinge_normal - normal), hinge_axis)
            for shape, offset in hardware
        )
        return s.cut(piece, *relief)

    cheek_position = _wing_position(sign, 1.0, 0, -0.3)
    cheek = s.cut(
        hinge_relief(cleat, 1.0, 0, -0.3), *(_in_frame(panel, cheek_position, tilt) for panel in foil_panels)
    )
    s.add(
        group,
        "Inner transition cheek",
        "carbon",
        cheek,
        cheek_position,
        tilt,
        frame_shift,
    )
    s.add(
        group,
        "Wide hinge collar",
        "silver",
        s.cut(collar, *(s.move(rim_bead, (0, 0, -y)) for y in washer_offsets)),
        _wing_position(sign, hinge_distance, 0, hinge_normal),
        hinge_axis,
        frame_shift,
    )
    for y in washer_offsets:
        pin_y = y * pin_scale
        s.add(
            group,
            "Hinge end washer",
            "amber",
            s.cut(rim_bead, s.move(pin, (0, 0, y - pin_y))),
            _wing_position(sign, hinge_distance, y, hinge_normal),
            hinge_axis,
            frame_shift,
        )
        s.add(
            group,
            "Hinge pin head",
            "ink",
            pin,
            _wing_position(sign, hinge_distance, pin_y, hinge_normal),
            hinge_axis,
            frame_shift,
        )
    for y in (-27, 27):
        s.add(
            group, "Titanium wing boom", "silver", boom, _wing_position(sign, 90, y, -3.9), tilt, frame_shift
        )
    for bank in range(3):
        center = 33.0 + 55 * bank
        s.add(
            group,
            "Solar bank backing",
            "carbon",
            wing_plate if bank else hinge_relief(wing_plate, center, 0, 0),
            _wing_position(sign, center, 0, 0),
            tilt,
            panel_shift,
        )
        s.add(
            group,
            "Inset cobalt bed",
            "ink",
            wing_insert if bank else hinge_relief(wing_insert, center, 0, 2.35),
            _wing_position(sign, center, 0, 2.35),
            tilt,
            panel_shift,
        )
        for y in (-35.25, 35.25):
            s.add(
                group,
                "Silver edge strip",
                "silver",
                edge_bar,
                _wing_position(sign, center, y, 2.88),
                tilt,
                panel_shift,
            )
            for dx in (-24, 24):
                s.add(
                    group,
                    "Gold edge cleat",
                    "amber",
                    edge_end,
                    _wing_position(sign, center + dx, y, 2.85),
                    tilt,
                    panel_shift,
                )
        s.add(
            group,
            "Back cross brace",
            "slate",
            spar,
            _wing_position(sign, center, 0, -5.5),
            cross_rotation,
            frame_shift,
        )
        for column in range(3):
            x = center + (column - 1) * 16.55
            for row in range(4):
                y = (row - 1.5) * 16.55
                shade = "blue" if (row + column + bank) % 7 else "glass"
                # Only the two innermost center tiles reach the hinge barrel.
                if bank == 0 and column == 0 and row in (1, 2):
                    seated_cell = hinge_relief(cell, x, y, 3.2)
                else:
                    seated_cell = cell
                s.add(
                    group,
                    "Cobalt solar tile",
                    shade,
                    seated_cell,
                    _wing_position(sign, x, y, 3.2),
                    tilt,
                    cell_shift,
                )
                if row in (0, 3):
                    color = "sky" if (bank + column + row) % 4 else "silver"
                    s.add(
                        group,
                        "Tile edge conductor",
                        color,
                        cell_bus,
                        _wing_position(sign, x, y + (-5.7 if row == 0 else 5.7), 3.82),
                        tilt,
                        cell_shift,
                    )


def _instrument_position(x, height, normal):
    a = math.radians(_INSTRUMENT_TILT)
    normal += _INSTRUMENT_STANDOFF
    return (
        x,
        _INSTRUMENT_Y + height * math.cos(a) - normal * math.sin(a),
        (_INSTRUMENT_Z + height * math.sin(a) + normal * math.cos(a)),
    )


def _instrument(s, enclosure):
    angle = (_INSTRUMENT_TILT, 0, 0)
    plate_shift = (0, -26, -10)
    ring_shift = (0, -43, -16)
    glass_shift = (0, -55, -22)
    spec = EDITABLE["spec"]
    outline = s.slab((spec["length"], spec["width"], spec["thickness"]), r=spec["corner_radius"])
    drill = s.cyl(spec["hole_diameter"] / 2, 2 * spec["thickness"])
    x = spec["length"] / 2 - spec["inset_x"]
    y = spec["width"] / 2 - spec["inset_y"]
    plate = s.cut(outline, *(s.move(drill, (a, b, 0)) for a in (-x, x) for b in (-y, y)))
    support = s.move(s.slab((53.0, 36, 8.0), r=4.5), _instrument_position(0, 0, -6.0), angle)
    support = s.cut(support, *enclosure)
    s.add(
        _OPTIC,
        "Canted instrument housing",
        "carbon",
        support,
        explode=(0, -11, -4),
    )
    s.add(_OPTIC, EDITABLE["name"], "silver", plate, _instrument_position(0, 0, 0), angle, plate_shift)
    for a in (-x, x):
        for b in (-y, y):
            s.add(
                _OPTIC,
                "Plate hole collar",
                "slate",
                s.cyl(3.2, 0.55, bore=2.14),
                _instrument_position(a, b, 2.275),
                angle,
                plate_shift,
            )

    optical_stack = (
        ("Inset base", "ink", s.cyl(17.0, 3.2), 3.6),
        ("Main cylindrical bezel", "carbon", s.cyl(15.5, 5.8, bore=11.75), 7.3),
        ("Bezel trim ring", "silver", s.cyl(15.8, 0.65, bore=11.9), 10.43),
        ("Orbital optical shade", "slate", s.cyl(14.1, 4.65, bore=11.45), 12.6),
        ("Blue lens surround", "blue", s.cyl(12.6, 1.5, bore=10.5), 14.35),
        ("Optical glass backing", "glass", s.move(s.cyl(10.7, 1.225), (0, 0, -0.0125)), 14.8),
        ("Optical glass cap", "glass", s.frustum(10.60, 9.6, 0.9), 15.85),
    )
    for index, (name, color, shape, depth) in enumerate(optical_stack):
        if index < 5:
            _, _, mate, mate_depth = optical_stack[index + 1]
            shape = s.cut(shape, s.move(mate, (0, 0, mate_depth - depth)))
        shift = glass_shift if color == "glass" else ring_shift
        s.add(_OPTIC, name, color, shape, _instrument_position(0, -1.0, depth), angle, shift)
    s.add(
        _OPTIC,
        "Lens glass glint",
        "sky",
        s.move(s.slab((4.0, 1.1, 0.155), r=0.50), (0, 0, 0.0375)),
        _instrument_position(4.2, 2.75, 16.34),
        angle,
        glass_shift,
    )
    s.add(
        _OPTIC,
        "Lens glass dot",
        "cyan",
        s.move(s.cyl(0.58, 0.23), (0, 0, 0.035)),
        _instrument_position(6.9, 1.7, 16.38),
        angle,
        glass_shift,
    )

    for sign in (-1, 1):
        s.add(
            _OPTIC,
            "Lower trim marker",
            "blue",
            s.slab((5.25, 1.85, 0.48), r=0.8),
            _instrument_position(sign * 24, -15.5, 2.24),
            angle,
            plate_shift,
        )


def build(s):
    """Populate the scene with original exterior solids."""
    enclosure, foil_panels = _body(s)
    _wing(s, -1, foil_panels[-1])
    _wing(s, 1, foil_panels[1])
    _instrument(s, enclosure)
