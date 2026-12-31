"""Start the isolated, local Create Mill design-review workspace."""
import argparse
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
BUILD = "N51-workflow.1"
PACKAGES = ("qcam_core","qcam_geometry","qcam_native")


def runtime_files():
    """Account for every importable source before adding this tree to sys.path."""
    sources = [ROOT / name for name in ("launch.py", "requirements.txt", "requirements-reader.txt")]
    if any(p.is_symlink() or not p.is_file() for p in sources):
        raise SystemExit("Missing or linked runtime input. Restore the verified source.")
    for base in PACKAGES:
        directory = ROOT/base
        if directory.is_symlink() or not directory.is_dir():
            raise SystemExit("Missing or linked application package. Restore a clean checkout.")
        for p in directory.rglob("*"):
            if p.is_symlink():
                raise SystemExit("Application links are not supported.")
            if p.is_dir() or "__pycache__" in p.parts or p.name==".DS_Store":
                continue
            if not p.is_file() or p.suffix!=".py":
                raise SystemExit("Unexpected application resource. Restore a clean checkout.")
            sources.append(p)
    return {p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(sources)}


def verify():
    if not sys.flags.isolated or not sys.dont_write_bytecode or sys.version_info<(3,10):
        raise SystemExit("Launch with Python 3.10+ using -I -B launch.py.")
    sys.dont_write_bytecode=True
    path=ROOT/"resources.json"
    if path.is_symlink() or not path.is_file() or (ROOT/"launch.py").is_symlink():
        raise SystemExit("Application source or manifest missing. Restore a clean checkout.")
    try:
        expected=json.loads(path.read_bytes())
        actual=runtime_files()
    except (OSError,ValueError,RecursionError):
        raise SystemExit("Cannot read application files. Restore a clean checkout.") from None
    if expected!={"build":BUILD,"files":actual}:
        raise SystemExit("Application source differs from its manifest. Restore a verified copy.")
    print(BUILD,sys.version.split()[0],len(actual),"runtime files verified",flush=True)


def pins():
    """The two sealed requirements files are the single source of version pins."""
    required = {}
    for name, keys in (("requirements.txt", {"PySide6-Essentials", "shiboken6"}),
                       ("requirements-reader.txt", {"cadquery-ocp"})):
        found = set()
        for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            package, _, version = line.strip().partition("==")
            if (package not in keys or package in found
                    or not all(v.isascii() and v.isdigit() for v in version.split("."))):
                raise SystemExit("Expected exact dependency versions in " + name)
            found.add(package)
            required[package] = version
        if found != keys:
            raise SystemExit("Incomplete dependency list in " + name)
    return required


def gui_check(required):
    for name in ("PySide6-Essentials", "shiboken6"):
        try:
            if metadata.version(name) == required[name]:
                continue
        except metadata.PackageNotFoundError:
            pass
        raise SystemExit(f"Use the GUI Python with {name}=={required[name]} from requirements.txt.")


class ReaderError(ValueError):
    """An actionable, path-free reason for keeping geometry offline."""


def reader_check(path, *, full):
    if not path or not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        raise ReaderError("The reader Python path is missing or unavailable.")
    required = pins()["cadquery-ocp"]
    # Keep regular launches light. The explicit check also loads the compiled bindings.
    code = ("from importlib.metadata import version; import json,sys; "
            "v=version('cadquery-ocp'); ")
    if full:
        code += ("import OCP; from OCP.STEPControl import STEPControl_Reader, STEPControl_Writer; "
                 "from OCP.STEPCAFControl import STEPCAFControl_Reader; "
                 "from OCP.STEPConstruct import STEPConstruct_ExternRefs; "
                 "from OCP.BRepCheck import BRepCheck_Analyzer; ")
    code += "print(json.dumps([sys.version.split()[0],v]))"
    try:
        result = subprocess.run([str(path), "-I", "-B", "-c", code], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=30 if full else 6, check=True, text=True)
        python, package = json.loads(result.stdout)
        if package != required or not isinstance(python, str) or not all(
                v.isascii() and v.isdigit() for v in python.split(".")):
            raise ValueError
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, RecursionError):
        raise ReaderError(f"The reader needs cadquery-ocp {required} and its native libraries.") from None
    return python, package


def probe(path):
    try:
        python, package = reader_check(path, full=True)
    except ReaderError as exc:
        raise SystemExit(f"{exc} Set QCAM_READER_PYTHON to the absolute path of the trusted reader Python.") from None
    print("Reader Python", python, "cadquery-ocp", package, flush=True)


def smoke(app,window,requested,document,fixture=None,spindle=None):
    """Test the same document path and rendering as a normal launch. Never save on exit."""
    deadline=time.monotonic()+110
    app.processEvents()
    while (window.job or window.desk.busy or window.simulation.fixture.busy or window.simulation.motion.busy) and time.monotonic()<deadline:
        app.processEvents()
        time.sleep(.01)
    app.processEvents()
    try:
        restored_draft=window.doc and window.origin_label=="Recovery draft"
        if (not requested or window.job or window.desk.busy
                or (window.alert.isVisible() and not restored_draft)):
            window.cancel()
            window.desk.part_requests.cancel()
            raise SystemExit("Requested file did not open. Check the file type and local reader.")
        if not document:
            if not window.home_open.isVisible():
                raise SystemExit("Open file is unavailable.")
            print("PASS file intake",flush=True)
        if fixture:
            sim = window.simulation
            pair = sim.fixture
            if (not pair.body or not (sim.motion.view if spindle else pair.view).isVisible() or pair.busy or not pair.results
                    or pair.body.key != "step:"+hashlib.sha256(fixture.read_bytes()).hexdigest()):
                raise SystemExit("Fixture did not open.")
            for key, result in sorted(pair.results.items()):
                if result.kind == "unassessed":
                    raise SystemExit("Fixture check incomplete.")
                measure = (f"{result.shared_mm3:.6f} mm3" if result.kind=="overlap" else
                           f"{result.gap_mm:.6f} mm" if result.kind=="separated" else "near contact")
                print("PASS fixture",pair.body.key,"pocket" if key else "part",result.kind,
                      measure,flush=True)
            if spindle:
                m = sim.motion
                if (not m.data or not m.view.isVisible() or m.busy or not m.spindle
                        or (m.spindle.archive or m.spindle.digest) != hashlib.sha256(spindle.read_bytes()).hexdigest()):
                    raise SystemExit("Spindle translation incomplete.")
                for pair_name,r in m.data["results"].items():
                    if r["status"]=="unassessed":
                        raise SystemExit("Motion result unavailable.")
                    print("PASS motion",pair_name,r["status"],r["fraction"],flush=True)
        if document:
            if window.doc:
                print("PASS model",window.doc.primary.key,window.doc.selection,window.doc.units,flush=True)
                if (window.simulation.library and not window.doc.components
                        and document.suffix.lower() in (".step",".stp") and not window.simulation.active):
                    raise SystemExit("No automatic simulation page for this solid.")
                if window.simulation.active:
                    study=window.simulation.study
                    if not study or study.source_key!=window.doc.primary.key or not window.simulation.scenes.currentWidget().isVisible():
                        raise SystemExit("Automatic simulation failed to bind the model.")
                    print("PASS simulation",study.library.sha256,study.simulated,"of",len(study.choices),
                          "openings",len(study.library.rows),"records",flush=True)
                    sim=window.simulation
                    if sim.stock.available:
                        if not fixture and not sim.stock_view.isVisible():
                            raise SystemExit("Automatic stock view unavailable.")
                        print("PASS virtual stock",f"{sim.stock.covered:.4f} removed",
                              f"{sim.stock.unresolved:.4f} unresolved mm3",flush=True)
                    else:
                        print("Local volumes only",sim.stock.reason,flush=True)
                    if sim.recess.indices:
                        if not fixture and (not sim.recess.isVisible() or sim.current() not in sim.recess.indices):
                            raise SystemExit("Missing blind feature cutaway.")
                        print("PASS measured floors",len(sim.recess.indices),
                              study.choices[sim.current()].hole.kind,flush=True)
                        for c in study.choices:
                            if c.pocket and c.disk:
                                print("PASS pocket", "partial" if c.partial else "full",
                                      f"{c.volume-c.residual:.6f} removed", f"{c.residual:.6f} left",flush=True)
                if window.doc.components:
                    from qcam_core import structure
                    if not window.brief_active or not window.brief.browser:
                        raise SystemExit("Assembly browser unavailable.")
                    print("PASS assembly",structure.summary(window.doc.components),
                          window.doc.primary.index.geometry_digest,flush=True)
                if window.doc.inspection and window.brief_active:
                    from qcam_core import review_brief
                    state=window.doc.inspection
                    if (window.tools.product.currentData(),window.tools.reference.currentData(),
                        window.tools.section.currentData(),window.tools.annotations.isChecked()) != (
                            state.product,state.reference,state.section,state.annotations):
                        raise SystemExit("Inspection selectors differ from this revision.")
                    data=review_brief.encode(window.doc,window.stock,window.pin)
                    print("PASS inspection",hashlib.sha256(data).hexdigest(),
                          "unconfirmed" if window.publication else "opened",flush=True)
            elif window.mode=="catalog" and window.catalog.stamp:
                print("PASS catalog",len(window.catalog.entries),"items",flush=True)
            elif window.mode=="review" and window.desk.reviewing_part:
                print("PASS restored review",window.desk.part_panel.review.index.source_key,flush=True)
            else:
                raise SystemExit("No document opened.")
        if not window.isVisible() or window.grab().isNull():
            raise SystemExit("No visible main window.")
        print("PASS",app.platformName(),"visible main window",flush=True)
        return 0
    finally:
        window.hide()


def start_mill(app,window,option,path,diagnostic):
    """Use the normal review dialog. Diagnostics never create or inspect local drafts."""
    from qcam_native.review_window import ReviewWindow
    from qcam_native.mill_examples import CASES
    dialog=ReviewWindow(window)
    dialog.setModal(True)
    dialog.show()
    m=dialog.mill
    ok=True
    if path:
        if path.suffix==".millreview":
            ok=m.files.open_path(path.absolute())
        else:
            ok=m.editor.open_path(path.absolute())
            if ok:
                m.request()
    elif option=="machines":
        m.show_machines()
        ok=bool(m.machines.local)
    elif option=="holding":
        m.show_fixture()
    elif option in ("vmc","router"):
        ok=m.show_models(option)
    elif option in ("relief","cycles","record","stock","coverage","passes","corners"):
        name={"relief":"Bear relief","cycles":"G17 · G98 cycle","record":"Door latch cam",
              "stock":"Rotating squares","coverage":"Rotating squares","passes":"Compensated paths",
              "corners":"Inside corners"}[option]
        ok=m.examples.open(next(c for c in CASES if c.title==name),coverage=option=="coverage",
                           passes=option=="passes")
    if not diagnostic:
        window.run_review_window(dialog)
        return
    limit=time.monotonic()+60
    while ok and (m.job or m.holding.job) and time.monotonic()<limit:
        app.processEvents()
        time.sleep(.01)
    app.processEvents()
    try:
        if not ok or m.job or not dialog.isVisible() or dialog.grab().isNull():
            raise SystemExit("The requested mill view is unavailable.")
        if option in ("vmc","router"):
            if not m.rigs.isVisible() or not m.rigs.model or m.rigs.model.key!=option:
                raise SystemExit("The requested model is unavailable.")
            print("PASS mill model",option,m.rigs.counts.text(),flush=True)
        elif option=="holding":
            if not m.holding.isVisible() or not m.holding.state or m.holding.job:
                raise SystemExit("The requested fixture was not measured.")
            print("PASS mill fixture",len(m.holding.state.solids),"solids",
                  len(m.holding.state.pairs),"pairs",flush=True)
        elif option=="machines":
            if not m.machines.isVisible() or not m.machines.definition:
                raise SystemExit("Machine reference unavailable.")
            print("PASS mill definitions",len(m.machines.local),"index",len(m.machines.rows),flush=True)
        elif option=="passes":
            if (not m._current(m.study) or not m.passes.isVisible() or not m.player.ref_mode
                    or len(m.passes.groups)!=25 or m.passes.index!=2 or m.player.index!=2):
                raise SystemExit("The published pass comparison is unavailable.")
            print("PASS mill passes",len(m.passes.groups),"groups",len(m.player.events),"motions",flush=True)
        elif option=="corners":
            if (not m._current(m.study) or not m.player.landmarks.isVisible()
                    or not m.player.ref_mode or m.player.landmarks.target.count()!=6
                    or not m.player.landmarks.partner.isEnabled()):
                raise SystemExit("Paired contours are unavailable.")
            print("PASS mill corners",len(m.player.events),"motions in record",flush=True)
        elif option=="record":
            bar=m.player.landmarks
            if (not m._current(m.study) or not bar.isVisible() or not m.player.ref_mode
                    or bar.target.count()!=14 or not bar.isolate.isChecked()
                    or len(m.player.view.plot.segments)!=46 or m.player.index!=158):
                raise SystemExit("Published cam levels are unavailable.")
            print("PASS mill review",m.study.key,"record path",m.player.index+1,"isolated level",flush=True)
        elif option=="editor" and not path:
            if not m.editor.isVisible():
                raise SystemExit("Program editor unavailable.")
            print("PASS mill editor",flush=True)
        else:
            if (not m._current(m.study) or not m.player.isVisible()
                    or option in ("relief","stock") and not m.player.view.surface
                    or option=="coverage" and (not m.player.view.surface or
                                               m.player.view.surface.mode!="coverage")):
                raise SystemExit("Mill study did not reach the selected view.")
            print("PASS mill review",m.study.key,m.player.mode.currentData(),
                  m.player.display.currentData(),m.player.index+1,flush=True)
        return 0
    finally:
        m.cancel()
        m.holding.cancel()
        dialog.hide()
        dialog.deleteLater()
        window.hide()


def run():
    os.umask(0o077)
    parser=argparse.ArgumentParser(description="Create Mill offline design review")
    parser.add_argument("--spindle",type=Path,help="Check a virtual translation with an upright single-solid STEP")
    parser.add_argument("--fixture",type=Path,help="Compare a local fixture STEP at aligned bounds centers")
    parser.add_argument("--fusion-library",type=Path,help="Use a local Fusion library for automatic simulation")
    parser.add_argument("--mill-library",type=Path,help="External directory of original public mill examples")
    parser.add_argument("--reader-python",type=Path,
        default=os.environ.get("QCAM_READER_PYTHON"),help="Absolute path to the trusted CAD Python")
    group=parser.add_mutually_exclusive_group()
    group.add_argument("--check",action="store_true",help="Verify application, Qt and reader imports")
    group.add_argument("--mill",choices=("editor","machines","holding","vmc","router","relief","stock","coverage","cycles","record","passes","corners"),
                       help="Open a local Virtual Mill view")
    group.add_argument("--mill-file",type=Path,help="Assess a local program or reopen a mill review")
    group.add_argument("path",nargs="?",type=Path,help="Open a local document")
    parser.add_argument("--smoke",action="store_true",help="Render the requested window once, then close")
    args=parser.parse_args()
    if args.mill and args.mill!="editor" and not args.mill_library:
        parser.error("Example and machine views require --mill-library.")
    if args.spindle and not args.fixture:
        parser.error("--spindle needs --fixture")
    if args.fixture and not (args.path and args.path.suffix.lower() in (".step",".stp") and args.fusion_library):
        parser.error("--fixture needs a part STEP and --fusion-library")
    if args.smoke and args.check:
        parser.error("--smoke is for a window or document")
    verify()
    gui_check(pins())
    sys.path.insert(0,str(ROOT))
    try:
        from qcam_native.qt_compat import QtCore,QtWidgets,event_loop
        from qcam_native.workspace import MainWindow
        from qcam_native.recovery import Recovery
    except (ImportError, OSError):
        raise SystemExit("Qt 6 unavailable. Check the GUI Python and requirements.txt.") from None
    print("Qt",QtCore.qVersion(),flush=True)
    reader=args.reader_python
    if args.check:
        probe(reader)
        return 0
    issue = None
    try:
        reader_check(reader, full=False)
    except ReaderError as exc:
        issue = str(exc)
        reader = None
        inventory = args.path and args.path.suffix.lower() == ".qcatalog"
        if args.smoke and not inventory:
            raise SystemExit(issue + " Set QCAM_READER_PYTHON and run --check.") from None
    app=QtWidgets.QApplication([str(ROOT/'launch.py')])
    # Keep the existing QStandardPaths recovery location across the rename.
    app.setApplicationName("QCAM")
    app.setApplicationDisplayName("Create Mill")
    # Diagnostics and tests never open the signed-in user's recovery folder.
    recovery = None if args.smoke else Recovery.local()
    window=MainWindow(reader_python=reader,reader_issue=issue,recovery=recovery)
    window.mill_library=args.mill_library.absolute() if args.mill_library else None
    if not args.fusion_library and not args.smoke and reader:
        window.simulation.restore_startup()
    if args.fusion_library and not window.simulation.connect_file(args.fusion_library.absolute()):
        if args.smoke:
            raise SystemExit("Fusion library rejected.")
    requested=True
    resumed=window.resume_interrupted(requested=bool(args.path or args.mill or args.mill_file))
    if not resumed and args.path:
        requested=window.open_path(args.path,preview=not args.smoke or args.path.is_file())
        if requested and args.fixture:
            window.simulation.pending_fixture = (window.ticket, args.fixture.absolute(),
                                                 args.spindle.absolute() if args.spindle else None)
    if not requested and not window.alert.text():
        window.message("Unable to open the requested document. Choose a valid local file.")
    window.show()
    if not resumed and (args.mill or args.mill_file):
        status=start_mill(app,window,args.mill,args.mill_file,args.smoke)
        if args.smoke:
            return status
    if args.smoke:
        return smoke(app,window,requested,args.path,args.fixture,args.spindle)
    return event_loop(app)


if __name__=="__main__":
    sys.exit(run())
