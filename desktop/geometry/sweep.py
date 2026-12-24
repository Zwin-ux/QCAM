"""Fixed-axis cylindrical assembly sweeps. Geometry only, no controller output."""
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import zipfile

from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace,
                                BRepBuilderAPI_MakeWire)
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.GC import GC_MakeArcOfCircle
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopTools import TopTools_ListOfShape

if __package__:
    from . import step_engine as cad
    from . import proposal, slot_plan
else:  # desktop worker runs as a self-contained Python zip application
    import step_engine as cad
    import proposal
    import slot_plan

Rejected = cad.Rejected
CONTACT = 1e-5  # mm, protected part and fixtures
BRACKET = 0.005  # mm along the tip path
MAX_JOB = 65536


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Rejected("Duplicate field in motion file.")
    return result


def fields(record, keys):
    if not isinstance(record, dict) or set(record) != set(keys.split()):
        raise Rejected("Expected exactly these motion fields • " + keys)


def number(n):
    return type(n) in (float, int) and -100000 <= n <= 100000


def vector(v, length=3):
    if not isinstance(v, list) or len(v) != length or not all(map(number, v)):
        raise Rejected("Use finite coordinates within ±100,000 mm.")
    if length == 6 and min(cad.spans(v)) < 0.01:
        raise Rejected("Boxes need ordered minimum and maximum corners at least 0.01 mm apart.")


def read_job(path):
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_JOB + 1)
        if len(data) > MAX_JOB:
            raise Rejected("Motion files must be at most 64 KiB.")
        job = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise Rejected("Invalid motion JSON.")
    validate_job(job, path.parent)
    return job


def validate_job(job, parent=None):
    alternate = isinstance(job, dict) and "compare_projection" in job
    fields(job, "schema units part stock fixtures tool start moves" + (" compare_projection" if alternate else ""))
    if job["schema"] != "qcam.sweep/1" or job["units"] != "mm":
        raise Rejected("Expected qcam.sweep/1 in mm.")
    name = job["part"]
    if (not isinstance(name, str) or not re.fullmatch(r"[\w -][\w .-]{0,180}\.st(?:e)?p", name, re.I)
            or (parent is not None and ((parent / name).is_symlink() or (parent / name).is_reserved()))):
        raise Rejected("Use a local STEP filename beside the motion file.")
    vector(job["stock"], 6)
    fixtures = job["fixtures"]
    if not isinstance(fixtures, list) or len(fixtures) > 12:
        raise Rejected("Supply a list of up to 12 fixture boxes.")
    names = {"part", "stock"}
    for fixture in fixtures:
        fields(fixture, "name bounds")
        label = fixture["name"]
        if (not isinstance(label, str) or not re.fullmatch(r"[\w .-]{1,32}", label)
                or label.strip() != label or not label or label.casefold() in names):
            raise Rejected("Use unique fixture names up to 32 characters. Part and Stock are reserved.")
        names.add(label.casefold())
        vector(fixture["bounds"], 6)
    tool = job["tool"]
    fields(tool, "diameter flute shank_diameter projection holder_diameter holder_length")
    if (not all(number(x) and 0.01 <= x <= 2000 for x in tool.values())
            or tool["projection"] - tool["flute"] < 0.01):
        raise Rejected("Tool sizes must be 0.01–2,000 mm with at least 0.01 mm of exposed shank.")
    if alternate:
        other = job["compare_projection"]
        if not number(other) or other > 2000 or other - tool["flute"] < 0.01 or other == tool["projection"]:
            raise Rejected("Use a different comparison projection with exposed shank, at most 2,000 mm.")
    moves = job["moves"]
    if not isinstance(moves, list) or not 1 <= len(moves) <= 32:
        raise Rejected("Supply 1–32 straight moves.")
    start = job["start"]
    vector(start)
    for move in moves:
        fields(move, "mode end")
        end = move["end"]
        vector(end)
        if move["mode"] not in ("travel", "cut"):
            raise Rejected("Move mode must be cut or travel.")
        if start[2] != end[2] and start[:2] != end[:2]:
            raise Rejected("Ramps are unsupported. Each move must be in XY or along Z.")
        if math.dist(start, end) < 0.01:
            raise Rejected("Moves must be at least 0.01 mm long.")
        start = end


def assembly(t):
    return {"Flutes": (0, t["diameter"]/2, t["flute"]),
            "Shank": (t["flute"], t["shank_diameter"]/2, t["projection"] - t["flute"]),
            "Holder": (t["projection"], t["holder_diameter"]/2, t["holder_length"])}


def swept(start, end, section):
    """Union of every pose of a Z cylinder along one validated translation."""
    offset, radius, height = section
    x, y, z = start
    dx, dy = end[0] - x, end[1] - y
    length = math.hypot(dx, dy)
    if not length:
        bottom = gp_Pnt(x, y, min(z, end[2]) + offset)
        axis = gp_Ax2(bottom, gp_Dir(0, 0, 1))
        return BRepPrimAPI_MakeCylinder(axis, radius, height + abs(end[2] - z)).Shape()
    u, v = dx * radius / length, dy * radius / length

    def point(p, a, b):
        return gp_Pnt(p[0] + a, p[1] + b, z + offset)

    a, b = point(start, v, -u), point(end, v, -u)
    c, d = point(end, -v, u), point(start, -v, u)
    wire = BRepBuilderAPI_MakeWire()
    wire.Add(BRepBuilderAPI_MakeEdge(a, b).Edge())
    wire.Add(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(b, point(end, u, v), c).Value()).Edge())
    wire.Add(BRepBuilderAPI_MakeEdge(c, d).Edge())
    wire.Add(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(d, point(start, -u, -v), a).Value()).Edge())
    face = BRepBuilderAPI_MakeFace(wire.Wire()).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, height)).Shape()


def block(bounds):
    return BRepPrimAPI_MakeBox(gp_Pnt(*bounds[:3]), gp_Pnt(*bounds[3:])).Shape()


def volume(shape):
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    n = props.Mass()
    if not math.isfinite(n) or n < 0:
        raise Rejected("Inconsistent solid volume. Motion check incomplete.")
    return n


def boolean(operation, shape, tool):
    op = operation()
    op.SetNonDestructive(True)
    op.SetArguments(shape_list(shape))
    op.SetTools(shape_list(tool))
    op.Build()
    if not op.IsDone() or op.Shape().IsNull() or not BRepCheck_Analyzer(op.Shape()).IsValid():
        raise Rejected("Stock intersection failed. Motion check incomplete.")
    return op.Shape()


def shape_list(shape):
    items = TopTools_ListOfShape()
    items.Append(shape)
    return items


def separate(a, b):
    return any(a[i] > b[i+3]+CONTACT or b[i] > a[i+3]+CONTACT for i in range(3))


def intersects(body, obstacle, stock):
    if stock:
        # A coincident wall in a previously cut channel has no solid overlap.
        return cad.objects(boolean(BRepAlgoAPI_Common, obstacle, body), TopAbs_SOLID).Extent() > 0
    distance = BRepExtrema_DistShapeShape(body, obstacle, 1e-7)
    if not distance.IsDone() or not math.isfinite(distance.Value()):
        raise Rejected("Distance calculation failed. Motion check incomplete.")
    return distance.InnerSolution() or distance.Value() <= CONTACT


def first_contact(start, end, sections, pairs):
    """Prefix sweeps are nested, even when the two endpoint poses miss."""
    def contacts(a, b, candidates):
        hits = []
        cache = {}
        for component, name, obstacle, bounds in candidates:
            if component not in cache:
                body = swept(a, b, sections[component])
                cache[component] = body, cad.box(body)
            body, extent = cache[component]
            if not separate(bounds, extent) and intersects(body, obstacle, name == "Stock"):
                hits.append((component, name, obstacle, bounds))
        return hits

    hits = contacts(start, end, pairs)
    if not hits:
        return None
    initial = contacts(start, start, hits)
    lo, hi = 0.0, 1.0
    length = math.dist(start, end)

    def at(fraction):
        return [a + fraction*(b-a) for a, b in zip(start, end)]

    if initial:
        hits, hi = initial, 0.0
    while (hi - lo)*length > BRACKET:
        mid = (lo + hi)/2
        earlier = contacts(start, at(mid), hits)
        if earlier:
            hits, hi = earlier, mid
        else:
            lo = mid
    component, name, obstacle, _ = hits[0]
    # Locate the nearest surface on the obstacle just before contact. A
    # starting penetration or coincident channel wall has no unique witness.
    witness = None
    if hi and name != "Stock":
        pose = swept(at(lo), at(lo), sections[component])
        distance = BRepExtrema_DistShapeShape(pose, obstacle, 1e-7)
        if distance.IsDone() and distance.NbSolution() and distance.Value() <= BRACKET + CONTACT:
            witness = distance.PointOnShape2(1).Coord()
    return dict(component=component, obstacle=name, tip=at(hi), fraction=hi,
                witness=witness, bracket_mm=(hi-lo)*length, pair_at_end=bool(contacts(end, end, hits[:1])))


def snapshot(stock):
    solids = cad.objects(stock, TopAbs_SOLID)
    result = []
    for i in range(solids.Extent()):
        solid = solids.FindKey(i+1)
        mesh = cad.Topology(solid).mesh(solid, max(cad.spans(cad.box(solid))))
        result.append(dict(vertices=mesh["vertices"], triangles=mesh["triangles"]))
    return result


def remove_stock(stock, flutes):
    if separate(cad.box(flutes), cad.box(stock)):
        return stock
    common = boolean(BRepAlgoAPI_Common, stock, flutes)
    if not cad.objects(common, TopAbs_SOLID).Extent():
        return stock
    after = boolean(BRepAlgoAPI_Cut, stock, flutes)
    before, remaining, removed = volume(stock), volume(after), volume(common)
    if (not cad.objects(after, TopAbs_SOLID).Extent() or remaining >= before or removed <= 0
            or not math.isclose(before, remaining+removed, rel_tol=1e-9, abs_tol=1e-6)):
        raise Rejected("Stock removal was inconsistent. Motion check incomplete.")
    return after


def simulate(job, part):
    sections = assembly(job["tool"])
    bounds = job["stock"]
    target = cad.box(part)
    if any(target[i] < bounds[i]-CONTACT or target[i+3] > bounds[i+3]+CONTACT for i in range(3)):
        raise Rejected("The stock box must contain the entire STEP part.")
    stock = block(bounds)
    obstacles = [("Part", part, target)]
    for fixture in job["fixtures"]:
        b = fixture["bounds"]
        if all(min(b[i+3], bounds[i+3]) > max(b[i], bounds[i]) for i in range(3)):
            raise Rejected("A fixture overlaps the initial stock. Check the setup coordinates.")
        obstacles.append((fixture["name"], block(b), b))
    fixed = [(component, *obstacle) for component in sections for obstacle in obstacles]
    start = job["start"]
    records, states = [], [snapshot(stock)]
    initial = volume(stock)
    for move in job["moves"]:
        end, cutting = move["end"], move["mode"] == "cut"
        current = volume(stock)
        after = stock
        # The first pose must already fit. Subsequent starts were covered
        # by the preceding sweep, including the stock left by its flutes.
        hit = None
        if not records:
            initial_pairs = fixed + [(c, "Stock", stock, bounds) for c in sections]
            hit = first_contact(start, start, sections, initial_pairs)
        downward = cutting and end[2] < start[2]
        if not hit:
            # Only on a plunge can the shank enter a channel created by
            # this same move. At each Z the flutes pass first.
            if downward:
                after = remove_stock(stock, swept(start, end, sections["Flutes"]))
            pairs = [(c, "Stock", after, cad.box(after)) for c in sections if not cutting or c != "Flutes"]
            hit = first_contact(start, end, sections, fixed + pairs)
        if not hit and cutting and not downward:
            after = remove_stock(stock, swept(start, end, sections["Flutes"]))
        if not hit and after is not stock:
            stock = after
            states.append(snapshot(stock))
            if sum(len(m["triangles"]) for state in states for m in state) > 540000:
                raise Rejected("Stock history is too large. Use fewer moves.")
        records.append(dict(mode=move["mode"], start=start, end=end, hit=hit, state=len(states)-1,
                            removed=current-volume(stock), total_removed=initial-volume(stock)))
        if hit:
            break
        start = end
    return dict(part=job["part"], tool=job["tool"], sections=sections, fixtures=job["fixtures"],
                stock=bounds, states=states, moves=records, count=len(job["moves"]))


def fingerprint(job, blob):
    return hashlib.sha256(json.dumps(job, sort_keys=True).encode() + blob).hexdigest()


def analyze_job(source):
    path = Path(source)
    job = read_job(path)
    blob = cad.step_bytes(path.parent / job["part"])
    shape, units = cad.read_solid(blob)
    data = cad.describe(shape, units)
    data["step_id"] = hashlib.sha256(blob).hexdigest()
    data["motion_id"] = fingerprint(job, blob)
    data["motion"] = simulate(job, shape)
    if "compare_projection" in job:
        other = dict(job["tool"], projection=job["compare_projection"])
        data["comparison"] = simulate(dict(job, tool=other), shape)
    return data


def compare(job, blob, request):
    """All dimensions in mm. The current path and holder are immutable."""
    if fingerprint(job, blob) != request["motion_id"]:
        raise Rejected("The STEP or motion file changed. Reopen the motion file before comparing.")
    tools = request["tools"]
    if not isinstance(tools, list) or not 1 <= len(tools) <= 12:
        raise Rejected("Compare 1–12 matching tools at a time.")
    original = job["tool"]
    numbers = set()
    ranked = []
    for i, row in enumerate(tools):
        fields(row, "number diameter flute projection overall")
        n = row["number"]
        if not number(n) or not 0 < n < 100000 or int(n) != n or n in numbers:
            raise Rejected("Each candidate must have a unique tool number.")
        numbers.add(n)
        if (not all(number(x) and 0.01 <= x <= 2000 for x in
                    (row["diameter"], row["flute"], row["projection"]))
                or not number(row["overall"]) or not row["projection"] < row["overall"] <= 5000
                or row["projection"]-row["flute"] < 0.01
                or abs(row["diameter"]-original["diameter"]) > 1e-8
                or row["diameter"] >= original["holder_diameter"]):
            raise Rejected("Incompatible diameter, flute, projection or overall length.")
        tool = dict(original, diameter=row["diameter"], shank_diameter=row["diameter"],
                    flute=row["flute"], projection=row["projection"])
        ranked.append((proposal.score(job, tool, proposal.WEIGHTS), i, tool))
    # Never return partial rankings after a failed operation or timeout.
    shape, _ = cad.read_solid(blob)
    reports, order = [], []
    triangle_count = 0
    for _, i, tool in sorted(ranked, key=lambda x: -x[0]):
        report = simulate(dict(job, tool=tool), shape)
        triangle_count += sum(len(m["triangles"])//3 for state in report["states"] for m in state)
        if triangle_count > 180000:
            raise Rejected("Combined stock history is too large. Compare fewer tools.")
        order.append(i)
        reports.append(report)
    return dict(schema="qcam.choices/1", order=order, reports=reports)


def plan(blob, filename, request):
    if hashlib.sha256(blob).hexdigest() != request["step_id"]:
        raise Rejected("The STEP file changed. Reopen it to plan this slot.")
    shape, units = cad.read_solid(blob)
    part = cad.describe(shape, units)
    job, plan = slot_plan.generate(part, filename, request)
    validate_job(job)
    report = simulate(job, shape)
    slot_plan.check_removal(report, plan)
    plan["job"] = json.dumps(job, allow_nan=False, indent=2)
    return dict(schema="qcam.plan/1", plan=plan, motion=report, motion_id=fingerprint(job, blob))


def create_plate(source, dimensions):
    """Make a new part, verify its STEP representation, then publish exclusively."""
    import io
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    path = Path(source)
    if not path.is_absolute() or path.suffix.lower() not in (".step", ".stp"):
        raise Rejected("Choose a new .step or .stp file.")
    if (not isinstance(dimensions, list) or len(dimensions) not in (3, 6)
            or not all(number(n) and 0.1 <= n <= 2000 for n in dimensions)):
        raise Rejected("Use dimensions between 0.1 and 2,000 mm.")
    x, y, z = dimensions[:3]
    shape = block([-x/2, -y/2, 0, x/2, y/2, z])
    expected = x*y*z
    if len(dimensions) == 6:
        length, width, depth = dimensions[3:]
        if length < width+0.1 or length > x-0.2 or width > y-0.2 or depth > z-0.1:
            raise Rejected("Check the slot length, side walls and floor thickness.")
        half = (length-width)/2
        tool = swept([-half, 0, z-depth], [half, 0, z-depth], (0, width/2, depth+1))
        shape = boolean(BRepAlgoAPI_Cut, shape, tool)
        expected -= depth*((length-width)*width+math.pi*(width/2)**2)
    stream = io.BytesIO()
    writer = STEPControl_Writer()
    if (writer.Transfer(shape, STEPControl_AsIs) != IFSelect_RetDone
            or writer.WriteStream(stream) != IFSelect_RetDone):
        raise Rejected("Could not encode the new STEP solid.")
    blob = stream.getvalue()
    result = cad.describe(*cad.read_solid(blob))
    if not math.isclose(result["volume"], expected, rel_tol=1e-7):
        raise Rejected("The exported volume did not match the plate. No file created.")
    if len(dimensions) == 6 and not any(f["kind"] == "Slot" for f in result["features"]):
        raise Rejected("Could not verify the exported slot. Try different dimensions.")
    try:
        with path.open("xb") as dest:
            dest.write(blob)
    except FileExistsError:
        raise Rejected("This file already exists. Choose a new name.")
    except OSError:
        raise Rejected("Could not save the plate. Check the destination and available space.")
    return dict(result, step_id=hashlib.sha256(blob).hexdigest())


def worker_request():
    with zipfile.ZipFile(sys.argv[0]) as archive:
        return json.loads(archive.read("request.json"), object_pairs_hook=unique)


def plan_source(source):
    request = worker_request()
    if source == ":sample:":
        return plan(request["step"].encode("ascii"), "sensor-plate.step", request)
    path = Path(source)
    return plan(cad.step_bytes(path), path.name, request)


def compare_source(source):
    # Only QCAM's zip worker supplies a request. User library text stays in
    # the desktop parser. The worker receives normalized numeric rows.
    request = worker_request()
    if "job" in request:
        job = json.loads(request["job"], object_pairs_hook=unique)
        validate_job(job)
        blob = request["step"].encode("ascii") if source == ":sample:" else cad.step_bytes(Path(source))
    else:
        path = Path(source)
        job = read_job(path)
        blob = cad.step_bytes(path.parent / job["part"])
    return compare(job, blob, request)


if __name__ == "__main__":
    reader = analyze_job if Path(sys.argv[1]).suffix.lower() == ".qsweep" else cad.analyze
    if sys.argv[3:] == ["--tools"]:
        reader = compare_source
    elif sys.argv[3:] == ["--plan"]:
        reader = plan_source
    elif sys.argv[3:] == ["--new-plate"]:
        reader = lambda path: create_plate(path, worker_request()["plate"])
    cad.main(*sys.argv[1:3], reader=reader)
