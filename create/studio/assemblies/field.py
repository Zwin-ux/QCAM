"""Illustrative enclosure for a portable civilian field survey recorder."""

import math

from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
from OCP.TopLoc import TopLoc_Location

import exact
import schema


TITLE = "Field Survey Recorder"
SUMMARY = "A low slate enclosure with machined fins, an orange carry rail and removable instrument plates."
VIEW = (-55, 26)

INTERFACE_GROUP = "Front interface"
INTERFACE_NAME = "Slotted interface plate"
INTERFACE_SPEC = dict(
    kind="plate",
    length=160,
    width=34,
    thickness=4,
    corner_radius=5,
    hole_diameter=5,
    inset_x=10,
    inset_y=9,
    slot_length=66,
    slot_width=13,
)
EDITABLE = dict(group=INTERFACE_GROUP, name=INTERFACE_NAME, spec=dict(INTERFACE_SPEC, units="mm"))


_FRONT = (90, 0, 0)
_REAR = (-90, 0, 0)
_PANEL_Z = 35.0
_FRONT_PANEL_Y = -66.15
_FRONT_SEAL_Y = -63.575
_REAR_SEAL_Y = 62.95
_REAR_PANEL_Y = 65.1
_SHOE_CENTERS = ((-77, -42), (-77, 42), (77, -42), (77, 42))
_SHOE_SADDLE_Z = 3.52
_SHOE_SADDLE_THICKNESS = 1.8
_INSERT_POSITION = (0, 4, 2.7)
_FIN_BED_POSITION = (-7, 3, 63)
_INSET_RAIL_POSITION = (74, 4, 62.8)
_LID_STATION_X, _LID_STATION_Y = 86, 48
_LID_STATIONS = tuple(
    (sign * _LID_STATION_X, y) for y in (-_LID_STATION_Y, _LID_STATION_Y) for sign in (1, -1)
)
_LID_SEAT_RADIUS, _LID_SEAT_DEPTH, _LID_SEAT_Z = 3.6, 0.85, 62.35
_LID_SOCKET_RADIUS, _LID_SOCKET_DEPTH, _LID_SOCKET_Z = 2.6, 1.35, 62.96
_CARRY_STATIONS = (-46, 46)
_CARRY_SEAT_X, _CARRY_SEAT_Z = 96, 62.4


def _frame(s, outer, inner, depth, outer_radius, inner_radius):
    return s.cut(s.slab((*outer, depth), r=outer_radius), s.slab((*inner, depth + 2), r=inner_radius))


def _socket(s, radius, depth):
    blank = s.cyl(radius, depth)
    slot = s.slab((radius * 1.35, radius * 0.38, depth * 0.8), r=radius * 0.15)
    return s.cut(blank, s.move(slot, (0, 0, depth * 0.5), (0, 0, 27)))


def _shoe_saddle(s):
    return s.slab((25, 19, _SHOE_SADDLE_THICKNESS), r=4)


def _pocket_slab(s, slab, *tools):
    """Cut in the stock frame so the original STEP occurrence origin is retained."""
    frame = slab.Location()
    to_stock = frame.Inverted()
    result = s.cut(slab.Located(TopLoc_Location()), *(tool.Moved(to_stock) for tool in tools))
    return result.Moved(frame)


def _enclosure_gasket(s):
    return _frame(s, (205.6, 123.6), (194, 112), 1.0, 10.5, 8)


def _lid_fastener(s):
    socket = _socket(s, _LID_SOCKET_RADIUS, _LID_SOCKET_DEPTH)
    ring = s.cyl(_LID_SEAT_RADIUS, _LID_SEAT_DEPTH, bore=2.3)
    ring = s.cut(ring, s.move(socket, (0, 0, _LID_SOCKET_Z - _LID_SEAT_Z)))
    return ring, socket


def _carry_mount_seat(s, sign, y):
    shoe = s.slab((17, 16, 1.7), r=3.7)
    x = sign * (_LID_STATION_X - _CARRY_SEAT_X)
    y = math.copysign(_LID_STATION_Y, y) - y
    # An open, stepped fastener clearance is continuous with the edge of the shoe.
    return _pocket_slab(
        s,
        shoe,
        s.move(s.cyl(_LID_SEAT_RADIUS, _LID_SEAT_DEPTH), (x, y, _LID_SEAT_Z - _CARRY_SEAT_Z)),
        s.move(s.cyl(_LID_SOCKET_RADIUS, _LID_SOCKET_DEPTH), (x, y, _LID_SOCKET_Z - _CARRY_SEAT_Z)),
    )


def _inset_rail(s):
    return s.slab((9, 72, 1.7), r=3)


def _underside_insert(s):
    return s.slab((65, 28, 1.5), r=4)


def _fin_bed(s):
    return s.slab((145, 87, 2.4), r=7)


def _front_seal(s):
    return _frame(s, (161.6, 35.6), (148, 28), 1.15, 5.6, 4.0)


def _rear_seal(s):
    return _frame(s, (158, 33), (142, 24), 1.15, 5.5, 4)


def _enclosure(s):
    group = "Enclosure"
    pan = s.box((202, 120, 13), r=4)
    pan_z = 9.5
    insert_x, insert_y, insert_z = _INSERT_POSITION
    pan = s.cut(
        pan,
        s.move(s.slab((188, 106, 12), r=9), (0, 0, 4)),
        *(s.move(_shoe_saddle(s), (x, y, _SHOE_SADDLE_Z - pan_z)) for x, y in _SHOE_CENTERS),
        s.move(_underside_insert(s), (insert_x, insert_y, insert_z - pan_z)),
        s.move(_enclosure_gasket(s), (0, 0, 16.45 - pan_z)),
    )
    s.add(group, "Lower machined pan", "carbon", pan, (0, 0, pan_z), explode=(0, 0, -28))

    shell = _frame(s, (208, 126), (192, 110), 36, 11, 8)
    front_window = s.move(s.slab((70, 17, 18), r=7), (0, -59, 0), _FRONT)
    rear_window = s.move(s.slab((136, 19, 18), r=5), (0, 60, 0), _REAR)
    screw_seat = s.cyl(2.51, 9)
    shell = s.cut(
        shell,
        front_window,
        rear_window,
        s.move(_rear_seal(s), (0, _REAR_SEAL_Y, 0), _REAR),
        *(s.move(screw_seat, (x, -62.0, z), _FRONT) for x in (-70, 70) for z in (-8, 8)),
    )
    s.add(group, "Ported slate midframe", "slate", shell, (0, 0, 35))
    for level, label, direction in (
        (16.45, "Base perimeter gasket", -17),
        (53.5, "Lid perimeter gasket", 16),
    ):
        gasket = _enclosure_gasket(s)
        s.add(group, label, "rubber", gasket, (0, 0, level), explode=(0, 0, direction))

    lid_z = 58
    bed_x, bed_y, bed_z = _FIN_BED_POSITION
    rail_x, rail_y, rail_z = _INSET_RAIL_POSITION
    top_seat, top_fastener = _lid_fastener(s)
    # Form the lid registers for the trim and carry feet at their installed depths.
    lid = s.cut(
        s.box((204, 122, 8), r=3.2),
        s.move(_fin_bed(s), (bed_x, bed_y, bed_z - lid_z)),
        s.move(_inset_rail(s), (rail_x, rail_y, rail_z - lid_z)),
        *(s.move(top_seat, (x, y, _LID_SEAT_Z - lid_z)) for x, y in _LID_STATIONS),
        *(
            s.move(_carry_mount_seat(s, sign, y), (sign * _CARRY_SEAT_X, y, _CARRY_SEAT_Z - lid_z))
            for sign in (-1, 1)
            for y in _CARRY_STATIONS
        ),
    )
    s.add(group, "Rounded upper lid", "slate", lid, (0, 0, lid_z), explode=(0, 0, 31))
    for i, (x, y) in enumerate(_LID_STATIONS, 1):
        s.add(group, f"Lid seat {i}", "ink", top_seat, (x, y, _LID_SEAT_Z), explode=(0, 0, 31))
        s.add(group, f"Lid socket {i}", "silver", top_fastener, (x, y, _LID_SOCKET_Z), explode=(0, 0, 35))


def _thermal(s):
    group = "Finned lid"
    fins = []
    for index in range(13):
        length = 128 - 3 * abs(index - 6)
        h = 5.8 - 0.22 * abs(index - 6)
        x = length / 2
        fin = s.prism(
            ((-x, -0.75), (-x + 5, -1.35), (x - 7, -1.35), (x, -0.3), (x - 3, 1.35), (-x + 4, 1.35)), h
        )
        fins.append((fin, (-9, -33 + 6 * index, 64.15 + h / 2)))
    clamp = s.slab((14, 5, 1.35), r=1.6)
    clamps = ((-68, -37, 64.6), (52, -37, 64.6), (-68, 43, 64.6), (52, 43, 64.6))
    bx, by, bz = _FIN_BED_POSITION
    bed = _pocket_slab(
        s,
        _fin_bed(s),
        *(s.move(fin, (x - bx, y - by, z - bz)) for fin, (x, y, z) in fins),
        *(s.move(clamp, (x - bx, y - by, z - bz)) for x, y, z in clamps),
    )
    s.add(group, "Recessed fin bed", "ink", bed, _FIN_BED_POSITION, explode=(0, 0, 45))
    for index, (fin, position) in enumerate(fins):
        s.add(
            group,
            f"Tapered fin {index + 1:02}",
            "carbon" if index % 2 else "slate",
            fin,
            position,
            explode=(0, 0, 45),
        )
    for index, position in enumerate(clamps, 1):
        s.add(group, f"Fin-bed clamp {index}", "silver", clamp, position, explode=(0, 0, 48))
    witness = s.slab((4.2, 7.2, 0.85), r=1.4)
    witness_stations = (-21, -8, 5, 18, 31)
    rx, ry, rz = _INSET_RAIL_POSITION
    rail = _pocket_slab(
        s, _inset_rail(s), *(s.move(witness, (0, y - ry, 64.0 - rz)) for y in witness_stations)
    )
    s.add(group, "Top-side inset rail", "carbon", rail, _INSET_RAIL_POSITION, explode=(0, 0, 43))
    for index, y in enumerate(witness_stations, 1):
        s.add(group, f"Rail witness {index}", "slate", witness, (rx, y, 64.0), explode=(0, 0, 45))


def _front(s):
    group = INTERFACE_GROUP
    outward = (0, -24, 1)
    spec = schema.validate(INTERFACE_SPEC)
    plate = s.move(exact._plate(spec), (0, 0, -spec["thickness"] / 2))
    s.add(
        group,
        "Front perimeter seal",
        "rubber",
        _front_seal(s),
        (0, _FRONT_SEAL_Y, _PANEL_Z),
        _FRONT,
        (0, -14, 0),
    )
    s.add(group, INTERFACE_NAME, "slate", plate, (0, _FRONT_PANEL_Y, _PANEL_Z), _FRONT, outward)

    # The window extends through the slot. Its retaining lip seats behind the plate.
    clear = s.move(s.slab((64.7, 11.5, 4.36), r=5.6), (0, 0, 2.08))
    lip = s.move(s.slab((68.0, 14.6, 0.5), r=6.6), (0, 0, -0.25))
    window = BRepAlgoAPI_Fuse(clear, lip)
    if not window.IsDone():
        raise ValueError("Could not join the window and its retaining lip.")
    s.add(group, "Smoked central window", "glass", window.Shape(), (0, -64.15, _PANEL_Z), _FRONT, (0, -29, 1))
    s.add(
        group,
        "Window lower edge highlight",
        "ink",
        s.slab((47, 1.0, 0.5), r=0.42),
        (-1, -68.66, 31.7),
        _FRONT,
        (0, -29, 1),
    )
    for index, (x, length, color) in enumerate(
        ((-23, 7, "cyan"), (-11, 10, "sky"), (4, 13, "cyan"), (20, 5, "amber")), 1
    ):
        s.add(
            group,
            f"Window visual marker {index}",
            color,
            s.slab((length, 1.5, 0.4), r=0.68),
            (x, -68.61, 35.8),
            _FRONT,
            (0, -29, 1),
        )

    screw = _socket(s, 3.25, 1.7)
    for index, (x, z) in enumerate(((x, z) for x in (-70, 70) for z in (27, 43)), 1):
        s.add(
            group,
            f"Front screw seat {index}",
            "ink",
            s.cyl(3.6, 0.65, bore=2.5),
            (x, -68.475, z),
            _FRONT,
            outward,
        )
        s.add(group, f"Front socket screw {index}", "silver", screw, (x, -69.65, z), _FRONT, (0, -34, 1))

    button_y, witness_y = -70.03, -71.47
    witness = s.slab((2.4, 0.65, 0.38), r=0.29)
    button = s.cut(s.frustum(4.85, 4.2, 2.6), s.move(witness, (0, 0, button_y - witness_y)))
    for side, x in (("Left", -51), ("Right", 51)):
        s.add(
            group,
            f"{side} button gasket",
            "ink",
            s.cyl(6.35, 1.4, bore=4.85),
            (x, -68.85, _PANEL_Z),
            _FRONT,
            outward,
        )
        s.add(
            group,
            f"{side} domed button",
            "carbon",
            button,
            (x, button_y, _PANEL_Z),
            _FRONT,
            (0, -31, 1),
        )
        s.add(
            group,
            f"{side} button witness",
            "silver",
            witness,
            (x, witness_y, _PANEL_Z),
            _FRONT,
            (0, -31, 1),
        )


def _rear(s):
    group = "Rear fittings"
    outward = (0, 26, 1)
    seats = ((-52, 7.15), (-28, 5.45), (37, 7.5), (60, 6.2))
    gasket_y, collar_y = 67.18, 68.52
    well_y, back_y, pad_y = 67.55, 66.25, 67.1
    screw_y = 67.45
    gaskets = [s.cyl(radius + 1.25, 0.9, bore=radius) for _, radius in seats]
    well = _frame(s, (30, 15), (24.5, 9.5), 2.15, 2.9, 1.9)
    screw = _socket(s, 2.35, 1.6)
    screw_positions = [(x, y) for x in (-69, 69) for y in (-10, 10)]
    seal = _rear_seal(s)
    # Keep the through openings and add the fitting, socket and screw registers.
    panel = s.cut(
        s.slab((156, 31, 3.5), r=5),
        *(s.move(s.cyl(radius, 6), (x, 0, 0)) for x, radius in seats),
        s.move(s.slab((28, 13, 6), r=2.4), (5, 0, 0)),
        *(s.move(s.cyl(1.8, 6), (x, y, 0)) for x, y in screw_positions),
        s.move(seal, (0, 0, _REAR_SEAL_Y - _REAR_PANEL_Y)),
        *(s.move(gasket, (x, 0, gasket_y - _REAR_PANEL_Y)) for (x, _), gasket in zip(seats, gaskets)),
        s.move(well, (5, 0, well_y - _REAR_PANEL_Y)),
        *(s.move(screw, (x, y, screw_y - _REAR_PANEL_Y)) for x, y in screw_positions),
    )
    s.add(
        group,
        "Rear perimeter seal",
        "rubber",
        seal,
        (0, _REAR_SEAL_Y, _PANEL_Z),
        _REAR,
        (0, 15, 0),
    )
    s.add(group, "Recessed rear panel", "carbon", panel, (0, _REAR_PANEL_Y, _PANEL_Z), _REAR, outward)

    pin = s.cyl(0.65, 1.7)
    insert_y, pin_y = 68.1, 69.2
    for index, ((x, radius), gasket) in enumerate(zip(seats, gaskets), 1):
        s.add(
            group,
            f"Rear fitting gasket {index}",
            "rubber",
            gasket,
            (x, gasket_y, _PANEL_Z),
            _REAR,
            outward,
        )
        s.add(
            group,
            f"Rear fitting collar {index}",
            "silver",
            s.cyl(radius, 4.4, bore=radius - 1.4),
            (x, collar_y, _PANEL_Z),
            _REAR,
            (0, 34, 2),
        )
        pin_positions = [
            (radius * 0.37 * math.cos(a), -radius * 0.37 * math.sin(a))
            for a in map(math.radians, (0, 120, 240))
        ]
        insert = s.cut(
            s.cyl(radius - 1.4, 1.5),
            *(s.move(pin, (u, v, pin_y - insert_y)) for u, v in pin_positions),
        )
        s.add(
            group,
            f"Rear socket insert {index}",
            "ink",
            insert,
            (x, insert_y, _PANEL_Z),
            _REAR,
            (0, 34, 2),
        )
        for contact, (u, v) in enumerate(pin_positions, 1):
            s.add(
                group,
                f"Rear socket {index} contact {contact}",
                "copper",
                pin,
                (x + u, pin_y, _PANEL_Z - v),
                _REAR,
                (0, 34, 2),
            )

    pad = s.slab((1.3, 3, 0.7), r=0.55)
    pads = (-3, 1, 5, 9, 13)
    back = s.slab((25, 10, 1.2), r=1.95)
    well = s.cut(well, s.move(back, (0, 0, back_y - well_y)))
    s.add(group, "Rectangular socket frame", "silver", well, (5, well_y, _PANEL_Z), _REAR, outward)
    back = _pocket_slab(s, back, *(s.move(pad, (x - 5, 0, pad_y - back_y)) for x in pads))
    s.add(
        group,
        "Rectangular socket back",
        "ink",
        back,
        (5, back_y, _PANEL_Z),
        _REAR,
        outward,
    )
    for index, x in enumerate(pads, 1):
        s.add(
            group,
            f"Rectangular socket contact {index}",
            "copper",
            pad,
            (x, pad_y, _PANEL_Z),
            _REAR,
            outward,
        )
    for index, (x, y) in enumerate(screw_positions, 1):
        s.add(
            group, f"Rear socket screw {index}", "slate", screw, (x, screw_y, _PANEL_Z - y), _REAR, (0, 32, 2)
        )


def _rotate(x, y, angle):
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return c * x - s * y, s * x + c * y


def _guards(s):
    group = "Corner protection"
    profile = (
        (6, -15),
        (12, -15),
        (15, -10),
        (15, 3),
        (7, 13),
        (1, 16),
        (-11, 16),
        (-15, 12),
        (-15, 6),
        (-4, 6),
        (3, 2),
        (6, -3),
    )
    guard_z, guard_depth = 35, 36
    belt_depth = 1.45
    upper_z, lower_z = 53.3, 16.5
    upper_seat = upper_z - belt_depth / 2
    lower_seat = lower_z + belt_depth / 2
    tongue_x, tongue_depth = 12, 4
    tongue = s.slab((2.4, 7, tongue_depth), r=0.65)
    relief = s.cut(
        s.box((40, 40, tongue_depth)),
        s.move(s.slab((2.4, 7, tongue_depth + 2), r=0.65), (tongue_x, 0, 0)),
    )
    # Shoulder the rubber against both bands and retain a locating tongue at each end.
    outer = s.cut(
        s.prism(profile, guard_depth),
        s.move(relief, (0, 0, upper_seat - guard_z + tongue_depth / 2)),
        s.move(relief, (0, 0, lower_seat - guard_z - tongue_depth / 2)),
    )
    belt = s.prism(profile, belt_depth)
    top_pocket_z = guard_z + guard_depth / 2 - upper_z - tongue_depth / 2
    bottom_pocket_z = guard_z - guard_depth / 2 - lower_z + tongue_depth / 2
    clearance = s.slab((208.35, 126.35, 55), r=11.15)
    plate_clearance = s.slab((160.5, 34.5, 4.5), r=5)
    socket = _socket(s, 2.4, 1.35)
    for label, x, y, angle in (
        ("Right rear", 94, 53, 0),
        ("Left rear", -94, 53, 90),
        ("Left front", -94, -53, 180),
        ("Right front", 94, -53, 270),
    ):
        rotate = (0, 0, angle)
        scatter = (x / 5, y / 3, 1)
        tool = s.move(clearance, (*_rotate(-x, -y, -angle), 0), (0, 0, -angle))
        cap = s.cut(outer, tool)
        if y < 0:
            panel_pose = (*_rotate(-x, _FRONT_PANEL_Y - y, -angle), 0)
            seal_pose = (*_rotate(-x, _FRONT_SEAL_Y - y, -angle), 0)
            cap = s.cut(
                cap,
                s.move(plate_clearance, panel_pose, (90, 0, -angle)),
                s.move(_front_seal(s), seal_pose, (90, 0, -angle)),
            )
        band = s.cut(belt, tool)
        upper = s.cut(
            band, s.move(socket, (4, 10, 54.34 - upper_z)), s.move(tongue, (tongue_x, 0, top_pocket_z))
        )
        lower = s.cut(band, s.move(tongue, (tongue_x, 0, bottom_pocket_z)))
        s.add(group, f"{label} formed guard", "rubber", cap, (x, y, guard_z), rotate, scatter)
        s.add(group, f"{label} upper edge", "slate", upper, (x, y, upper_z), rotate, scatter)
        s.add(group, f"{label} lower edge", "carbon", lower, (x, y, lower_z), rotate, scatter)
        sx, sy = _rotate(4, 10, angle)
        s.add(group, f"{label} guard socket", "silver", socket, (x + sx, y + sy, 54.34), rotate, scatter)


def _handles(s):
    group = "Carry rails"
    rail = _frame(s, (19, 111), (10.3, 87), 4.5, 8.7, 4.95)
    tower = s.box((14, 15, 10), r=2.3)
    grip = s.slab((4.25, 50, 1.6), r=1.85)
    screw = _socket(s, 2.22, 1.15)
    ridge = s.slab((2.1, 0.65, 0.36), r=0.29)
    ridge_stations = (-19, -9.5, 0, 9.5, 19)
    grip_z, ridge_z = 74.68, 75.58
    seated_grip = _pocket_slab(s, grip, *(s.move(ridge, (0, y, ridge_z - grip_z)) for y in ridge_stations))
    rail_z, tower_z, screw_z = 72.1, 66.7, 74.75
    for label, sign, material in (("Signal", 1, "orange"), ("Graphite", -1, "slate")):
        scatter = (sign * 19, 0, 22)
        seated_rail = s.cut(
            rail,
            s.move(grip, (sign * 7.2, 0, grip_z - rail_z)),
            *(s.move(screw, (0, y, screw_z - rail_z)) for y in _CARRY_STATIONS),
        )
        s.add(
            group,
            f"{label} rounded carry rail",
            material,
            seated_rail,
            (sign * 101, 0, rail_z),
            explode=scatter,
        )
        s.add(
            group,
            f"{label} hand-contact strip",
            "rubber",
            seated_grip,
            (sign * 108.2, 0, grip_z),
            explode=scatter,
        )
        for i, y in enumerate(_CARRY_STATIONS, 1):
            seated_shoe = _carry_mount_seat(s, sign, y)
            seated_tower = s.cut(
                tower,
                s.move(seated_shoe, (-sign * 2, 0, _CARRY_SEAT_Z - tower_z)),
                s.move(rail, (sign * 3, -y, rail_z - tower_z)),
            )
            s.add(
                group,
                f"{label} mount seat {i}",
                "ink",
                seated_shoe,
                (sign * _CARRY_SEAT_X, y, _CARRY_SEAT_Z),
                explode=(sign * 14, 0, 11),
            )
            s.add(
                group,
                f"{label} sculpted mount {i}",
                "carbon",
                seated_tower,
                (sign * 98, y, tower_z),
                explode=(sign * 16, 0, 17),
            )
            s.add(
                group, f"{label} rail socket {i}", "silver", screw, (sign * 101, y, screw_z), explode=scatter
            )
        for i, y in enumerate(ridge_stations, 1):
            s.add(
                group, f"{label} grip ridge {i}", "carbon", ridge, (sign * 108.2, y, ridge_z), explode=scatter
            )


def _feet(s):
    group = "Underside"
    shoe_z = 2.0
    saddle_bottom = _SHOE_SADDLE_Z - _SHOE_SADDLE_THICKNESS / 2
    shoe_top = s.move(s.box((25, 19, 4)), (0, 0, saddle_bottom - shoe_z + 2))
    shoe = s.cut(s.box((23, 17, 4.0), r=1.8), shoe_top)
    for i, (x, y) in enumerate(_SHOE_CENTERS, 1):
        outward = (x / 12, y / 9, -43)
        s.add(
            group,
            f"Retained shoe saddle {i}",
            "slate",
            _shoe_saddle(s),
            (x, y, _SHOE_SADDLE_Z),
            explode=outward,
        )
        s.add(group, f"Elastomer foot {i}", "rubber", shoe, (x, y, shoe_z), explode=outward)
    screw = _socket(s, 1.65, 0.95)
    upside_down = (180, 0, 0)
    screw_stations = (-25, 25)
    ix, iy, iz = _INSERT_POSITION
    insert = _pocket_slab(
        s,
        _underside_insert(s),
        *(s.move(screw, (x - ix, 4 - iy, 1.75 - iz), upside_down) for x in screw_stations),
    )
    s.add(group, "Unmarked underside insert", "slate", insert, _INSERT_POSITION, explode=(0, 0, -40))
    for i, x in enumerate(screw_stations, 1):
        s.add(group, f"Underside insert socket {i}", "silver", screw, (x, 4, 1.75), upside_down, (0, 0, -43))


def build(s):
    """Place the enclosure, ports and detail bodies in their assembly positions."""
    _enclosure(s)
    _thermal(s)
    _front(s)
    _rear(s)
    _guards(s)
    _handles(s)
    _feet(s)
