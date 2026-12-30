"""Original aesthetic CAD assembly for a civilian aerial inspection concept."""

from dataclasses import replace
import math

from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.Geom import Geom_BezierCurve
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.gp import gp_Pnt, gp_Vec


TITLE = "Aerial Inspection Concept"
SUMMARY = "A swept civilian survey concept with a pearl shell, paired landing runners and an articulated optical pod."
VIEW = (-57, 29)
EDITABLE = {
    "group": "Survey camera",
    "name": "Underbody mounting plate",
    "spec": {
        "kind": "plate",
        "units": "mm",
        "length": 38.0,
        "width": 28.0,
        "thickness": 4.0,
        "corner_radius": 4.0,
        "hole_diameter": 3.2,
        "inset_x": 8.0,
        "inset_y": 8.0,
        "slot_length": 0.0,
        "slot_width": 0.0,
    },
}

_HULL = (
    (-0.54, -1.0),
    (0.54, -1.0),
    (0.87, -0.69),
    (1.0, -0.17),
    (0.90, 0.62),
    (0.56, 1.0),
    (-0.56, 1.0),
    (-0.90, 0.62),
    (-1.0, -0.17),
    (-0.87, -0.69),
)
_ARM = (
    (-0.93, -0.48),
    (-0.67, -1.0),
    (0.67, -1.0),
    (0.93, -0.48),
    (1.0, 0.55),
    (0.68, 1.0),
    (-0.68, 1.0),
    (-1.0, 0.55),
)


def _mix(a, b, weight):
    return tuple(u + (v - u) * weight for u, v in zip(a, b))


def _curve_wire(points, trim):
    """Use tangent quadratic corners with a straight run between them."""
    incoming = [_mix(p, points[i - 1], trim) for i, p in enumerate(points)]
    outgoing = [_mix(p, points[(i + 1) % len(points)], trim) for i, p in enumerate(points)]
    wire = BRepBuilderAPI_MakeWire()
    for index, center in enumerate(points):
        poles = TColgp_Array1OfPnt(1, 3)
        for k, point in enumerate((incoming[index], center, outgoing[index]), 1):
            poles.SetValue(k, gp_Pnt(*point))
        curve = Geom_BezierCurve(poles)
        wire.Add(BRepBuilderAPI_MakeEdge(curve).Edge())
        after = incoming[(index + 1) % len(points)]
        wire.Add(BRepBuilderAPI_MakeEdge(gp_Pnt(*outgoing[index]), gp_Pnt(*after)).Edge())
    return wire.Wire()


def _loft(sections, trim=0.22):
    loft = BRepOffsetAPI_ThruSections(True, False, 1e-7)
    loft.CheckCompatibility(False)
    for points in sections:
        loft.AddWire(_curve_wire(points, trim))
    loft.Build()
    if not loft.IsDone():
        raise ValueError("Could not form an inspection concept shell.")
    return loft.Shape()


def _hull(stations):
    return _loft([[(x * w, y * length + shift, z) for x, y in _HULL] for w, length, z, shift in stations])


def _profile(points, thickness):
    wire = _curve_wire([(x, y, -thickness / 2) for x, y in points], 0.20)
    face = BRepBuilderAPI_MakeFace(wire).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, thickness)).Shape()


def _radial(x, y, step, degrees):
    angle = math.radians(degrees)
    return x + step * math.cos(angle), y + step * math.sin(angle)


def _shell(s):
    group = "Body shell"
    lower = _hull(((29, 42, 30, 4), (34, 49, 34, 3), (40, 54, 42.5, 0)))
    belt = _hull(((40, 54, 42.5, 0), (42, 56, 45.5, 0), (42, 56, 47.2, 0)))
    upper = _hull(((42, 56, 47.2, 0), (41.5, 56, 52.5, 0.6), (36, 53, 62.2, 2), (25, 40, 69, 5)))
    s.add(group, "Lower graphite pan", "carbon", lower, explode=(0, 0, -16))
    s.add(group, "Cobalt perimeter seam", "blue", belt, explode=(0, 0, 3))
    s.add(group, "Sculpted pearl cover", "pearl", upper, explode=(0, 0, 29))
    tail = s.box((18, 12, 3), r=1.2)
    s.add(group, "Tail cap", "slate", tail, (0, 54, 53), rot=(30, 0, 0), explode=(0, 13, 13))

    detail = "Body trim"
    lid = _profile(
        ((-10, -26), (10, -26), (14, -17), (12, 17), (7, 25), (-7, 25), (-12, 17), (-14, -17)), 1.8
    )
    s.add(detail, "Top contour inlay", "ink", lid, (0, 5, 69.8), explode=(0, 0, 37))
    flash = s.slab((12, 2.8, 0.75), r=1.25)
    s.add(detail, "Orange crown marker", "orange", flash, (0, -15, 71.0), explode=(0, 0, 41))
    s.add(detail, "Sky crown marker", "sky", flash, (0, 23, 71.0), explode=(0, 0, 41))
    bolthead = s.cyl(1.65, 0.58)
    bolt_recess = s.slab((1.5, 0.32, 0.14), r=0.12)
    for x in (-17.5, 17.5):
        for y in (-16, 24):
            s.add(detail, "Cover screw", "silver", bolthead, (x, y, 69.1), explode=(0, 0, 43))
            s.add(detail, "Cover screw slot", "ink", bolt_recess, (x, y, 69.42), explode=(0, 0, 43))

    pod = s.slab((13.5, 35.5, 3.8), r=3.2)
    notch = s.slab((8.8, 2.9, 2.25), r=1.30)
    marks = (-12, -6, 0, 6, 12)
    vents = s.cut(pod, *(s.move(notch, (0, y, 1.55)) for y in marks))
    cavity = s.slab((8.0, 2.35, 0.28), r=1.03)
    lamp = s.slab((6.4, 2.35, 1.7), r=1.02)
    for sign in (-1, 1):
        pose = (0, sign * 56, 0)
        scatter = (sign * 19, 0, 21)
        s.add(detail, "Recessed side vents", "slate", vents, (sign * 39.7, 5, 54), pose, scatter)
        for y in marks:
            s.add(detail, "Vent shadow", "ink", cavity, (sign * 40.3, 5 + y, 54.4), pose, scatter)
        s.add(
            detail,
            "Nose marker housing",
            "carbon",
            s.box((10, 5, 4.5), r=1.3),
            (sign * 24, -51.7, 54.5),
            (15, 0, -sign * 18),
            (sign * 8, -16, 15),
        )
        s.add(
            detail,
            "Nose marker lens",
            "sky",
            lamp,
            (sign * 25, -54, 54.4),
            (90, 0, -sign * 18),
            (sign * 8, -16, 15),
        )
    return lower


def _arm(length):
    x = length / 2
    stations = (
        (-x - 3, 12.0, 5.6, 42.8),
        (-x + 13, 12.0, 5.4, 43.6),
        (0, 7.6, 4.45, 46),
        (x - 24, 7.8, 4.4, 48.7),
        (x - 10, 11.2, 4.25, 50.2),
        (x - 3, 10.9, 3.75, 50.8),
    )
    return _loft(
        [[(along, u * width, z + v * height) for u, v in _ARM] for along, width, height, z in stations],
        trim=0.16,
    )


def _rotors(s):
    blade = _profile(
        (
            (3.5, -4.4),
            (13, -7.2),
            (28, -9.4),
            (43, -7.4),
            (53, -3.1),
            (57, 0.2),
            (54, 4.3),
            (45, 7.3),
            (31, 7.6),
            (17, 5.2),
            (5, 3.4),
        ),
        2.25,
    )
    tip = _profile(((43, -5.7), (51, -2.9), (55.3, 0.4), (52.4, 3.6), (45, 6.2), (42, 5.9)), 0.6)
    blade_inlay = _profile(((16, -3.4), (31, -5.4), (40, -4.8), (36, -2.9), (25, -2.0), (16, -1.6)), 0.42)
    arm_panel = _profile(((-18, -3.4), (13, -2.9), (21, -1.7), (20, 1.8), (10, 3.3), (-18, 3.8)), 1.05)
    arm_screw = s.cyl(1.85, 0.88)
    rim_screw = s.cyl(1.20, 0.60)
    slot = s.slab((2.6, 1.4, 0.75), r=0.48)
    motor_foot = s.frustum(10.9, 13.7, 5.1)
    motor_base = s.frustum(13.7, 14.7, 3.0)
    foot_z, collar_z = 51.15, 55.2
    motor_mid = s.cyl(14.7, 8.5)
    motor_top = s.frustum(14.7, 12.5, 3.2)
    seam = s.cyl(14.9, 1.18, bore=14.7)
    bearing = s.frustum(9.4, 8.5, 2.7)
    boss = s.frustum(7.7, 5.4, 2.3)
    badge = s.cyl(1.9, 0.52)
    mid_z, crown_z, bearing_z = 60.95, 66.8, 69.7
    blade_z, cap_z, badge_z = 71.2, 72.65, 73.92
    tip_z, inlay_z = 72.53, 72.43
    cooling_z, screw_z = 59.8, 68.41
    cooling = [(index * 45 + 22.5, _radial(0, 0, 14.7, index * 45 + 22.5)) for index in range(8)]
    rim_screws = [_radial(0, 0, 10.25, angle + 18) for angle in (0, 120, 240)]
    # Conform the shallow graphic relief to the outside of the housing.
    slot = s.cut(slot, s.move(motor_mid, (cooling_z - mid_z, 0, -14.7), (0, -90, 0)))
    motor_top = s.cut(
        motor_top,
        s.move(bearing, (0, 0, bearing_z - crown_z)),
        *(s.move(rim_screw, (x, y, screw_z - crown_z)) for x, y in rim_screws),
    )
    blade_top = blade_z + 2.25 / 2
    lower_layer = s.box((130, 35, 2))
    tip = s.cut(tip, s.move(lower_layer, (0, 0, blade_top - tip_z - 1)))
    blade_inlay = s.cut(blade_inlay, s.move(lower_layer, (0, 0, blade_top - inlay_z - 1)))
    badge = s.cut(badge, s.move(lower_layer, (0, 0, cap_z + 2.3 / 2 - badge_z - 1)))
    arm_shells = {}

    for sign in (-1, 1):
        for rear in (False, True):
            place = "Left " if sign < 0 else "Right "
            place += "rear" if rear else "front"
            root_x, root_y = (sign * 35, 35) if rear else (sign * 35, -34)
            hub_x, hub_y = (sign * 102, 86) if rear else (sign * 94, -82)
            dx, dy = hub_x - root_x, hub_y - root_y
            length = math.hypot(dx, dy)
            theta = math.degrees(math.atan2(dy, dx))
            cx, cy = (root_x + hub_x) / 2, (root_y + hub_y) / 2
            u, v = dx / length, dy / length
            arm_out = (u * 18, v * 18, 2)
            motor_out = (u * 27, v * 27, 19)
            blade_out = (u * 27, v * 27, 40)
            marker = "sky" if rear else "orange"

            if length not in arm_shells:
                arm_shells[length] = _arm(length)
            arm = arm_shells[length]
            arm_rotation = (0, 0, theta)
            arm_x, arm_y = cx - hub_x, cy - hub_y
            foot = s.cut(motor_foot, s.move(arm, (arm_x, arm_y, -foot_z), arm_rotation))
            collar = s.cut(motor_base, s.move(arm, (arm_x, arm_y, -collar_z), arm_rotation))
            s.add(
                "Outriggers",
                place + " arm shell",
                "carbon",
                arm,
                (cx, cy, 0),
                arm_rotation,
                arm_out,
            )
            s.add(
                "Outriggers",
                "Inset arm trim",
                "slate",
                arm_panel,
                (cx - u * 3, cy - v * 3, 50.4),
                (0, -6, theta),
                arm_out,
            )
            for travel in (7, 16):
                px, py = _radial(root_x, root_y, travel, theta)
                bridge = s.slab((3.7, 11.5, 0.9), r=1.4)
                s.add(
                    "Outriggers",
                    "Shoulder band",
                    marker,
                    bridge,
                    (px, py, 49.0 + travel * 0.055),
                    (0, -6, theta),
                    arm_out,
                )
            for travel, z in ((1, 48.65), (length - 19, 53.95)):
                px, py = _radial(root_x, root_y, travel, theta)
                s.add("Outriggers", "Arm fastener", "silver", arm_screw, (px, py, z), (0, 0, theta), arm_out)

            # The two radial sockets follow the blade's opening angle.
            opening_angle = (22 if rear else 13) * sign + (45 if rear else 0)
            blade_angles = (opening_angle, opening_angle + 180)
            seated_bearing = s.cut(
                bearing,
                *(s.move(blade, (0, 0, blade_z - bearing_z), (0, 0, angle)) for angle in blade_angles),
                *(s.move(rim_screw, (x, y, screw_z - bearing_z)) for x, y in rim_screws),
            )
            seated_boss = s.cut(
                boss,
                *(s.move(blade, (0, 0, blade_z - cap_z), (0, 0, angle)) for angle in blade_angles),
            )
            for name, finish, shape, z in (
                ("Mount foot", "slate", foot, foot_z),
                ("Lower collar", "carbon", collar, collar_z),
                ("Fluted housing", "ink", motor_mid, mid_z),
                ("Housing trim seam", marker, seam, 64.48),
                ("Shouldered crown", "slate", motor_top, crown_z),
                ("Hub collar", "silver", seated_bearing, bearing_z),
            ):
                s.add("Rotor housings", name, finish, shape, (hub_x, hub_y, z), explode=motor_out)
            for angle, (x, y) in cooling:
                s.add(
                    "Rotor housings",
                    "Cooling relief",
                    "slate",
                    slot,
                    (hub_x + x, hub_y + y, cooling_z),
                    (0, 90, angle),
                    motor_out,
                )
            for x, y in rim_screws:
                s.add(
                    "Rotor housings",
                    "Crown screw",
                    "silver",
                    rim_screw,
                    (hub_x + x, hub_y + y, screw_z),
                    explode=motor_out,
                )

            for angle in blade_angles:
                s.add(
                    "Blade silhouettes",
                    "Swept visual blade",
                    "carbon",
                    blade,
                    (hub_x, hub_y, blade_z),
                    (0, 0, angle),
                    blade_out,
                )
                s.add(
                    "Blade silhouettes",
                    "Colored tip insert",
                    marker,
                    tip,
                    (hub_x, hub_y, tip_z),
                    (0, 0, angle),
                    blade_out,
                )
                s.add(
                    "Blade silhouettes",
                    "Blade surface inlay",
                    "slate",
                    blade_inlay,
                    (hub_x, hub_y, inlay_z),
                    (0, 0, angle),
                    blade_out,
                )
            s.add(
                "Blade silhouettes", "Hub cap", "ink", seated_boss, (hub_x, hub_y, cap_z), explode=blade_out
            )
            s.add("Blade silhouettes", "Hub dot", marker, badge, (hub_x, hub_y, badge_z), explode=blade_out)


def _camera(s, pan):
    group = EDITABLE["group"]
    yoke = (0, -27, -5)
    pod = (0, -45, -7)
    optic = (0, -68, -7)
    forward = (90, 0, 0)
    across = (0, 90, 0)

    def add_seated(name, material, blank, center, *seats, explode, tilt=(0, 0, 0)):
        # Take the mating cut in assembly space and keep the component's frame.
        fitted = s.cut(blank, *seats)
        local = s.move(fitted, tuple(-value for value in center))
        # Every tilt here is a rotation about a single axis.
        local = s.move(local, rot=tuple(-angle for angle in tilt))
        s.add(group, name, material, local, center, tilt, explode)

    shoulder_at = (0, -41, 33)
    collar_at = (0, -49, 28.6)
    bridge_at = (0, -54, 30)
    shoulder = s.move(s.box((33, 25, 8.5), r=3), shoulder_at)
    collar = s.move(s.frustum(12.5, 15.6, 4.2), collar_at)
    bridge = s.move(s.box((42, 14, 8), r=2.5), bridge_at)
    add_seated("Belly shoulder", "carbon", shoulder, shoulder_at, pan, collar, explode=yoke)
    spec = EDITABLE["spec"]
    outline = s.slab((spec["length"], spec["width"], spec["thickness"]), r=spec["corner_radius"])
    opening = s.cyl(spec["hole_diameter"] / 2, 2 * spec["thickness"])
    x = spec["length"] / 2 - spec["inset_x"]
    y = spec["width"] / 2 - spec["inset_y"]
    plate = s.cut(outline, *(s.move(opening, (u, v, 0)) for u in (-x, x) for v in (-y, y)))
    s.add(group, EDITABLE["name"], "silver", plate, (0, 7.5, 28.0), explode=(0, 0, -25))
    add_seated("Yaw collar", "silver", collar, collar_at, pan, explode=yoke)
    add_seated("Yoke bridge", "blue", bridge, bridge_at, shoulder, collar, explode=yoke)
    cheek_tilt = (22, 0, 0)
    for sign in (-1, 1):
        cheek_at = (sign * 18.7, -61, 23.7)
        pivot_at = (sign * 21.4, -64, 23.7)
        pin_at = (sign * 23.3, -64, 23.7)
        cheek = s.move(s.box((5.1, 23, 15), r=2.2), cheek_at, cheek_tilt)
        pivot = s.move(s.cyl(6.1, 3), pivot_at, across)
        pin = s.cyl(2.8, 1.55)
        add_seated("Curved yoke cheek", "blue", cheek, cheek_at, bridge, pivot, explode=yoke, tilt=cheek_tilt)
        add_seated(
            "Tilt pivot plate",
            "slate",
            pivot,
            pivot_at,
            s.move(pin, pin_at, across),
            explode=yoke,
            tilt=across,
        )
        s.add(group, "Tilt pivot pin", "silver", pin, pin_at, across, yoke)
    shell_at = (0, -65.9, 23.65)
    faceplate_at = (0, -77.4, 23.65)
    lens_at = (0, -79.9, 23.65)
    glass_at = (0, -76.2, 23.65)
    shell = s.move(s.box((32, 24.5, 23.2), r=4.7), shell_at)
    faceplate = s.move(s.slab((28, 21, 2.9), r=5), faceplate_at, forward)
    lens_shoulder = s.cyl(10.9, 4.0, bore=8.3)
    glass_shape = s.sphere(7.75)
    lens = s.move(lens_shoulder, lens_at, forward)
    glass = s.move(glass_shape, glass_at)
    # Relieve the shell around the yoke and put the optical seats in the housing.
    add_seated("Camera shell", "carbon", shell, shell_at, bridge, collar, faceplate, lens, glass, explode=pod)
    # A straight optical aperture clears the spherical glass through the whole plate.
    aperture = s.move(s.cyl(7.75, 4), faceplate_at, forward)
    add_seated(
        "Forward optic plate", "slate", faceplate, faceplate_at, lens, aperture, explode=pod, tilt=forward
    )
    s.add(group, "Outer lens shoulder", "ink", lens_shoulder, lens_at, forward, optic)
    s.add(group, "Pale lens bevel", "silver", s.cyl(9.75, 0.92, bore=8.2), (0, -82.15, 23.65), forward, optic)
    s.add(
        group,
        "Coated optic surround",
        "blue",
        s.cyl(8.65, 1.0, bore=7.55),
        (0, -82.88, 23.65),
        forward,
        optic,
    )
    s.add(group, "Curved optical glass", "glass", glass_shape, glass_at, explode=optic)
    s.add(group, "Optical witness dot", "sky", s.sphere(0.87), (2.7, -83.38, 25.6), explode=optic)
    s.add(group, "Optical witness glint", "cyan", s.sphere(0.41), (3.55, -82.9, 26.55), explode=optic)
    for x in (-10.75, 10.75):
        for dz in (-7.3, 7.3):
            s.add(
                group, "Optic plate screw", "silver", s.cyl(1.0, 0.65), (x, -78.72, 23.65 + dz), forward, pod
            )


def _feet(s):
    group = "Landing runners"
    rail = _profile(
        ((-4.9, -56), (4.9, -56), (6.3, -36), (6.3, 39), (4, 56), (-4, 56), (-6.3, 39), (-6.3, -36)), 5.2
    )
    shoe = s.slab((13.4, 22, 3.8), r=4.0)
    strut = s.box((9.5, 13.0, 35), r=2.3)
    upper = s.slab((20, 16, 5), r=4)
    knee = s.box((13, 15, 6), r=2.2)
    for sign in (-1, 1):
        scatter = (sign * 12, 0, -16)
        s.add(group, "Tapered landing runner", "carbon", rail, (sign * 47.7, 1.0, 5.6), explode=scatter)
        for y in (-34, 34):
            s.add(
                group,
                "Inclined open-frame strut",
                "slate",
                strut,
                (sign * 40.1, y, 20.3),
                (0, -sign * 29, 0),
                scatter,
            )
            s.add(group, "Upper strut cap", "carbon", upper, (sign * 33, y, 35.3), explode=scatter)
            s.add(group, "Runner knee", "ink", knee, (sign * 47.4, y, 8.3), (0, -sign * 5, 0), scatter)
            s.add(group, "Soft ground shoe", "rubber", shoe, (sign * 47.7, y, 2.0), explode=scatter)
            s.add(
                group, "Strut cap screw", "silver", s.cyl(1.45, 1.2), (sign * 35, y + 4, 38), explode=scatter
            )
        s.add(
            group,
            "Orange toe detail",
            "orange",
            s.slab((8.6, 15, 1.3), r=2.7),
            (sign * 47.7, -47, 8.65),
            (0, 0, 0),
            scatter,
        )
        s.add(
            group,
            "Rear heel detail",
            "slate",
            s.slab((8.6, 14.5, 1.2), r=2.7),
            (sign * 47.7, 49, 8.6),
            (0, 0, 0),
            scatter,
        )


def _receiving_seats(s, start):
    # Use the placed mating stock as the seat tool. Keep the local component
    # coordinates and the existing occurrence order for the exploded scene.
    bodies = s.bodies[start:]
    locations = [body.located() for body in bodies]
    boxes = []
    for shape in locations:
        box = Bnd_Box()
        BRepBndLib.Add_s(shape, box, False)
        boxes.append(box)

    def components(*names):
        return [i for i, body in enumerate(bodies) if body.name in names]

    def seat(hosts, mates):
        for index in hosts:
            tools = [locations[i] for i in mates if i != index and not boxes[index].IsOut(boxes[i])]
            if not tools:
                continue
            body = bodies[index]
            try:
                fitted = s.cut(locations[index], *tools)
            except ValueError as exc:
                raise ValueError(f"Invalid receiving seat in {body.name}.") from exc
            local = s.move(fitted, tuple(-value for value in body.pos))
            for axis in (2, 1, 0):
                if body.rot[axis]:
                    inverse = tuple(-angle if n == axis else 0 for n, angle in enumerate(body.rot))
                    local = s.move(local, rot=inverse)
            s.bodies[start + index] = replace(body, shape=local)

    arms = [i for i, body in enumerate(bodies) if body.name.endswith(" arm shell")]
    arm_details = components("Inset arm trim", "Shoulder band", "Arm fastener")
    cap_and_screw = components("Upper strut cap", "Strut cap screw")
    struts = components("Inclined open-frame strut")
    caps = components("Upper strut cap")
    rail = components("Tapered landing runner")
    knee = components("Runner knee")
    shoe = components("Soft ground shoe")
    rail_inserts = components("Orange toe detail", "Rear heel detail")

    seat(components("Lower graphite pan"), arms + cap_and_screw + struts)
    seat(components("Cobalt perimeter seam"), arms)
    cover_details = components(
        "Tail cap",
        "Top contour inlay",
        "Cover screw",
        "Nose marker housing",
        "Nose marker lens",
    )
    seat(components("Sculpted pearl cover"), arms + components("Arm fastener") + cover_details)
    seat(components("Recessed side vents", "Vent shadow"), components("Sculpted pearl cover"))
    seat(arm_details, arms)
    seat(arms, components("Strut cap screw"))
    seat(rail, knee + shoe + rail_inserts)
    seat(struts, caps + knee + rail + shoe + rail_inserts)
    seat(knee, rail_inserts)
    seat(caps, arms + components("Strut cap screw"))
    seat(components("Nose marker housing"), components("Nose marker lens"))
    seat(components("Top contour inlay"), components("Orange crown marker", "Sky crown marker"))
    seat(components("Cover screw"), components("Cover screw slot"))
    seat(components("Tilt pivot plate"), components("Yoke bridge"))
    seat(components("Outer lens shoulder"), components("Pale lens bevel"))
    seat(components("Pale lens bevel"), components("Coated optic surround"))
    seat(components("Forward optic plate"), components("Optic plate screw"))
    seat(components("Optical witness dot", "Optical witness glint"), components("Curved optical glass"))


def build(s):
    """Populate the trusted scene with exterior display parts."""
    start = len(s.bodies)
    pan = _shell(s)
    _rotors(s)
    _camera(s, pan)
    _feet(s)
    _receiving_seats(s, start)
