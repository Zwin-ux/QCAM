"""Published, byte-paired LinuxCNC records. No controller or external interpreter is invoked."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re

from .mill_curves import Arc, Point, from_plane
from .setup_project import read_bounded

LINUX_COMMIT = "86cdca76fa2a36274c432caa21952b23c267989a"
CAMOTICS_COMMIT = "a26af50604877e3c863091103b6667b207fa79ad"


@dataclass(frozen=True, slots=True)
class Pair:
    name: str
    path: str
    source: str
    record: str

    @property
    def sidecar(self):
        if self.path.startswith("good/"):
            return self.path.rsplit("/", 1)[-1] + ".expected"
        return "expected"


# Pin source AND reference. The file name cannot qualify a match.
LINUX = (
    Pair("Door latch cam", "cam-nisley/cam.ngc",
         "53b44dd2d014595eaccae098364aaf904fbd27bc2278bf3f368536a961972a4a",
         "eaa5ccb98fa0c852c3141f9b229450b09aea313a4b53d06995f291e9704856fc"),
    Pair("Compensated paths", "crazy-paths/test.ngc",
         "995da5381bcffdae4b18597a2c0dcd53ca6e8e1187e2f9533b9b5732248f5d6d",
         "176aebeb615403910a17390b7db13ae0325c256881899402cbcc3d295c31207d"),
    Pair("G17 · G98 cycle", "g81/g17/g98/g17-g98-g81.ngc",
         "d17f3733f49379b4273924c9186876b0ed444109e911cfa6461e4c785da64f20",
         "d5817727fc68f385b1645d62dea4b5e03fa56b44ea1ccb09a96302e6e061a0b6"),
    Pair("G17 · G99 cycle", "g81/g17/g99/g17-g99-g81.ngc",
         "c63edc3fd02e9be972320b34018741645ab69d97f805c6a0779c26b20b7df35f",
         "4baa516fd793a4dae4d59080492b9a662a1433cf492a9c46fd71ea8dca7f3b07"),
    Pair("G18 · G98 cycle", "g81/g18/g98/g18-g98-g81.ngc",
         "6dafd834152dac05567e526de0614074eb92b1b9228954417547bcc025ce3fdb",
         "42f085d300a75e73f065fd1ad6cef09a0c4f2968d22fba304485b39d577ffd62"),
    Pair("G18 · G99 cycle", "g81/g18/g99/g18-g99-g81.ngc",
         "f32d9cce38aa94994b853b6996ee7c04ad5db5c8e43a5eb87a1f642a9a65b965",
         "092c549f1386414e46ababd68bb58ac56b30132b0ff2628956d537bb619b5b17"),
    Pair("G19 · G98 cycle", "g81/g19/g98/g19-g98-g81.ngc",
         "6566d147f89aac6ea170e9c088c78c3ae3e1b24f80510b5311ef2a3322670a7c",
         "7fd62d211afc7a3bdbf9d04e98f7e95f58f539ece6017b0f306e58eabff68597"),
    Pair("G19 · G99 cycle", "g81/g19/g99/g19-g99-g81.ngc",
         "c98a420196d12cf531120e52583cb2e366d9666289c54ea69a0757e9e257d358",
         "d7bc9a2acccb38f268bbec157212b282c0329c4b03d41f2673832f3535b5a9e5"),
    Pair("Big Imperial arc", "good/good-arc.big.imperial.center-format.ngc",
         "6c10c0966bc5095554020ff4f0f600c794a406f7d91f49c830b5689b3fbd648e",
         "ccef802ddd2b1cda074dab14bdaeda6da33aec5e409684151d2897387491e0fa"),
    Pair("Big Metric arc", "good/good-arc.big.metric.center-format.ngc",
         "8790523ccf6fcf471359cc4db01e56287d34a4fa5e0c536a8f9b0a6a55d608f5",
         "be1d4d339a5f2ba78e3cd9233675e88e00d0b4c6fc15b8d39449b73ab0f78588"),
    Pair("Medium Imperial arc", "good/good-arc.medium.imperial.center-format.ngc",
         "72cf55cdd1e47c5abd7e2d173c6d18179f8c76c611d6c4e9bc6a6b47bd3328b9",
         "1a228720f3126454b27b7baa5d5675a41e04f1040d4f0d80fc5e20ed1706ab3c"),
    Pair("Medium Metric arc", "good/good-arc.medium.metric.center-format.ngc",
         "7971bf0613998f9c9e2d4293f99640637be57a98ea5f984c9531feafc85e54a3",
         "79c8b78a27f3f3d1dacb80ff4e69362bf62ca13fda9b02316a1518868a5248aa"),
    Pair("Small Imperial arc", "good/good-arc.small.imperial.center-format.ngc",
         "c547d76732062f503f210fb105b3cdfaec2671418107850003d74e97789078c4",
         "8b637ac5d4276578fa81da634e6f5265c0eb827682f702f935f88efb8457e5c2"),
    Pair("Small Metric arc", "good/good-arc.small.metric.center-format.ngc",
         "e9d0dcf149f31edf40506beb3071ae6736f443e4c34d458d6e522aab1f6d058a",
         "b2ed9540fd37e1776b54bb0dce499f974460f2f95119bf42fd23186bcbb8af2b"),
    Pair("Inside corners", "inside-corners/test.ngc",
         "ffb83afccac02bc1e4398b4e55f2341689b5a832f81f313a2b8fec332119014a",
         "b12d92882dcd6df7389516a54741f8642ddec1c385ba9d56abbc46c21ee0d3ed"),
)
CAMOTICS = {
    "b5291b26fcbe1994e51ded4ba59f907e9d957d3e79f5afc9f1a6f73169e6fc96": "DXFTest",
    "2c45f6a27541c1f5626ce5e289c7f198464c492b2c3b4e02edcf0b0441e0b619": "DowelTest",
    "66c2699e3bc70606346e0add234d5a874967affd0c3feb3673b29f86d0e6fba0": "RotateTest",
    "bdc846019d398f837cc8875c67d785d2631885a91aa5a297be94379df216bc58": "SquareTest",
    "ab1854d0172f8220dd0a61ca6039635a62f36ccb90dea2eb56dfc898df4678d5": "SquaresTest",
    "97f4176de479deabe512a768c3c116272a132e0a03a8bf420553c139ea3c6a5b": "StarTest",
}


def paired(digest):
    return next((p for p in LINUX if p.source == digest), None)


@dataclass(frozen=True, slots=True)
class Motion:
    record: int
    kind: str
    start_mm: Point | None
    end_mm: Point
    arc: Arc | None
    units: str
    plane: str
    feed_mm_min: float | None

    @property
    def precision_mm(self):
        # A half-unit in the printed fourth decimal place plus a rounding guard.
        return (.00127 if self.units == "G20" else .00005) + 1e-9


@dataclass(frozen=True, slots=True)
class Trace:
    pair: Pair
    rows: int
    motions: tuple[Motion, ...]


def read_record(source_path, source_digest):
    return parse_record(source_digest, record_bytes(source_path, source_digest))


def record_bytes(source_path, source_digest):
    """Read a fixed sibling only on an explicit request, never search for files."""
    pair = paired(source_digest)
    if pair is None:
        raise ValueError("This original has no pinned reference.")
    try:
        source = read_bounded(source_path, 1 << 20)
        if sha256(source).hexdigest() != source_digest:
            raise ValueError("The source changed.")
        raw = read_bounded(Path(source_path).with_name(pair.sidecar), 128 * 1024)
    except (OSError, ValueError):
        raise ValueError("Cannot pair the current program with its original reference.") from None
    if sha256(raw).hexdigest() != pair.record:
        raise ValueError("Reference changed. Links are unavailable.")
    return raw


_ROW = re.compile(r"\s*(?:[0-9]+\s+)?N\.{5}\s+([A-Z0-9_]+)\((.*)\)")
_PLANES = {"CANON_PLANE_XY": "G17", "CANON_PLANE_XZ": "G18", "CANON_PLANE_YZ": "G19"}
_UNITS = {"CANON_UNITS_MM": ("G21", 1.), "CANON_UNITS_INCHES": ("G20", 25.4)}
_MOTION = {"STRAIGHT_TRAVERSE": "rapid", "STRAIGHT_FEED": "feed", "ARC_FEED": "arc"}


def parse_record(source_digest, raw):
    """Parse only published records in this revision's positive list.

    N..... is a missing source number. The physical record row is not a source line.
    The standalone interpreter starts in XY. No initial position is inferred.
    """
    pair = paired(source_digest)
    if (pair is None or type(raw) is not bytes or len(raw) > 128 * 1024
            or sha256(raw).hexdigest() != pair.record):
        raise ValueError("The reference and original do not match the published pair.")
    rows = raw.decode("ascii").splitlines()
    output = []
    plane, units, scale = "G17", None, None
    feed = position = None
    for line, text in enumerate(rows, 1):
        match = _ROW.fullmatch(text)
        if not match:
            raise ValueError("Unrecognized reference record.")
        name, body = match.groups()
        if name == "USE_LENGTH_UNITS":
            units, scale = _UNITS[body]
        elif name == "SELECT_PLANE":
            plane = _PLANES[body]
        elif name == "SET_FEED_RATE":
            feed = float(body) * scale
        elif name in _MOTION:
            numbers = tuple(map(float, body.split(",")))
            if not units or any(numbers[-3:]):
                raise ValueError("The record requires additional axes or units.")
            arc = None
            if name == "ARC_FEED":
                u, v, cu, cv, turns, normal = numbers[:-3]
                if not turns.is_integer():
                    raise ValueError("Invalid arc turns in the reference.")
                end = from_plane(plane, u * scale, v * scale, normal * scale)
                arc = Arc(plane, (cu * scale, cv * scale), int(turns))
                arc.describe(position, end)
            else:
                x, y, z = numbers[:-3]
                end = x * scale, y * scale, z * scale
            speed = None if name == "STRAIGHT_TRAVERSE" else feed
            output.append(Motion(line, _MOTION[name], position, end, arc, units, plane, speed))
            position = end
    if not output:
        raise ValueError("The reference contains no motion.")
    return Trace(pair, len(rows), tuple(output))
