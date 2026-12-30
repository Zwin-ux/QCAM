"""Time the native review checks on this machine. Never install, upload or run legacy tools."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
# Launch and record semantics only. Run the live model path separately.
SUITE = """
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
loader=unittest.defaultTestLoader
suite=loader.loadTestsFromNames(["tests.test_native_startup.EnvironmentTests",
                               "tests.test_inspection.InputChecks"])
result=unittest.TextTestRunner().run(suite)
if not result.wasSuccessful() or result.skipped or result.testsRun!=6:
    sys.exit(1)
print(result.testsRun)
"""


def require(condition, reason):
    if not condition:
        raise SystemExit(reason)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true",
                        help="Also run the visible window and restart checks on the host")
    parser.add_argument("--plugins", action="store_true",
                        help="Also exercise local review sharing and the Node plugin on POSIX")
    parser.add_argument("--report", type=Path, help="Unused JSON filename outside the checkout")
    parser.add_argument("--draft-views", type=Path, help="New external directory for captures and a portable review")
    parser.add_argument("--step", type=Path, required=True, help="First public STEP with five or more hole centers")
    parser.add_argument("--second", type=Path, required=True, help="Different public STEP with hole centers")
    parser.add_argument("--catalog", type=Path, required=True, help="Public review catalog with two active entries")
    parser.add_argument("--nist", type=Path, help="NIST tool_motions spacer, stock and assembly originals")
    parser.add_argument("--libraries", type=Path, help="Folder of five original Fusion libraries for the simulation gate")
    parser.add_argument("--rev", type=Path, help="Original manufacturer REV-41-1793 STEP for independent coverage")
    parser.add_argument("--recesses", type=Path, help="Five original public STEP parts for blind floors")
    parser.add_argument("--workbench", type=Path,
                        help="Two original Prusa frame DXFs. Also check the seven STEP models under --recesses.")
    parser.add_argument("--fixtures",type=Path,help="Original drawer, vise jaw and version 35 Fusion library")
    parser.add_argument("--mill",type=Path,help="Original external Virtual Mill reference library")
    parser.add_argument("--arc-examples", type=Path, help="Pinned LinuxCNC and CNCjs mixed-motion originals")
    parser.add_argument("--spindle",type=Path,help="Original HTNC kit STEP for translation checks")
    parser.add_argument("--bearing",type=Path,help="Public bearing STEP for the curved-surface check")
    parser.add_argument("--spindle-archive",type=Path,help="Original goBILDA bearing ZIP for import checks")
    parser.add_argument("--wheel",type=Path,help="Original 3624-0014-0096 STEP for nested placements")
    args = parser.parse_args()
    if args.arc_examples and not args.mill:
        parser.error("Use --arc-examples with --mill.")
    if args.plugins and os.name != "posix":
        parser.error("--plugins requires local Unix sockets.")
    if args.workbench and not args.recesses:
        parser.error("Use --workbench with --recesses and --libraries.")
    if args.wheel and not args.spindle:
        parser.error("Use --wheel with --spindle.")
    if args.spindle_archive and not args.spindle:
        parser.error("Use --spindle-archive with --spindle.")
    if args.bearing and not args.spindle:
        parser.error("Use --bearing with --spindle.")
    if args.spindle and not args.fixtures:
        parser.error("Use --spindle with --fixtures.")
    if args.fixtures and not args.recesses:
        parser.error("Use --fixtures with --recesses and --libraries.")
    if args.recesses and not args.libraries:
        parser.error("Use --recesses with --libraries.")
    if args.nist and not args.libraries:
        parser.error("Use --nist with --libraries.")
    if args.rev and not args.libraries:
        parser.error("Use --rev with --libraries.")
    views = args.draft_views.resolve() if args.draft_views else None
    if views and (views.exists() or views.is_relative_to(ROOT) or not views.parent.is_dir()):
        parser.error("Choose an unused capture directory outside the checkout.")
    target = args.report
    if target and (target.suffix != ".json" or target.is_symlink() or target.exists()
                   or target.resolve().is_relative_to(ROOT) or not target.parent.is_dir()):
        parser.error("Choose a new JSON file outside the checkout.")
    ui = Path(os.environ.get("QCAM_PYTHON", sys.executable))
    require(ui.is_absolute() and ui.is_file(), "Use an absolute QCAM_PYTHON path.")
    env = dict(os.environ, QCAM_PYTHON=str(ui))
    env["QT_QPA_PLATFORM"] = "offscreen"
    metadata = {"scope": "local native review", "phases": {}}
    start = perf_counter()
    def stamp(path, extensions):
        require(path.is_file() and not path.is_symlink() and not path.resolve().is_relative_to(ROOT)
                and path.suffix.lower() in extensions and 0<path.stat().st_size<=16*1024*1024,
                "Use a regular external input in the required format.")
        return hashlib.sha256(path.read_bytes()).hexdigest()

    files={"STEP":(args.step,(".step",".stp")), "SECOND":(args.second,(".step",".stp")),
           "CATALOG":(args.catalog,(".qcatalog",))}
    if args.nist:
        files["NIST_PART"] = (args.nist / "spacer.prt.hh.sat.stp", (".stp",))
        files["NIST_STOCK"] = (args.nist / "stock.prt.hh.sat.stp", (".stp",))
        files["NIST_ASSEMBLY"] = (args.nist / "tool_motions.asm.19", (".19",))
    libraries = ("Carbide3D.json", "Catalyst.json", "Copenhagen.tools", "Denhac.json", "Langmuir.json")
    if args.libraries:
        for i, name in enumerate(libraries):
            files[f"LIBRARY_{i}"] = (args.libraries/name, (".json", ".tools"))
        if args.rev:
            files["REV"] = (args.rev, (".step", ".stp"))
    if args.recesses:
        parts = ("MAGNETIC_PLATFORM.STEP", "MINI-fsenzor-box.STEP", "COVERCHECK_BOTTOM.STEP",
                 "Ko-Base.STEP", "Ko-Case.STEP")
        for i, name in enumerate(parts):
            files[f"FLOOR_{i}"] = (args.recesses/name, (".step",))
    if args.workbench:
        for i, name in enumerate(("MINI-display-box.STEP","MINI-inspection-door.STEP",
                                  "MINI-fsenzor-cover.STEP","COVERCHECK_TOP.STEP")):
            files[f"REGION_{i}"] = (args.recesses/name, (".step",))
        for i, name in enumerate(("MK3v8b.dxf", "MK3-front-plate.dxf")):
            files[f"DRAWING_{i}"] = (args.workbench/name, (".dxf",))
    if args.mill:
        files["MILL_INDEX"]=(args.mill/"machines"/"machines.json",(".json",))
        files["MILL_DOWEL"] = (args.mill / "camotics/tests/tplTests/DowelTest/expect/stdout", ("",))
        interp = args.mill / "linuxcnc/tests/interp"
        files["MILL_B"] = (interp / "g81/g17/g98/g17-g98-g81.ngc", (".ngc",))
        files["MILL_B_RECORD"] = (interp / "g81/g17/g98/expected", ("",))
        files["MILL_B99"] = (interp / "g81/g17/g99/g17-g99-g81.ngc", (".ngc",))
        files["MILL_B99_RECORD"] = (interp / "g81/g17/g99/expected", ("",))
        files["MILL_E"] = (interp / "g81/g18/g98/g18-g98-g81.ngc", (".ngc",))
        files["MILL_E_RECORD"] = (interp / "g81/g18/g98/expected", ("",))
        files["MILL_D"] = (interp / "cam-nisley/cam.ngc", (".ngc",))
        files["MILL_D_RECORD"] = (interp / "cam-nisley/expected", ("",))
        taper = args.mill/"camotics"/"examples"/"vcarve"
        files["MILL_VCARVE"] = (taper/"vcarve.ngc", (".ngc",))
        files["MILL_VCARVE_PROJECT"] = (taper/"vcarve.camotics", (".camotics",))
        flower = args.mill/"camotics"/"examples"/"flower_mold"
        files["MILL_FLOWER"] = (flower/"flower_mold.nc", (".nc",))
        files["MILL_FLOWER_PROJECT"] = (flower/"flower_mold.camotics", (".camotics",))
        bear = args.mill/"camotics"/"examples"/"bear"
        files["MILL_BEAR"] = (bear/"bear.nc", (".nc",))
        files["MILL_BEAR_PROJECT"] = (bear/"bear.camotics", (".camotics",))
        if args.arc_examples:
            files["MILL_MIXED"] = (args.arc_examples / "bug424_long.ngc", (".ngc",))
            files["MILL_NO_END"] = (args.arc_examples / "g2-arc.gcode", (".gcode",))
    if args.fixtures:
        for key,name in (("DRAWER","Voltavox.step"),("JAW","straight-jaw.step"),("V35","Verkstaden5.tools")):
            files[key] = (args.fixtures/name, (Path(name).suffix,))
    if args.spindle:
        files["SPINDLE"]=(args.spindle,(".step",".stp"))
        if args.bearing:
            files["BEARING"]=(args.bearing,(".step",".stp"))
        if args.wheel:
            files["WHEEL"]=(args.wheel,(".step",".stp"))
        if args.spindle_archive:
            files["SPINDLE_ARCHIVE"]=(args.spindle_archive,(".zip",))
    def fingerprints():
        return {k:stamp(path,formats) for k,(path,formats) in files.items()}
    originals=metadata["inputs"]=fingerprints()
    require(originals["STEP"]!=originals["SECOND"], "Supply two different public STEP solids.")
    for key,(path,_) in files.items():
        env["QCAM_CHECK_"+key]=str(path.absolute())

    def run(name, command, cwd, *, visible=False, timeout=300):
        mode = env.copy()
        if visible:
            mode.pop("QT_QPA_PLATFORM", None)
        before = perf_counter()
        try:
            completed = subprocess.run(command, cwd=cwd, env=mode, capture_output=True,
                                       timeout=timeout, text=True, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SystemExit(f"{name} stopped ({type(exc).__name__})") from None
        duration = round(perf_counter() - before, 3)
        metadata["phases"][name] = duration
        print(f"{name}   {duration:.3f} s", flush=True)
        if completed.returncode or "Traceback (most recent call last)" in completed.stderr:
            print(completed.stdout, completed.stderr, file=sys.stderr)
            raise SystemExit(f"{name} failed")
        return completed.stdout

    with TemporaryDirectory(prefix="qcam-check-") as directory:
        tmp = Path(directory)
        archive = tmp / "Candidate.zip"
        run("source archive", [ui, "-IB", ROOT/"tools/package.py", archive], tmp)
        metadata["source_sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
        copy = tmp / "clean source"
        with ZipFile(archive) as z:
            expected = (ROOT/"ALLOWLIST.txt").read_text(encoding="ascii").splitlines()
            require(z.namelist() == expected and z.testzip() is None, "Source inventory differs.")
            z.extractall(copy)
        launcher = [ui, "-IB", copy/"launch.py"]
        if os.name == "posix":
            command = copy / "Launch QCAM.command"
            command.chmod(0o700)
            launcher = [str(command)]
        checks = run("dependencies", [*launcher, "--check"], tmp)
        print(checks.strip())
        metadata["environment_checks"]=int(run("input semantics", [ui,"-IB","-c",SUITE],copy))
        result=run("intake",[*launcher,"--smoke"],tmp,visible=args.native)
        require("PASS file intake" in result,"No direct file intake.")
        tests_dir = copy / "tests"
        run("plugin packages", [ui, "-IB", tests_dir/"plugin_packages.py"], tmp)
        if sys.platform == "darwin":
            run("terminal requests", [ui, "-IB", tests_dir/"test_terminal.py"], tmp)
            run("terminal scripts", [ui, "-IB", tests_dir/"terminal_scripts.py"], tmp)
        run("code panel", [ui, "-IB", tests_dir/"test_code_panel.py"], tmp)
        if args.plugins:
            run("plugin protocol", [ui, "-IB", tests_dir/"plugin_protocol.py"], tmp)
        for task in ("program", "program_search", "program_diff", "program_provenance"):
            run(task, [ui,"-IB",tests_dir/f"public_{task}.py"],tmp)
        if args.mill:
            root = args.mill.absolute()
            if args.plugins:
                run("mill plugin", [ui, "-IB", tests_dir/"public_mill_plugin.py", root], tmp)
            for task in ("mill","mill_replay","mill_surface","mill_machines","mill_recovery",
                         "mill_fixture","mill_rigs","mill_pauses","mill_coverage","mill_probe",
                         "stable_rigs","removal_events","mill_changes","mill_passes","pass_panel",
                         "mill_landmarks","landmark_panel","motion_focus","machine_controls","mill_local_stock"):
                if task=="mill_recovery" and sys.platform!="darwin":
                    continue
                text=run(task,[ui,"-IB",tests_dir/f"public_{task}.py",root],tmp)
                require("PASS" in text or task=="mill_surface" and "bear interactive median" in text,
                        "Incomplete Virtual Mill evidence.")
                if task=="mill_pauses":
                    require("PASS enlarged timeline and source at both sizes" in text,
                            "Missing enlarged text or timeline check.")
                if task=="mill_local_stock":
                    require("PASS cold process" in text and text.count("PASS offscreen local stock")==2,
                            "Missing temporary stock, reopening or layout checks.")
            cone = run("V-carve stock", [ui, "-IB", tests_dir/"public_mill_vcarve.py", root], tmp)
            require("PASS V-carve public path, paired stock, refusal, replay and receipt contracts" in cone,
                    "Missing V-carve path or pairing checks.")
            playback = run("V-carve player", [ui, "-IB", tests_dir/"public_mill_vcarve_player.py", root], tmp)
            require(all(f"PASS offscreen V-carve {size}" in playback for size in (1024, 1440)),
                    "Missing conical study interaction checks.")
            ranges = run("Flower bounds", [ui, "-IB", tests_dir/"public_mill_relief_bounds.py", root], tmp)
            require("PASS Flower mold depth ranges" in ranges, "Missing bounded relief checks.")
            range_view = run("Flower player", [ui, "-IB", tests_dir/"public_mill_relief_bounds_player.py",
                                                root], tmp)
            require(all(f"PASS offscreen depth range {size}" in range_view for size in (1024, 1440)),
                    "Missing bounded relief interactions.")
            bear_ranges = run("Bear bounds", [ui, "-IB", tests_dir/"public_mill_bear_bounds.py", root], tmp)
            require("PASS Bear relief depth ranges" in bear_ranges, "Missing ballnose bounds checks.")
            bear_view = run("Bear player", [ui, "-IB", tests_dir/"public_mill_bear_bounds_player.py", root], tmp, timeout=600)
            require(all(f"PASS offscreen Bear depth range {size}" in bear_view for size in (1024, 1440)),
                    "Missing ballnose depth range interactions.")
            if args.arc_examples:
                arcs = args.arc_examples.absolute()
                core = run("mill arc stock", [ui, "-IB", tests_dir/"public_mill_arc_stock.py", root, arcs], tmp)
                require("PASS Mill XY arc interpretation" in core, "Missing arc interpretation and sample checks.")
                player = run("mill arc player", [ui, "-IB", tests_dir/"public_mill_arc_player.py", root, arcs], tmp)
                require(player.count("PASS offscreen arc stock") == 2 and "PASS cold mixed path" in player,
                        "Missing arc player or cold reopen checks.")
                feed = run("mill feed", [ui, "-IB", tests_dir/"public_mill_feed.py", root, arcs], tmp)
                require("PASS Mill selected feed, exact pins, history, replay and mark limits" in feed,
                        "Missing event, cursor and sample evidence.")
                layer = run("mill feed player", [ui, "-IB", tests_dir/"public_mill_feed_player.py",
                                                root, arcs], tmp)
                require(layer.count("PASS offscreen selected feed") == 2,
                        "Missing selected feed player checks.")
                rapid = run("mill rapid", [ui, "-IB", tests_dir/"public_mill_rapid.py", root, arcs], tmp)
                require("PASS Mill rapid comparison" in rapid, "Missing rapid interval and height checks.")
                check_rapid = run("mill rapid player", [ui, "-IB", tests_dir/"public_mill_rapid_player.py",
                                                         root, arcs], tmp)
                require(check_rapid.count("PASS offscreen rapid comparison") == 2,
                        "Missing rapid comparison viewer checks.")
                summaries = run("rapid list", [ui, "-IB", tests_dir/"public_mill_rapids.py", root, arcs], tmp)
                require("PASS all rapid summaries" in summaries, "Missing rapid order and sample totals.")
                visits = run("rapid list player", [ui, "-IB", tests_dir/"public_mill_rapids_player.py",
                                                    root, arcs], tmp)
                require(all("PASS offscreen rapid list "+str(size) in visits for size in (1024, 1440)),
                        "Missing rapid list selection and return checks.")
                spacing = run("rapid spacing", [ui, "-IB", tests_dir/"public_mill_spacing.py", root, arcs], tmp)
                require("PASS rapid spacing comparison" in spacing, "Missing alternate spacing checks.")
                compared = run("rapid spacing player", [ui, "-IB", tests_dir/"public_mill_spacing_player.py",
                                                         root, arcs], tmp)
                require(all("PASS offscreen rapid spacing "+str(size) in compared for size in (1024, 1440)),
                        "Missing spacing comparison and return checks.")
                metrics = run("path metrics", [ui, "-IB", tests_dir/"public_mill_metrics.py", root, arcs], tmp)
                require("PASS Mill path metrics" in metrics, "Missing path distance and rate checks.")
                readings = run("path metrics player", [ui, "-IB", tests_dir/"public_mill_metrics_player.py",
                                                       root, arcs], tmp)
                require(all("PASS offscreen path metrics "+str(size) in readings for size in (1024, 1440)),
                        "Missing paused path metrics checks.")
                clock = run("feed clock", [ui, "-IB", tests_dir/"public_mill_feed_clock.py", root, arcs], tmp)
                require("PASS public mill feed clock" in clock, "Missing programmed-feed deadlines.")
                paced = run("feed pace", [ui, "-IB", tests_dir/"public_mill_feed_clock_player.py",
                                          root, arcs], tmp, timeout=480)
                require(all(f"PASS offscreen feed pace {size}" in paced for size in (1024, 1440)),
                        "Missing feed pace transport checks.")
            for option in ("relief","coverage","machines","holding","vmc","router","passes","corners","record"):
                result=run("launch "+option,[*launcher,"--smoke","--mill-library",root,"--mill",option],tmp)
                require("PASS mill " in result,"Mill preview did not render.")
        if args.libraries:
            plates = [args.step.absolute(), args.second.absolute()]
            library = args.libraries.absolute()
            extra = ["--rev", args.rev.absolute()] if args.rev else []
            run("first use", [ui, "-IB", tests_dir/"public_first_use.py", plates[1], library], tmp)
            if args.plugins:
                issue_inputs = ["--recesses", args.recesses.absolute()] if args.recesses else []
                if args.fixtures:
                    issue_inputs += ["--fixtures", args.fixtures.absolute()]
                run("part plugin", [ui, "-IB", tests_dir/"public_plugin.py", plates[1], library, *issue_inputs], tmp)
            run("Fusion inputs", [ui,"-IB",tests_dir/"public_cutters.py",library],tmp)
            run("library memory", [ui,"-IB",tests_dir/"public_library_memory.py",library],tmp)
            run("inspection undo", [ui,"-IB",tests_dir/"public_inspect_undo.py",plates[1]],tmp)
            if args.mill:
                flow=run("design flow",[ui,"-IB",tests_dir/"public_design_flow.py",
                                         plates[1],library,args.mill.absolute()],tmp)
                require("PASS 1024" in flow and "PASS 1440" in flow,"Incomplete workspace handoff.")
                design=run("workspace design",[ui,"-IB",tests_dir/"public_workspace_design.py",
                                                plates[1],library,args.mill.absolute()],tmp)
                require("PASS paper CAD" in design,"Incomplete workspace design evidence.")
            run("STEP openings", [ui,"-IB",tests_dir/"public_openings.py",*plates],tmp)
            blind = ["--blind", args.recesses.absolute()/"Ko-Base.STEP"] if args.recesses else []
            for name in ("simulation", "stock", "machine"):
                run(name, [ui,"-IB",tests_dir/f"public_{name}.py",*plates,library,
                           *(extra+blind if name == "machine" else [])],tmp)
            stock_diff = run("stock comparison", [ui, "-IB", tests_dir/"public_stock_comparison.py",
                                                    *plates], tmp)
            require("PASS public stock comparison" in stock_diff, "Missing STEP stock checks.")
            stock_view = run("stock comparison view", [ui, "-IB", tests_dir/"public_stock_comparison_view.py",
                                                         *plates, library], tmp)
            require(all(f"PASS offscreen stock comparison {size}" in stock_view for size in (1024, 1440)),
                    "Missing stock comparison interactions.")
            registration = run("stock registration", [ui, "-IB", tests_dir/"public_stock_registration.py",
                                                      *plates], tmp)
            require("PASS public stock registration" in registration, "Missing stock registration checks.")
            restored = run("stock registration view", [ui, "-IB", tests_dir/"public_stock_registration_native.py",
                                                        *plates, library], tmp, timeout=480)
            require(all(f"PASS offscreen stock registration {size}" in restored for size in (1024, 1440)),
                    "Missing stock registration interactions.")
            if args.nist:
                examples = [files[key][0].absolute() for key in ("NIST_PART", "NIST_STOCK")]
                blank = run("NIST blank", [ui, "-IB", tests_dir/"public_blank.py",
                                           *examples, library], tmp)
                require(blank.count("PASS spacer ") == len(libraries)
                        and blank.count("PASS analytical stock ") == 3
                        and "PASS cold blank registration" in blank and "PASS stock terminal" in blank,
                        "Missing blank comparisons.")
                registered = run("NIST blank view", [ui, "-IB", tests_dir/"public_registered_blank.py",
                                                      *examples, library], tmp, timeout=480)
                require(all(f"PASS offscreen registered blank {size}" in registered for size in (1024, 1440)),
                        "Missing registered blank interactions.")
            run("plate edit", [ui, "-IB", tests_dir/"public_plate_edit.py", *plates, library], tmp)
            run("plate history", [ui,"-IB",tests_dir/"public_plate_history.py",
                                  plates[1],plates[0],library],tmp)
            run("plate receipts", [ui, "-IB", tests_dir/"public_plate_receipts.py", plates[1], library], tmp)
            terminal_slot = run("terminal slot preview", [ui, "-IB", tests_dir/"public_slot_terminal.py",
                                                          plates[1], library], tmp)
            require("PASS pinned terminal slot preview" in terminal_slot, "Missing terminal slot checks.")
            display=run("plate design", [ui,"-IB",tests_dir/"public_plate_panel.py",plates[1],library],tmp)
            require("Plate design checks passed." in display,"Incomplete plate design evidence.")
            difference = run("plate difference", [ui, "-IB", tests_dir/"public_plate_difference.py",
                                                     *plates, library], tmp)
            require("PASS public Plate difference" in difference, "Missing STEP change checks.")
            changes = run("plate difference view", [ui, "-IB", tests_dir/"public_plate_difference_native.py",
                                                      *plates, library], tmp)
            require(all(f"PASS offscreen Plate compare {size}" in changes for size in (1024, 1440)) and
                    "PASS offscreen long Plate mixed result" in changes and "PASS offscreen Plate difference" in changes,
                    "Missing Plate comparison interactions.")
            compare=run("plate stock comparison",[ui,"-IB",tests_dir/"public_plate_compare.py",
                                                   plates[1],library],tmp)
            require(compare.count("PASS offscreen")==4,"Incomplete stock comparison.")
            if args.workbench:
                drawing=run("drawing references",[ui,"-IB",tests_dir/"public_drawing.py",
                                                   args.workbench.absolute()],tmp)
                require("Verified 832 references" in drawing,"Incomplete DXF evidence.")
                run("replace drawing",[ui,"-IB",tests_dir/"public_dirty_dxf.py",
                                       plates[1],args.workbench.absolute()],tmp)
                regions=run("geometry review",[ui,"-IB",tests_dir/"public_regions.py",
                                               args.recesses.absolute(),library],tmp)
                require("Automatic profiles, trimmed floors and modal navigation passed." in regions,
                        "Incomplete STEP geometry review.")
            for task in ("sketch", "workbench", "plate_project", "studio", "feature_browser",
                         "rim","design_transitions"):
                run(task, [ui,"-IB",tests_dir/f"public_{task}.py",plates[1],library],tmp)
            variant = run("variant review", [ui, "-IB", tests_dir/"public_variant.py", plates[1], library], tmp)
            require("PASS proposed edit" in variant, "Missing plate copy and reopen proof.")
            if os.name == "posix":
                live = run("study link", [ui, "-IB", tests_dir/"public_live.py", plates[0], library], tmp)
                require("PASS explicit permission" in live and "PASS expiry" in live,
                        "Missing linked study and revocation proof.")
                offer = run("linked slot proposal", [ui, "-IB", tests_dir/"public_live_slot.py",
                                                     plates[1], library], tmp, timeout=540)
                require(all(f"PASS offscreen live slot {size}" in offer for size in (1024, 1440)),
                        "Missing slot proposal, preview and replay checks.")
            if args.rev:
                third = run("REV geometry", [ui,"-IB",tests_dir/"public_rev.py",args.rev.absolute(),library],tmp)
                require(third.count("PASS REV ") == len(libraries), "Incomplete REV coverage.")
            playback = run("automatic workflow", [ui,"-IB",tests_dir/"public_automatic.py",
                           *plates,library,*extra],tmp,visible=args.native)
            require("PASS 69 automatic openings" in playback and
                    (not args.rev or "PASS REV 13 openings" in playback), "Missing automatic coverage proof.")
            nominal = run("automatic launch", [*launcher,"--fusion-library",library/libraries[2],
                          "--smoke",plates[0]],tmp,visible=args.native)
            require("PASS simulation "+originals["LIBRARY_2"]+" 69 of 69" in nominal and
                    "PASS virtual stock" in nominal, "Launcher did not reach the virtual stock.")
            metadata["plate_library_pairs"] = len(libraries) * (3 if args.rev else 2)
            if args.recesses:
                folder = args.recesses.absolute()
                for stage in ("public_recesses", "public_recess_view", "public_floors"):
                    output = run(stage, [ui,"-IB",tests_dir/(stage+".py"),folder,library], tmp,
                                 visible=(stage=="public_floors" and args.native))
                require("PASS automatic floors" in output, "Incomplete floor workflow.")
                floors = run("floor launch", [*launcher,"--fusion-library",library/libraries[2],
                             "--smoke",folder/parts[0]],tmp,visible=args.native)
                require("PASS measured floors 6 Blind slot" in floors, "Missing measured slot floors.")
                metadata["floor_models"] = len(parts)
                holes = run("hole table", [ui, "-IB", tests_dir/"public_hole_table.py",
                                          plates[1], plates[0], folder], tmp)
                require("PASS offscreen hole table" in holes, "Missing bore and datum checks.")
                camera = run("opening cameras", [ui, "-IB", tests_dir/"public_opening_camera.py",
                                                 plates[1], library, folder], tmp)
                require("PASS Openings presets" in camera, "Missing opening camera checks.")
                follow = run("follow opening", [ui, "-IB", tests_dir/"public_opening_navigation.py",
                                                plates[1], plates[0], folder, library], tmp)
                require(follow.count("PASS offscreen exact opening continuity") == 2,
                        "Missing selection transfer checks.")
                profiles = run("CAM profiles", [ui, "-IB", tests_dir/"public_cam_profiles.py",
                                               folder, library], tmp)
                require("PASS CAM compound scope" in profiles, "Missing local segment checks.")
                bores = run("counterbores", [ui, "-IB", tests_dir/"public_counterbores.py",
                                             folder, library], tmp)
                require("PASS public counterbores" in bores, "Missing counterbore checks.")
                bore_view = run("counterbore view", [ui, "-IB", tests_dir/"public_counterbore_view.py",
                                                    folder, library], tmp)
                require(all(f"PASS offscreen counterbore {size}" in bore_view for size in (1024, 1440)),
                        "Missing compound counterbore evidence.")
                if args.rev:
                    stepped = run("stepped profiles", [ui, "-IB", tests_dir/"public_stepped_profiles.py",
                                                        folder, args.rev.absolute(), library], tmp)
                    require("PASS platform exact profiles" in stepped and
                            "PASS bottom directed counterbore" in stepped and
                            "PASS pinned side openings" in stepped, "Missing stepped profile checks.")
                    plane_inputs = [plates[1], plates[0], folder, args.rev.absolute()]
                    extras = ["--extra", args.workbench.absolute()] if args.workbench else []
                    planes = run("analytic planes", [ui, "-IB", tests_dir/"public_plane_measure.py",
                                                     *plane_inputs, *extras], tmp)
                    require("PASS analytical plane checks" in planes, "Missing analytical plane checks.")
                    inspector = run("plane inspector", [ui, "-IB", tests_dir/"public_plane_panel.py",
                                                         *plane_inputs, library, *extras], tmp)
                    require(all("PASS offscreen plane inspector "+str(size) in inspector for size in (1024,1440)),
                            "Missing plane inspector checks.")
                    offsets = run("opening offsets", [ui, "-IB", tests_dir/"public_opening_offsets.py",
                                                       *plane_inputs, *extras], tmp)
                    require("PASS signed opening offsets" in offsets, "Missing entry projection checks.")
                    entries = run("opening offset panel", [ui, "-IB", tests_dir/"public_offset_panel.py",
                                                            *plane_inputs, library, *extras], tmp)
                    require(all("PASS offscreen opening offsets "+str(size) in entries for size in (1024, 1440)),
                            "Missing opening offset panel checks.")
                    paired_offsets = run("paired offsets", [ui, "-IB", tests_dir/"public_paired_offsets.py",
                                                             *plane_inputs, *extras], tmp)
                    require("PASS paired opening offsets" in paired_offsets, "Missing two-datum checks.")
                    paired_panel = run("paired offset panel", [ui, "-IB", tests_dir/"public_paired_offset_panel.py",
                                                                *plane_inputs, library, *extras], tmp)
                    require(all("PASS offscreen paired opening offsets "+str(size) in paired_panel
                                for size in (1024, 1440)), "Missing two-datum panel checks.")
                    slot_edit_args = [plates[1], plates[0], args.rev.absolute(),
                                      folder/"MAGNETIC_PLATFORM.STEP", library]
                    run("slot extension", [ui, "-IB", tests_dir/"public_plate_slots.py", *slot_edit_args], tmp)
                    edit_view = run("slot editing", [ui, "-IB", tests_dir/"public_plate_slots_native.py",
                                                      plates[1], library], tmp)
                    require(all(f"PASS offscreen plate slots {size}" in edit_view for size in (1024, 1440)),
                            "Missing verified slot editing checks.")
                    project = run("slot projects", [ui, "-IB", tests_dir/"public_plate_replay.py",
                                                    plates[1], plates[0], library, "--rev", args.rev.absolute()], tmp)
                    require("PASS public Plate replay (Qt-free)" in project, "Missing plate replay checks.")
                    # Includes two cold processes with independent 150 s limits.
                    replay = run("plate replay", [ui, "-IB", tests_dir/"public_plate_replay_native.py",
                                                  plates[1], library], tmp, timeout=480)
                    require(all(f"PASS offscreen plate replay {size}" in replay for size in (1024, 1440)),
                            "Missing plate project desktop checks.")
                    slots = run("slot coordinates", [ui, "-IB", tests_dir/"public_slot_coordinates.py",
                                                     *plane_inputs, *extras], tmp)
                    require("PASS slot coordinates" in slots, "Missing slot and datum checks.")
                    slot_table = run("slot table", [ui, "-IB", tests_dir/"public_slot_table.py",
                                                    *plane_inputs, library, *extras], tmp)
                    require(all(f"PASS offscreen {label} {size}" in slot_table
                                for size in (1024, 1440) for label in ("slot table", "slot coordinates from CAM")),
                            "Missing slot table or bidirectional CAM transfer checks.")
                    summary = run("Design slots", [ui, "-IB", tests_dir/"public_design_slots.py",
                                                   *plane_inputs, library], tmp)
                    require(all(f"PASS offscreen Design slots {size}" in summary for size in (1024, 1440)),
                            "Missing Design slot summary interactions.")
                if args.fixtures:
                    fixtures=args.fixtures.absolute()
                    run("cutter evidence", [ui,"-IB",tests_dir/"public_cutter_panel.py",
                                           plates[0],library,fixtures],tmp)
                    for stage in ("public_pockets","public_pocket_view"):
                        run(stage,[ui,"-IB",tests_dir/(stage+".py"),folder,library],tmp)
                    delta = run("library comparison", [ui, "-IB", tests_dir/"public_delta.py",
                                plates[0], fixtures, library, "--recesses", folder], tmp)
                    require("PASS library comparison" in delta, "Missing library comparison proof.")
                    pockets = run("pocket comparison", [ui, "-IB", tests_dir/"public_pocket_comparison.py",
                                                         folder, fixtures, library], tmp)
                    require("PASS CAM pocket comparison" in pockets, "Missing pocket comparison checks.")
                    options = run("pocket options", [ui, "-IB", tests_dir/"public_pocket_options.py",
                                                     folder, fixtures, library], tmp)
                    require("PASS CAM pocket options" in options, "Missing pocket containment checks.")
                    dimensions = run("pocket dimensions", [ui, "-IB", tests_dir/"public_pocket_dimensions.py",
                                                            folder, fixtures, library], tmp)
                    require("PASS CAM pocket dimensions" in dimensions, "Missing pocket readout checks.")
                    if args.rev:
                        slot_inputs = [*plates, args.rev.absolute(), library, fixtures]
                        swept = run("offset slot sweep", [ui, "-IB", tests_dir/"public_offset_slot_sweep.py",
                                                           *slot_inputs, "--blind-plate",
                                                           folder/"MAGNETIC_PLATFORM.STEP"], tmp)
                        require("PASS CAM offset slot sweep" in swept, "Missing nominal slot sweep checks.")
                        slot_views = run("offset slot view", [ui, "-IB", tests_dir/"public_offset_slot_view.py",
                                                               *slot_inputs], tmp)
                        require(all(f"PASS offscreen CAM offset slot view {size}" in slot_views
                                    for size in (1024, 1440)), "Missing offset slot view checks.")
                        usage = run("cutter usage", [ui, "-IB", tests_dir/"public_cutter_usage.py",
                                                    plates[1], args.rev.absolute(), folder, fixtures, library], tmp)
                        require("PASS CAM cutter usage" in usage, "Missing cutter grouping checks.")
                    if args.workbench:
                        outcomes = run("CAM outcomes", [ui, "-IB", tests_dir/"public_review_status.py",
                                                        folder, fixtures, library], tmp)
                        require("PASS CAM outcome labels" in outcomes, "Missing CAM status checks.")
                        if args.rev:
                            multiple = run("library set", [ui, "-IB", tests_dir/"public_library_set.py",
                                            *plates, library, "--rev", args.rev.absolute(), "--fixtures", fixtures,
                                            "--recesses", folder], tmp)
                            require("PASS multi-library comparison" in multiple, "Missing comparison set checks.")
                    jaw=fixtures/"straight-jaw.step"
                    run("shared geometry",[ui,"-IB",tests_dir/"public_fixture_view.py",plates[0],jaw],tmp)
                    display=run("fixture workflow",[ui,"-IB",tests_dir/"public_fixture_workflow.py",
                                fixtures,folder,library],tmp,visible=args.native)
                    require("PASS pocket volume, fixture solids" in display,"Incomplete fixture session.")
                    checked=run("fixture launch",[*launcher,"--fusion-library",library/libraries[2],
                                "--fixture",jaw,"--smoke",fixtures/"Voltavox.step"],tmp,visible=args.native)
                    require("part separated 2.250000 mm" in checked
                            and "pocket overlap 10362.885023 mm3" in checked
                            and "PASS pocket partial 148399.966245 removed" in checked,
                            "Missing independent part and removal-volume evidence.")
                    metadata["fixture_workflow"]=True
                    if args.spindle:
                        spindle=args.spindle.absolute()
                        reader=env["QCAM_READER_PYTHON"]
                        bearing=["--bearing",args.bearing.absolute()] if args.bearing else []
                        archive_args = ["--archive",args.spindle_archive.absolute()] if args.spindle_archive else []
                        wheel = ["--wheel",args.wheel.absolute()] if args.wheel else []
                        run("spindle frames",[reader,"-IB",tests_dir/"real_spindle.py",spindle,*wheel],tmp)
                        if args.wheel:
                            require(args.wheel.name == "3624-0014-0096.STEP", "Use the original wheel name.")
                            browser = run("wheel review", [ui, "-IB", tests_dir/"public_assemblies.py",
                                                          args.wheel.absolute().parent, tmp/"wheel review",
                                                          "--only", args.wheel.stem], tmp, timeout=480)
                            require("PASS cold wheel" in browser, "Missing cold wheel browser check.")
                        if args.spindle_archive:
                            run("spindle ZIP",[ui,"-IB",tests_dir/"public_spindle_archive.py",
                                               args.spindle_archive.absolute()],tmp)
                        run("automatic terminal study",[ui,"-IB",tests_dir/"public_study_report.py",
                                                         fixtures,library,"--dimensions",*plates,folder],tmp)
                        run("terminal motion",[ui,"-IB",tests_dir/"public_spindle_cli.py",
                                                fixtures,library,spindle,*archive_args],tmp)
                        run("Fusion holders",[ui,"-IB",tests_dir/"real_holder.py",library],tmp)
                        run("continuous translation",[reader,"-IB",tests_dir/"real_sweep.py",
                                                      fixtures,*bearing],tmp)
                        run("motion setup", [ui,"-IB",tests_dir/"public_motion_record.py",
                                             fixtures,library,spindle,*archive_args],tmp)
                        run("motion library change", [ui,"-IB",tests_dir/"public_motion_library.py",
                                                      fixtures,library,spindle,"--plate",plates[0]],tmp)
                        display=run("motion workflow",[ui,"-IB",tests_dir/"public_motion.py",
                                    fixtures,library,spindle,*archive_args],tmp,visible=args.native)
                        require("PASS assembly grouping, cancel, apply and changed selection" in display
                                and "PASS translation, spindle-only interference" in display,
                                "Missing translation evidence.")
                        result=run("motion launch",[*launcher,"--smoke","--fixture",jaw,
                                   "--fusion-library",library/"Langmuir.json","--spindle",spindle,
                                   fixtures/"Voltavox.step"],tmp,visible=args.native)
                        require("PASS motion holder-fixture overlap 0.5" in result
                                and "PASS motion spindle-part separated" in result,
                                "Missing independent moving holder and spindle evidence.")
                        metadata["motion_workflow"]=True
                        review=run("translation review",[ui,"-IB",tests_dir/"public_translation_review.py",
                                                        fixtures,library,spindle],tmp)
                        require("Translation review verified on original inputs." in review,
                                "Missing setup review evidence.")
        captures=views or tmp/"views"
        review=run("public parts", [ui,"-IB",copy/"tests/public_review.py",args.step.absolute(),
                   "--second",args.second.absolute(),"--views",captures],tmp,visible=args.native)
        tests=re.search(r"^PASS (\d+) real-file tests",review,re.M)
        require(tests,"Missing test receipt.")
        metadata["real_file_checks"]=int(tests[1])
        moved=tmp/"Moved review.qbrief"
        data=(captures/"Review.qbrief").read_bytes()
        moved.write_bytes(data)
        digest=metadata["review_sha256"]=hashlib.sha256(data).hexdigest()
        env["QCAM_CHECK_RECEIPT"]=str(moved)
        result=run("reopen moved review",[*launcher,"--smoke",moved],tmp,visible=args.native)
        require(f"PASS inspection {digest} opened" in result and "step:"+originals["STEP"] in result,
                "Wrong STEP or pinned revision on cold reopen.")
        platform=re.search(r"PASS (\w+) visible main window",result)
        require(platform and (not args.native or platform[1] not in ("offscreen","minimal")),
                "No verified window on the requested platform.")
        metadata["platform"]=platform[1]
        for name,signature in (("window_check","PASS navigation"),("input_restart","PASS interrupted input switches"),
                               ("forced_exit","PASS ten processes"),
                               ("multiple_reviews","PASS three cold processes")):
            output=run(name,[ui,"-IB",copy/"tests"/(name+".py")],tmp,visible=args.native)
            require(signature in output, "Missing evidence for "+name)
            print(output.strip(),flush=True)
        require(fingerprints()==originals,"A supplied source changed during the checks.")
    metadata["elapsed_seconds"] = round(perf_counter() - start, 3)
    print("PASS", metadata["platform"], metadata["elapsed_seconds"], "seconds locally")
    if target:
        with target.open("x", encoding="utf-8") as file:
            json.dump(metadata, file, indent=2, sort_keys=True)
            file.write("\n")


if __name__ == "__main__":
    os.umask(0o077)
    main()
