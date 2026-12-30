"""Read-only QCAM JSON for imported CAD. No machine connection or identity verification."""
import argparse
from contextlib import redirect_stdout
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import runpy
import sys
from threading import Event

ROOT = Path(__file__).resolve().parents[1]
IDENTITY = ("archive_sha256 identifies the complete ZIP, member_sha256 the exact UTF-8 member "
            "name, and spindle_sha256 the selected STEP bytes.")
SCOPE = ("Imported geometry only. start_mm and end_mm locate the virtual holder base in the "
         "part STEP frame. Fraction and gap describe one sample. Only lower_bound covers "
         "a complete pass. No machine identity or physical clearance is verified.")


class Problem(Exception):
    """Only fixed, path-free messages reach stdout."""


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **options):
        super().__init__(*args, allow_abbrev=False, **options)

    def error(self, message):
        # argparse's built-in diagnostics can echo paths or arbitrary input.
        raise Problem("Invalid arguments. Use --help for the selected command.")


def coordinate(text):
    if not re.fullmatch(r"[+-]?(?:[0-9]{1,8}(?:\.[0-9]{0,10})?|\.[0-9]{1,10})", text):
        raise ValueError
    value = float(text)
    if abs(value) > 100000:
        raise ValueError
    return value


def indices(text):
    if not re.fullmatch(r"[1-9][0-9]{0,2}(?:,[1-9][0-9]{0,2}){0,15}", text):
        raise ValueError
    values = tuple(map(int, text.split(",")))
    if len(set(values)) != len(values) or max(values) > 128:
        raise ValueError
    return values


def feature_number(text):
    if not re.fullmatch(r"[1-9][0-9]{0,5}", text):
        raise ValueError
    return int(text)


def parse(argv):
    parser = Parser(prog="spindle.py", description=__doc__,
                    epilog="Use Python -IB. Set QCAM_READER_PYTHON for STEP commands.")
    commands = parser.add_subparsers(dest="command", required=True)
    members = commands.add_parser("members", help="List STEP members and the ZIP digest.",
                                  description="Return eligible STEP names and archive_sha256 from one ZIP snapshot.")
    members.add_argument("file", type=Path, help="Local ZIP")
    source = Parser(add_help=False)
    source.add_argument("file", type=Path, help="Local STEP or ZIP")
    source.add_argument("--member", help="Exact STEP member from members, required for ZIP")
    source.add_argument("--archive-sha256", help="Require archive_sha256 from members before reading the STEP")
    source.add_argument("--sha256", help="Require spindle_sha256 from inspect")
    commands.add_parser("inspect", parents=[source], epilog=IDENTITY,
                        help="List solids with bounds in mm and volumes in mm³.")
    cmd = commands.add_parser("simulate", parents=[source],
                              description=SCOPE, epilog=IDENTITY,
                              help="Compare imported components with a part and fixture in a virtual pass.")
    analyze = commands.add_parser("analyze", help="Check all recognized features against the Fusion library.")
    stock = commands.add_parser("stock", help="Measure stock excess and shortfall independently of coverage.",
                                description="Apply an explicit translation to the stock in the part's XYZ axes.")
    stock.add_argument("--stock", type=Path, required=True, help="Separate stock STEP")
    stock.add_argument("--stock-sha256", help="Require a stock digest from a previous comparison")
    placement = stock.add_mutually_exclusive_group(required=True)
    placement.add_argument("--offset", type=coordinate, nargs=3, metavar=("X", "Y", "Z"),
                           help="Stock translation in mm. Use 0 0 0 for the exported frame.")
    placement.add_argument("--registration", type=Path, help="Remeasure a saved .qstock with both originals")
    regions = commands.add_parser("regions", help="Inspect staged openings and floor evidence on the same STEP.")
    compare = commands.add_parser("compare", help="Compare two Fusion libraries on the same STEP solid.")
    compare.add_argument("--against", type=Path, required=True, help="Second Fusion .tools or .json library")
    compare.add_argument("--against-sha256", help="Require the second library digest from a previous comparison")
    variant = commands.add_parser("variant", help="Preview one larger round through hole on a plate.")
    variant.add_argument("--feature", type=feature_number, required=True, help="One-based original hole")
    variant.add_argument("--diameter", type=coordinate, required=True, help="New diameter in mm")
    slot = commands.add_parser("preview-slot", help="Check one longer through slot on a verified plate.")
    slot.add_argument("--feature", type=feature_number, required=True, help="One-based slot from analyze")
    slot.add_argument("--length", type=coordinate, required=True, help="New overall length in mm")
    evidence = commands.add_parser("evidence", help="Explain cutter choices, exclusions and holder profiles.")
    replay = commands.add_parser("replay", help="Rebuild and verify an existing bore revision offline.")
    replay.add_argument("--revision", type=Path, required=True, help="Saved QCAM .qrev file")
    for sub in (analyze, stock, compare, variant, slot, cmd, evidence, replay, regions):
        sub.add_argument("--part", type=Path, required=True, help="Original part STEP")
        sub.add_argument("--library", type=Path, required=True, help="Local Fusion .tools or .json library")
        sub.add_argument("--part-sha256", required=sub is slot, help="Require the part digest from a previous analysis")
        sub.add_argument("--library-sha256", required=sub is slot, help="Require the library digest from a previous analysis")
    cmd.add_argument("--fixture", type=Path, required=True, help="Fixture STEP")
    cmd.add_argument("--solids", type=indices, required=True, help="Distinct one-based indices, e.g. 1,2,3")
    cmd.add_argument("--axis", choices=("+X", "-X", "+Y", "-Y", "+Z", "-Z"), required=True,
                     help="Signed source axis aligned to +Z, e.g. --axis=-Y")
    cmd.add_argument("--datum", type=coordinate, nargs=3, required=True, metavar=("X", "Y", "Z"),
                     help="Mating datum in the imported STEP frame, mm")
    cmd.add_argument("--fixture-offset", type=coordinate, nargs=3, default=(0., 0., 0.),
                     metavar=("X", "Y", "Z"), help="Fixture center from part center, mm (default 0 0 0)")
    cmd.add_argument("--pass-axis", choices=("X", "Z"), default="X", help="Across X (default) or down Z")
    cmd.add_argument("--offset", type=coordinate, nargs=2, default=(0., 0.), metavar=("Y", "Z"),
                     help="Holder base from part center, mm (default 0 0). For Z, use the end pose.")
    cmd.add_argument("--feature", type=feature_number, help="One-based feature, default first with an assigned holder")
    keys = [token.partition("=")[0] for token in argv if token.startswith("--")]
    if len(set(keys)) != len(keys):
        raise Problem("Specify each option once.")
    args = parser.parse_args(argv)
    if args.command == "stock":
        for key in (args.part_sha256, args.stock_sha256, args.library_sha256):
            if key is not None and not re.fullmatch("[a-f0-9]{64}", key):
                raise Problem("Expected a lowercase source SHA-256 digest.")
    if args.command == "preview-slot":
        if not all(re.fullmatch("[a-f0-9]{64}", key) for key in (args.part_sha256, args.library_sha256)):
            raise Problem("Use both source fingerprints from analyze.")
        if args.length <= 0:
            raise Problem("Use a positive overall length in mm.")
    if args.command in ("inspect", "simulate"):
        if (args.file.suffix.lower() == ".zip") != (args.member is not None):
            raise Problem("Specify --member for a ZIP. Omit it for a STEP.")
        if args.archive_sha256 is not None:
            if args.member is None:
                raise Problem("Use --archive-sha256 only with a ZIP.")
            if not re.fullmatch("[a-f0-9]{64}", args.archive_sha256):
                raise Problem("Expected a lowercase archive SHA-256 digest.")
        if args.sha256 is not None and not re.fullmatch("[a-f0-9]{64}", args.sha256):
            raise Problem("Expected a lowercase STEP SHA-256 digest.")
    return args


def analyze(args, reader, cancel):
    from qcam_core import cutter_library, part as cad, setup_project, simulation

    try:
        library = cutter_library.load_cutters(args.library)
        part = setup_project.import_step(args.part, reader, cancel)
        if args.part_sha256 is not None and part.key != "step:" + args.part_sha256:
            raise Problem("The part differs from the analyzed STEP.")
        if args.library_sha256 is not None and library.sha256 != args.library_sha256:
            raise Problem("The library differs from the analyzed Fusion library.")
        return part, simulation.simulate(part, library)
    except (OSError, ValueError, cad.PartError):
        raise Problem("Check the single-solid STEP and Fusion library.") from None


def compare_stock(args, reader, cancel):
    """Report independent geometric overlap and automatic coverage on the same target."""
    from qcam_core import part as cad, setup_project, stock_comparison, stock_registration
    from qcam_core.study_report import report

    part, study = analyze(args, reader, cancel)
    try:
        if args.registration is not None:
            raw = stock_registration.read(args.registration.absolute())
            record = stock_registration.parse(raw)
            if args.stock_sha256 is not None and record.stock.step_sha256 != args.stock_sha256:
                raise Problem("The stock registration refers to another STEP.")
            restored = stock_registration.remeasure(record, part, args.stock.absolute(), reader, cancel)
            stock, result = restored.stock, restored.comparison
            registration = sha256(raw).hexdigest()
        else:
            stock = setup_project.import_step(args.stock, reader, cancel)
            if args.stock_sha256 is not None and stock.key != "step:" + args.stock_sha256:
                raise Problem("The stock differs from the expected STEP.")
            result = stock_comparison.assess(part, stock, reader, cancel, offset=tuple(args.offset))
            registration = None
    except (ValueError, OSError, cad.PartError):
        raise Problem("Cannot verify the stock comparison. Check both STEP solids and their placement.") from None

    def region(item):
        return dict(volume_mm3=item.volume_mm3, min_xyz_mm=item.bounds_mm[:3], max_xyz_mm=item.bounds_mm[3:],
                    part_faces=[i + 1 for i in item.before_faces], stock_faces=[i + 1 for i in item.after_faces])

    return dict(
        schema="qcam.stock-comparison/1", target=report(study),
        stock_sha256=stock.key.removeprefix("step:"), stock_geometry_sha256=stock.index.geometry_digest,
        registration_sha256=registration, stock_translation_mm=result.offset,
        part_mm3=result.part_mm3, stock_mm3=result.stock_mm3, shared_mm3=result.shared_mm3,
        excess_mm3=result.excess_mm3, shortfall_mm3=result.shortfall_mm3, band_mm=result.band_mm,
        excess=[region(item) for item in result.difference.added],
        shortfall=[region(item) for item in result.difference.removed],
        scope="Geometric estimate in part XYZ. Stock orientation fixed. Face numbers start at 1. "
              "Target coverage is independent of stock. No fixture, motion or physical verification.",
    )


def simulate(args, spindle, reader, cancel):
    from qcam_core import motion, part as cad, setup_project

    part, study = analyze(args, reader, cancel)
    library = study.library
    try:
        selected = spindle.bind(args.solids, args.axis, tuple(args.datum))
        fixture = setup_project.import_step(args.fixture, reader, cancel)
    except (OSError, ValueError, cad.PartError):
        raise Problem("Check the selection and single-solid fixture.") from None
    index = (args.feature - 1 if args.feature is not None else
             next((i for i, c in enumerate(study.choices)
                   if c.disk and c.disk.segments and not c.disk.holder_issue), -1))
    if not 0 <= index < len(study.choices):
        raise Problem("No matching feature with an assigned holder.")
    choice = study.choices[index]
    try:
        request = motion.query(part, fixture, args.fixture_offset, study, index,
                               selected, args.pass_axis, args.offset)
    except ValueError:
        raise Problem("Check the selected feature, its assigned holder and the offsets.") from None
    data = motion.assess(request, part.raw, fixture.raw, selected, reader, cancel)
    if "error" in data:
        raise Problem("Translation unassessed. Check the selected solids and geometry reader.")
    results = {}
    for pair, record in data["results"].items():
        results[pair] = {k: record[k] for k in ("status", "component", "fraction", "gap", "volume",
                                               "lower_bound", "points", "evaluations", "band_mm")}
        if pair.startswith("spindle-"):
            results[pair]["source_index"] = args.solids[record["component"] - 1]
    return dict(request_id=data["request_id"], results=results,
                largest_axial_cylinder_mm=data.get("diameter"),
                sources_sha256=dict(part=part.key[5:], fixture=fixture.key[5:], library=library.sha256),
                assignment=dict(feature=index+1, feature_key=choice.hole.key, partial=choice.partial,
                                tool_guid=choice.disk.guid, row=choice.disk.row),
                selection=dict(solids=args.solids, axis=args.axis, datum_mm=args.datum),
                placement=dict(fixture_offset_mm=args.fixture_offset, pass_axis=args.pass_axis,
                               holder_offset_mm=args.offset, start_mm=data["start"], end_mm=data["end"]),
                scope=SCOPE)


def run(args):
    try:
        with redirect_stdout(io.StringIO()):
            launch = runpy.run_path(str(ROOT / "launch.py"))
            launch["verify"]()
    except (SystemExit, OSError):
        raise Problem("Use Python -IB and a verified QCAM checkout.") from None
    sys.path.insert(0, str(ROOT))
    from qcam_core import motion, spindle_archive

    if args.command == "members":
        raw = motion.archive_bytes(args.file)
        return dict(members=spindle_archive.entries(raw), archive_sha256=sha256(raw).hexdigest())
    reader = Path(os.environ.get("QCAM_READER_PYTHON", ""))
    try:
        launch["reader_check"](reader, full=False)
    except ValueError:
        raise Problem("Set QCAM_READER_PYTHON to the trusted local reader.") from None
    cancel = Event()
    if args.command == "stock":
        return compare_stock(args, reader, cancel)
    if args.command == "regions":
        from qcam_core import regions
        body,study = analyze(args,reader,cancel)
        return dict(schema="qcam.regions/1",source=body.key,geometry=study.geometry,
                    library_sha256=study.library.sha256,observations=regions.inspect(body),
                    simulated=study.simulated,features=len(study.choices),
                    scope="Observed profiles only. No extra cutter, removal, stock or setup inferred.")
    if args.command == "analyze":
        from qcam_core.study_report import report
        _, study = analyze(args, reader, cancel)
        return report(study)
    if args.command == "evidence":
        from qcam_core.tool_evidence import explain
        _, study = analyze(args, reader, cancel)
        try:
            output = explain(study)
        except ValueError:
            raise Problem("Cannot verify these choices within the 20,000 feature and cutter pair limit.") from None
        for feature in output["features"]:
            if feature["holder"]:
                feature["holder"].pop("name", None)
        return output
    if args.command == "preview-slot":
        from qcam_core import plate_slots, study_report
        part, study = analyze(args, reader, cancel)
        index = args.feature - 1
        if not 0 <= index < len(study.choices) or study.choices[index].hole.kind != "Through slot":
            raise Problem("Choose the feature number of a through slot from analyze.")
        try:
            change = plate_slots.lengthen(part, study, index, args.length, reader, cancel)
        except (ValueError, OSError, ArithmeticError):
            raise Problem("Cannot verify this length. Check the through plate, increase and spacing.") from None
        before = study_report.report(study)
        after = study_report.report(change.study)
        return dict(sources_sha256=before["sources_sha256"],
                    revised_sources_sha256=after["sources_sha256"],
                    original=before["features"][index],
                    revised=after["features"][change.index],
                    features=len(study.choices), original_covered=study.simulated,
                    revised_covered=change.study.simulated, volume_reduction_mm3=change.removed_mm3,
                    scope="Temporary slot preview only. Recheck feature numbers after editing. "
                          "No file published. No fixture or motion checks.")
    if args.command in ("variant", "replay"):
        from qcam_core import bore_revision, plate_edit, setup_project
        part, study = analyze(args, reader, cancel)
        try:
            if args.command == "replay":
                text = setup_project.read_bounded(args.revision, 8192).decode("ascii")
                i, diameter = bore_revision.target(text, study)
            else:
                i, diameter = args.feature - 1, args.diameter
            _, updated, _, receipt = plate_edit.rebuild(part, study, i, diameter, reader, cancel)
            if args.command == "replay":
                record = bore_revision.reopen(text, receipt, study, updated)
                return dict(active=record["active"], record_sha256=record["record_sha256"], variant=receipt)
            return receipt
        except (ValueError, OSError, RecursionError, ArithmeticError):
            if args.command == "replay":
                raise Problem("Cannot reproduce this bore revision on the supplied plate and library.") from None
            raise Problem("Use a larger round through hole on a verified plate. Check spacing.") from None
    if args.command == "compare":
        from qcam_core import cutter_library, library_delta, simulation
        part, study = analyze(args, reader, cancel)
        try:
            library = cutter_library.load_cutters(args.against)
            if args.against_sha256 is not None and library.sha256 != args.against_sha256:
                raise Problem("The second library differs from the compared Fusion library.")
            return library_delta.compare(study, simulation.simulate(part, library))
        except (OSError, ValueError):
            raise Problem("Check the second Fusion library and part.") from None
    if args.member is not None:
        # Pin and unpack the same bounded snapshot, even if the file is replaced.
        raw = motion.archive_bytes(args.file)
        digest = sha256(raw).hexdigest()
        if args.archive_sha256 is not None and args.archive_sha256 != digest:
            raise Problem("The ZIP differs from the listed archive digest.")
        spindle = motion.from_archive(raw, args.member)
        del raw
    else:
        spindle = motion.read_spindle(args.file)
    if args.sha256 is not None and args.sha256 != spindle.digest:
        raise Problem("The spindle STEP differs from the inspected digest.")
    if args.command == "inspect":
        rows = motion.inspect_spindle(spindle, reader, cancel)
        details = dict(solids=[{k: row[k] for k in ("index", "bounds", "volume")} for row in rows])
    else:
        details = simulate(args, spindle, reader, cancel)
    return dict(spindle_sha256=spindle.digest, archive_sha256=spindle.archive or None,
                member_sha256=sha256(spindle.member.encode("utf-8")).hexdigest() if spindle.archive else None,
                machine_identity="unverified",
                length_unit="mm", volume_unit="mm3", **details)


def main():
    os.umask(0o077)
    try:
        args = parse(sys.argv[1:])
        result = run(args)
        print(json.dumps({**result, "command": args.command}, allow_nan=False, sort_keys=True))
        return 0
    except KeyboardInterrupt:
        print(json.dumps(dict(error="Canceled.")))
        return 130
    except Problem as exc:
        error = str(exc)
    except Exception:
        error = "Cannot read or verify the supplied inputs. Check the files and local reader."
    print(json.dumps(dict(error=error)))
    return 2


if __name__ == "__main__":
    sys.exit(main())
