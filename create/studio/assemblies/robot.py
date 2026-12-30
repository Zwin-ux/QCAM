"""Original articulated handling-arm concept with an independently visible flange."""

from math import atan2, cos, degrees, hypot, radians, sin, sqrt, tau


TITLE = "Cobalt handling arm"
SUMMARY = "An articulated bench robot with pocketed links, a visible pitch-circle flange and an open parallel gripper."
VIEW = (-58, 29)
BASE_GROUP = "Mounting flange"
BASE_NAME = "120 mm bored flange"
SHOULDER = (26, 36)
ELBOW = (21.6, 31)
WRIST = (15.6, 24)
SEAL_SCALE = 1.018
EDITABLE = {
    "group": BASE_GROUP,
    "name": BASE_NAME,
    "spec": {
        "kind": "flange",
        "units": "mm",
        "diameter": 120,
        "thickness": 8,
        "bore_diameter": 60,
        "bolt_circle": 94,
        "bolt_count": 12,
        "hole_diameter": 6,
    },
}


def _shift(origin, offset):
    return tuple(a + b for a, b in zip(origin, offset))


def _circle(radius, count):
    return [(radius * cos(tau * i / count), radius * sin(tau * i / count)) for i in range(count)]


def _tapered_link(half, near_radius, far_radius, thickness):
    """Bridge two round ends with their exact common external tangents."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.GC import GC_MakeArcOfCircle
    from OCP.gp import gp_Pnt, gp_Vec

    nx = (near_radius - far_radius) / (2 * half)
    ny = sqrt(1 - nx * nx)
    low = -thickness / 2
    al = gp_Pnt(-half + nx * near_radius, -ny * near_radius, low)
    ar = gp_Pnt(half + nx * far_radius, -ny * far_radius, low)
    br = gp_Pnt(half + nx * far_radius, ny * far_radius, low)
    bl = gp_Pnt(-half + nx * near_radius, ny * near_radius, low)
    right = GC_MakeArcOfCircle(ar, gp_Pnt(half + far_radius, 0, low), br).Value()
    left = GC_MakeArcOfCircle(bl, gp_Pnt(-half - near_radius, 0, low), al).Value()
    wire = BRepBuilderAPI_MakeWire()
    for edge in (
        BRepBuilderAPI_MakeEdge(al, ar),
        BRepBuilderAPI_MakeEdge(right),
        BRepBuilderAPI_MakeEdge(br, bl),
        BRepBuilderAPI_MakeEdge(left),
    ):
        wire.Add(edge.Edge())
    face = BRepBuilderAPI_MakeFace(wire.Wire()).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, thickness)).Shape()


def _mounting(s, screws):
    spec = EDITABLE["spec"]
    thickness = spec["thickness"]
    drill = s.cyl(spec["hole_diameter"] / 2, thickness + 2)
    holes = [s.move(drill, (x, y, 0)) for x, y in _circle(spec["bolt_circle"] / 2, spec["bolt_count"])]
    flange = s.cut(s.cyl(spec["diameter"] / 2, thickness, bore=spec["bore_diameter"] / 2), *holes)
    s.add(BASE_GROUP, BASE_NAME, "silver", flange, (0, 0, thickness / 2), explode=(0, 0, -25))

    group = "Swivel pedestal"
    s.add(group, "Keyed bearing seat", "ink", s.cyl(37, 5.5, bore=30), (0, 0, 10.75), explode=(0, 0, -10))
    s.add(
        group, "Turntable bearing band", "silver", s.cyl(38, 2.8, bore=30), (0, 0, 14.9), explode=(0, 0, -4)
    )
    s.add(group, "Azimuth shell", "blue", s.cyl(38.8, 10, bore=29.5), (0, 0, 21.3), explode=(0, 0, 3))
    cover = s.cyl(38, 2.2, bore=30.3)
    cover_fasteners = _circle(34.2, 8)
    cover_seats = (s.move(s.cyl(2.25, 1.6), (x, y, 1.7)) for x, y in cover_fasteners)
    s.add(group, "Cover rim", "silver", s.cut(cover, *cover_seats), (0, 0, 27.4), explode=(0, 0, 9))
    for x, y in cover_fasteners:
        s.add(group, "Cover socket screw", "slate", screws, (x, y, 29.1), explode=(x * 0.09, y * 0.09, 14))
    foot = s.box((19, 14, 6), 1.5)
    pitch = radians(94)
    radius, width = SHOULDER
    half = width / 2

    def pin(height):
        dz = 60 - height
        return (cos(pitch) + dz * sin(pitch), -sin(pitch) + dz * cos(pitch), 0)

    face = s.cut(_tapered_link(10.5, 7.1, 11.6, 1.4), s.move(s.cyl(7, 3), pin(46)))
    px, py, _ = pin(45)
    # Square the yoke foot at the cover's top plane.
    sole = s.move(s.box((32, 40, 11)), (-32.5 * sin(pitch), -32.5 * cos(pitch), 0), (0, 0, -4))
    for side in (-1, 1):

        def shoulder_seat(piece, depth):
            return s.move(piece, (px, py, side * (24 - half - depth)))

        # Step the inboard face of the yoke around the seal, bearing and axle.
        sockets = [
            s.move(
                s.cyl(2.25, 1.6),
                (
                    px + x * cos(pitch) + z * sin(pitch),
                    py - x * sin(pitch) + z * cos(pitch),
                    side * (24 - half - 4.45),
                ),
            )
            for x, z in _circle(radius * 0.79, 8)
        ]
        yoke = s.cut(
            _tapered_link(13, 12.5, 17, 9),
            s.move(s.cyl(8.4, 11), (px, py, 0)),
            sole,
            shoulder_seat(s.cyl(radius * SEAL_SCALE, 1.9), 0.7),
            shoulder_seat(s.cyl(radius * 0.98, 2.65), 2.75),
            shoulder_seat(s.cyl(radius * 0.416, 2.2), 4.2),
            shoulder_seat(s.cyl(radius * 0.36, 2.8), 6.5),
            *sockets,
        )

        foot_center = (0, side * 27, 29.5)
        mounted_foot = s.cut(
            foot,
            s.move(cover, (0, -side * 27, -2.1)),
            s.move(yoke, (-1, -side * 3, 15.5), (90, -94, 0)),
            s.move(face, (-1, side * 2.2, 16.5), (90, -94, 0)),
            *(s.move(s.cyl(2.25, 1.6), (x, y - side * 27, -0.4)) for x, y in cover_fasteners),
        )
        s.add(group, "Yoke seat", "carbon", mounted_foot, foot_center, explode=(0, side * 4, 12))
        s.add(
            group,
            "Curved shoulder yoke",
            "silver",
            yoke,
            (-1, side * 24, 45),
            (90, -94, 0),
            (0, side * 14, 16),
        )
        s.add(group, "Yoke inset", "slate", face, (-1, side * 29.2, 46), (90, -94, 0), (0, side * 20, 18))


def _joint(s, group, point, radius, width, spread, screws, sockets):
    half = width / 2
    fasteners = _circle(radius * 0.79, sockets)
    bearing = s.cyl(radius * 0.98, 2.65, bore=radius * 0.58)
    drive_face = s.cyl(radius * 0.59, 2.1)
    hub = s.cyl(radius * 0.416, 2.2)
    axle = s.frustum(radius * 0.36, radius * 0.30, 2.8)
    fastener_seat = s.cyl(2.25, 1.6)

    # Each layer terminates at the neighboring face or has a shallow seat.
    seal = s.cut(s.cyl(radius * SEAL_SCALE, 1.9), s.move(s.cyl(radius * 0.98, 2.65), (0, 0, 2.05)))
    bearing = s.cut(
        bearing,
        s.move(drive_face, (0, 0, -0.25)),
        *(s.move(fastener_seat, (x, z, 1.7)) for x, z in fasteners),
    )
    sunk_face = s.cut(drive_face, s.move(hub, (0, 0, 1.7)))
    sunk_hub = s.cut(hub, s.move(axle, (0, 0, 2.3)))
    sunk_axle = s.cut(axle, s.move(fastener_seat, (0, 0, 1.7)))
    s.add(group, "Drive shell", "blue", s.cyl(radius, width - 0.5), point, (90, 0, 0), spread)
    for side in (-1, 1):
        rotation = (-side * 90, 0, 0)

        def layer(name, material, piece, depth, offset):
            s.add(
                group,
                name,
                material,
                piece,
                _shift(point, (0, side * depth, 0)),
                rotation,
                _shift(spread, (0, side * offset, 0)),
            )

        layer("Housing separation seal", "ink", seal, half + 0.7, 7)
        layer("Machined bearing surround", "silver", bearing, half + 2.75, 14)
        layer("Recessed drive face", "carbon", sunk_face, half + 2.5, 10)
        layer("Drive hub", "slate", sunk_hub, half + 4.2, 21)
        layer("Axle face", "silver", sunk_axle, half + 6.5, 26)
        layer("Axle cap screw", "slate", screws, half + 8.2, 33)
        for x, z in fasteners:
            s.add(
                group,
                "Bearing socket screw",
                "slate",
                screws,
                _shift(point, (x, side * (half + 4.45), z)),
                rotation,
                _shift(spread, (x * 0.13, side * 23, z * 0.13)),
            )


def _arm_point(origin, pitch, local):
    x, y, z = local
    return _shift(origin, (x * cos(pitch) - y * sin(pitch), -z, x * sin(pitch) + y * cos(pitch)))


def _arm(s, group, start, end, radii, width, spread, screws, joints, *, fork):
    dx, dz = end[0] - start[0], end[2] - start[2]
    length = hypot(dx, dz)
    pitch = atan2(dz, dx)
    origin = tuple((a + b) / 2 for a, b in zip(start, end))
    rotation = (90, -degrees(pitch), 0)
    root, tip = radii
    panel_half = width / 2

    def joint_seats():
        for end_sign, (radius, depth) in zip((-1, 1), joints):
            x = end_sign * length / 2
            yield s.move(s.cyl(radius, depth), (x, 0, 0))
            for side in (-1, 1):
                yield s.move(s.cyl(radius * SEAL_SCALE, 1.9), (x, 0, side * (depth / 2 + 0.7)))

    # Keep each trim ring continuous between the enlarged joint seats.
    outer_root, outer_tip = root * 0.78, tip * 0.74
    inner_root, inner_tip = root * 0.61, tip * 0.56
    x0 = -length / 2 + joints[0][0] * SEAL_SCALE + outer_root + 0.3
    x1 = length / 2 - joints[1][0] * SEAL_SCALE - outer_tip - 0.3
    panel_x = (x0 + x1) / 2
    panel_half_length = (x1 - x0) / 2
    shallow = _tapered_link(panel_half_length, inner_root, inner_tip, 5.4)
    rail_seat = _tapered_link(panel_half_length, outer_root, outer_tip, 0.4)
    pockets = [
        s.move(profile, (panel_x, 0, sign * depth))
        for sign in (-1, 1)
        for profile, depth in ((shallow, panel_half - 0.75), (rail_seat, panel_half))
    ]
    # The elbow uses two boom cheeks around the forearm's central tongue.
    # The 30 mm radius encloses both castings' shared section in this pose.
    elbow_x = length / 2 if fork else -length / 2
    half_tongue = 5.5
    if fork:
        elbow_seats = (s.move(s.cyl(30, 2 * (half_tongue + 0.05)), (elbow_x, 0, 0)),)
    else:
        seat_height = panel_half - half_tongue + 1
        elbow_seats = tuple(
            s.move(s.cyl(30, seat_height), (elbow_x, 0, side * (half_tongue + seat_height / 2)))
            for side in (-1, 1)
        )
    body = s.cut(_tapered_link(length * 0.33, root, tip, width), *pockets, *joint_seats(), *elbow_seats)
    s.add(group, "Pocketed cobalt casting", "blue", body, origin, rotation, spread)

    inset = _tapered_link(panel_half_length, root * 0.57, tip * 0.52, 0.85)
    rib = s.box((panel_half_length * 1.6, 2.6, 1.8), 0.65)
    root_y, tip_y = root * 0.57, tip * 0.53
    root_x = x0 - sqrt(((outer_root + inner_root) / 2) ** 2 - root_y**2)
    tip_x = x1 + sqrt(((outer_tip + inner_tip) / 2) ** 2 - tip_y**2)
    fasteners = ((root_x, root_y), (root_x, -root_y), (tip_x, tip_y), (tip_x, -tip_y))
    rail = s.cut(
        _tapered_link(panel_half_length, outer_root, outer_tip, 2.5),
        _tapered_link(panel_half_length, inner_root, inner_tip, 4),
        *(s.move(s.cyl(2.25, 1.6), (x - panel_x, y, 1.65)) for x, y in fasteners),
    )
    for sign in (-1, 1):

        def panel(name, material, shape, local, distance):
            s.add(
                group,
                name,
                material,
                shape,
                _arm_point(origin, pitch, local),
                rotation,
                _shift(spread, (0, -sign * distance, 0)),
            )

        oriented_rail = rail if sign > 0 else s.move(rail, rot=(180, 0, 0))
        panel("Milled perimeter rail", "silver", oriented_rail, (panel_x, 0, sign * (panel_half + 1.05)), 14)
        panel("Recess floor", "ink", inset, (panel_x, 0, sign * (panel_half - 2.96)), 9)
        panel("Stiffening strip", "slate", rib, (panel_x, 0, sign * (panel_half - 1.62)), 12)
        screw = screws if sign > 0 else s.move(screws, rot=(180, 0, 0))
        for x, y in fasteners:
            panel("Rail socket screw", "ink", screw, (x, y, sign * (panel_half + 2.7)), 20)
    return s.move(body, origin, rotation)


def _service_loop(s, points, group, spread, casting):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipe
    from OCP.Geom import Geom_BezierCurve
    from OCP.TColgp import TColgp_Array1OfPnt
    from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt

    poles = TColgp_Array1OfPnt(1, 4)
    for index, point in enumerate(points, 1):
        poles.SetValue(index, gp_Pnt(*point))
    start = gp_Pnt(*points[0])
    direction = gp_Dir(*(b - a for a, b in zip(points[0], points[1])))
    curve = Geom_BezierCurve(poles)
    path = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(curve).Edge()).Wire()
    profile = BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(start, direction), 2.5)).Edge()
    face = BRepBuilderAPI_MakeFace(BRepBuilderAPI_MakeWire(profile).Wire()).Face()
    cable = BRepOffsetAPI_MakePipe(path, face).Shape()
    s.add(group, "Curved service cable", "rubber", cable, explode=spread)
    for point in (points[0], points[-1]):
        # Extend the mounting face inward and down onto the forearm casting.
        to_local = tuple(-value for value in point)
        blank = s.move(s.box((9, 8, 9.2), 1.8), (0, 0.5, -0.6))
        cradle = s.cut(blank, s.move(cable, to_local), s.move(casting, to_local))
        s.add(group, "Cable saddle", "carbon", cradle, point, explode=spread)


def _gripper(s, start, screws):
    group = "Parallel gripper"
    pitch = radians(-53)
    rotation = (90, -degrees(pitch), 0)
    spread = (69, 0, 28)

    def place(name, material, shape, local, offset=(0, 0, 0)):
        s.add(group, name, material, shape, _arm_point(start, pitch, local), rotation, _shift(spread, offset))

    def shaft(shape):
        return s.move(shape, rot=(0, 90, 0))

    radius, width = WRIST
    half = width / 2
    output_flange = s.cut(
        shaft(s.cyl(14, 5)),
        s.move(s.cyl(radius, width), (-16.6, 0, 0)),
        *(s.move(s.cyl(radius * SEAL_SCALE, 1.9), (-16.6, 0, side * (half + 0.7))) for side in (-1, 1)),
        *(s.move(s.cyl(radius * 0.98, 2.65), (-16.6, 0, side * (half + 2.75))) for side in (-1, 1)),
    )
    place("Wrist output flange", "silver", output_flange, (16.6, 0, 0))

    def seat(blank, center, *mates):
        # All gripper components share this frame. Make shallow pockets at the mating faces.
        return s.cut(blank, *(s.move(shape, tuple(b - a for a, b in zip(center, at))) for shape, at in mates))

    seal = shaft(s.cyl(12.5, 1.8)), (20, 0, 0)
    guide = s.box((7, 44, 28), 1.8), (52.2, 0, 0)
    insert = s.box((1.6, 31, 18), 0.6), (56.3, 0, 0)
    cover = s.box((17, 26, 2.8), 1.1), (33, 0, 15.8)
    key = s.box((7, 3.5, 1.5), 0.6), (36, 0, 17.7)
    studs = tuple((x, y, 17.7) for x in (28, 40) for y in (-10, 10))
    body_center = (34.8, 0, 0)

    place("Tool coupler seal", "ink", *seal, (5, 0, -1))
    body = seat(s.box((28, 43, 30), 3.4), body_center, seal, guide, cover)
    place("Gripper body", "blue", body, body_center, (13, 0, -4))
    place("Machined front guide", "silver", seat(*guide, insert), guide[1], (19, 0, -6))

    # Keep a 0.3 mm back wall under the two shallow slide ways.
    ways = tuple((s.box((1.6, 10.1, 22)), (56.6, side * 15, 0)) for side in (-1, 1))
    place("Guide face insert", "carbon", seat(*insert, *ways), insert[1], (21, 0, -7))
    seated_cover = seat(*cover, key, *((s.cyl(2.25, 1.6), at) for at in studs))
    place("Connection cover", "silver", seated_cover, cover[1], (13, -12, -4))
    place("Signal key", "orange", *key, (13, -14, -4))
    for at in studs:
        place("Gripper cover screw", "slate", screws, at, (13, -17, -3))

    # The slide wraps around the jaw root. Its rear web and two cheeks stay connected.
    jaw_outline = [(57.2, 11), (63, 11), (70, 10.1), (80, 10.1), (83, 12.7), (83, 16), (73, 21), (57.2, 20)]
    for side in (-1, 1):
        outline = jaw_outline if side > 0 else [(x, -y) for x, y in reversed(jaw_outline)]
        offset = (25 - side * 6, 0, -8 + side * 10)
        jaw = s.prism(outline, 13.5), (0, 0, 0)
        pad = s.box((9.3, 1.8, 12.9), 0.65), (74.9, side * 9.6, 0)
        bars = tuple((s.box((1, 0.8, 11.3), 0.3), (x, side * 8.59, 0)) for x in (72, 77))
        slide_center = (59.8, side * 15, 0)
        slide = seat(s.box((8, 10, 21), 1.3), slide_center, jaw)
        place("Jaw slide", "slate", slide, slide_center, offset)
        place("Tapered jaw", "silver", seat(*jaw, pad), jaw[1], offset)
        place("Contact pad", "rubber", seat(*pad, *bars), pad[1], offset)
        for bar in bars:
            place("Pad bar", "slate", *bar, offset)


def build(s):
    """Add the flange, three pitch joints, two links and tooling as separate bodies."""
    socket = s.prism(_circle(1.06, 6), 1.6)
    screws = s.cut(s.cyl(2.25, 1.6), s.move(socket, (0, 0, 1.12)))
    shoulder, elbow, wrist = (0, 0, 60), (-59, 0, 141), (49, 0, 158)
    _mounting(s, screws)
    _joint(s, "Shoulder", shoulder, *SHOULDER, (-1, 0, 20), screws, 8)
    _arm(
        s, "Upper boom", shoulder, elbow, (17.5, 13.4), 28, (-25, 0, 27), screws, (SHOULDER, ELBOW), fork=True
    )
    _joint(s, "Elbow", elbow, *ELBOW, (-26, 0, 46), screws, 7)
    forearm = _arm(
        s, "Forearm", elbow, wrist, (16.25, 11.5), 25, (14, 0, 47), screws, (ELBOW, WRIST), fork=False
    )
    _service_loop(
        s,
        ((-23, -15.75, 166), (-14, -25, 179.5), (26, -24, 179.5), (23, -15.75, 169)),
        "Forearm",
        (14, -11, 54),
        forearm,
    )
    _joint(s, "Wrist", wrist, *WRIST, (46, 0, 42), screws, 5)
    _gripper(s, wrist, screws)
