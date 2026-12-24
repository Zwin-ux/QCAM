"""Geometric roughing only. A single centre track with alternating depth passes."""
import math

if __package__:
    from .step_engine import EPS, Rejected
else:
    from step_engine import EPS, Rejected


def dimension(value):
    return type(value) in (int, float) and 0.01 <= value <= 2000


def generate(part, filename, request):
    index = request["slot"]
    if type(index) is not int or not 0 <= index < len(part["features"]):
        raise Rejected("Select a slot on this STEP revision.")
    feature = part["features"][index]
    if (feature["kind"] != "Slot" or feature.get("profile") != "obround"
            or "ends_xy" not in feature or feature.get("islands")
            or feature["axis"] != [0, 0, 1] or len(feature["access"]) != 1
            or feature["access"][0]["status"] != "at_bounds"
            or abs(feature["center"][2] - part["bounds"][5]) > EPS):
        raise Rejected("Choose a closed, unobstructed top slot with two semicircular ends.")
    ends = feature["ends_xy"]
    length = math.dist(*ends)
    if length < 0.01 or abs(length + feature["width"] - feature["length"]) > EPS:
        raise Rejected("The slot centreline needs review.")
    row, settings = request["tool"], request["settings"]
    number = row["number"]
    if type(number) is not int or not 1 <= number < 100000:
        raise Rejected("Use a uniquely numbered flat end mill.")
    if not all(dimension(row[key]) for key in ("diameter", "flute", "projection")):
        raise Rejected("Unsupported tool dimensions.")
    d, flute, projection = row["diameter"], row["flute"], row["projection"]
    if (type(row["overall"]) not in (int, float) or not projection < row["overall"] <= 5000
            or projection-flute < 0.01):
        raise Rejected("Verify flute, projection and overall length.")
    if not all(dimension(settings[key]) for key in ("floor", "stepdown", "lift", "holder_diameter", "holder_length")):
        raise Rejected("Use positive dimensions from 0.01 to 2,000 mm.")
    if settings["holder_diameter"] <= d:
        raise Rejected("Check the holder envelope against the cutter diameter.")
    wall = (feature["width"]-d)/2
    floor = settings["floor"]
    if wall < 0.05-EPS or floor < 0.05 or feature["depth"]-floor < 0.01:
        raise Rejected("Leave at least 0.05 mm on walls and floor, with positive cutting depth.")
    stock = request["stock"]
    if not isinstance(stock, list) or len(stock) != 6 or not all(
            type(x) in (int, float) and -100000 <= x <= 100000 for x in stock):
        raise Rejected("Invalid stock bounds.")
    top = stock[5]
    target = feature["center"][2]-feature["depth"]+floor
    depth = top-target
    if top < feature["center"][2]-EPS or depth <= 0:
        raise Rejected("Stock must enclose the slot.")
    if flute < depth-EPS:
        raise Rejected("Flute length is shorter than the modeled cut from stock top.")
    layers = math.ceil(depth/settings["stepdown"] - 1e-10)
    if not 1 <= layers <= 15 or depth/layers < 0.01:
        raise Rejected("Choose a stepdown giving 1–15 layers, each at least 0.01 mm.")
    lift = top + settings["lift"]
    tool = dict(diameter=d, shank_diameter=d, flute=flute, projection=projection,
                holder_diameter=settings["holder_diameter"], holder_length=settings["holder_length"])
    moves = []
    for i in range(layers):
        z = top - depth*(i+1)/layers
        moves.append(dict(mode="cut", end=[*ends[i % 2], z]))
        moves.append(dict(mode="cut", end=[*ends[(i+1) % 2], z]))
    moves.append(dict(mode="travel", end=[*ends[layers % 2], lift]))
    job = dict(schema="qcam.sweep/1", units="mm", part=filename, stock=stock, fixtures=request["fixtures"],
               tool=tool, start=[*ends[0], lift], moves=moves)
    # Every completed layer is a capsule. The uncut boundary has a constant
    # radial offset from both arcs and from the straight sections.
    area = length*d + math.pi*(d/2)**2
    nominal = length*feature["width"] + math.pi*feature["corner_radius"]**2
    info = dict(slot=index, number=number, settings=settings, layers=layers, step=depth/layers,
                wall=wall, floor=floor, expected=area*depth, length=length,
                remaining=nominal*feature["depth"]-area*(feature["depth"]-floor))
    return job, info


def check_removal(report, plan):
    moves = report["moves"]
    if len(moves) > 2*plan["layers"]+1:
        raise Rejected("Unexpected move count in slot replay.")
    disk = math.pi*(report["tool"]["diameter"]/2)**2
    for i, move in enumerate(moves):
        if move["hit"]:
            plan["verified_layers"] = i//2
            return
        layer = plan["expected"]/plan["layers"]
        expected = (i//2+1)*layer if i % 2 else (i//2)*layer + disk*plan["step"]
        if i == 2*plan["layers"]:
            expected = plan["expected"]
        if not math.isclose(expected, move["total_removed"], rel_tol=1e-7, abs_tol=1e-5):
            raise Rejected("Stock removal disagrees with the slot dimensions. Path withheld.")
    if len(moves) != 2*plan["layers"]+1:
        raise Rejected("Incomplete slot replay.")
    plan["verified_layers"] = plan["layers"]
