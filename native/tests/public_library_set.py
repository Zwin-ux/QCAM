"""Exercise one through eight Fusion exports against a fixed, public STEP study."""
import argparse
from contextlib import contextmanager
from dataclasses import FrozenInstanceError, replace
from hashlib import sha256
import math
import os
from pathlib import Path
import re
import runpy
from shutil import copyfile
import sys
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from time import monotonic
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from shiboken6 import isValid
from qcam_core import simulation as calculator
from qcam_core.cutter_library import load_cutters
from qcam_core.library_delta import MAX_ALTERNATIVES, compare, compare_many
from qcam_core.review_brief import encode
from qcam_core.setup_project import import_step
from qcam_core.simulation import excluded, simulate, simulate_against
from qcam_core.study_report import report
from qcam_core.tool_evidence import Gap, unresolved_gap
from qcam_native.cutter_panel import CutterDialog
from qcam_native.feature_browser import FeatureBrowser
from qcam_native import library_delta as comparison_ui
from qcam_native.library_delta import Comparison, ComparisonProgress, LibraryOverview, compare_libraries
from qcam_native.navigation import CommandDialog
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
from qcam_native.recovery import DraftShelf
from qcam_native.simulation import STEPS, title
from qcam_native.workspace import MainWindow
from tests.public_cutters import FILES
from tests.public_delta import PLATE
from tests.public_floors import click, wait
from tests.public_pockets import MODEL as SENSOR_BOX, SHA as SENSOR_BOX_SHA
from tests.public_rev import REV
from tests.public_simulation import CANDIDATES
from tests.public_spindle_cli import PART
from tests.public_stock import PLATES

A, CARBIDE, CATALYST, DENHAC, LANGMUIR = (
    "Copenhagen.tools", "Carbide3D.json", "Catalyst.json", "Denhac.json", "Langmuir.json")
ALTERNATIVES = (CARBIDE, CATALYST, DENHAC, LANGMUIR)
NAMES = (A, *ALTERNATIVES)

# Independent full assignments on the long plate, short plate and REV, followed
# by the long plate's full assignments with holders and full assignments tied.
# These come from the manufacturer geometry and the original library records.
COVERAGE = {
    A: (69, 21, 1, 0, 64),
    CARBIDE: (64, 20, 13, 0, 0),
    CATALYST: (64, 20, 13, 0, 64),
    DENHAC: (69, 21, 13, 0, 64),
    LANGMUIR: (69, 21, 13, 69, 0),
}
LONG_LOSSES = set(range(1, 6))
HOLDER_LONG = "Langmuir ER20 Collet Holder"
CARBIDE_SMALL_GUID = "9d10e163-1314-4f35-b08c-a6a362916202"
COPENHAGEN_LARGE_GUID = "699bc08d-83eb-4dc0-ba26-b470cc2b6314"
DISPLAY_BOX_SHA = "0cbce7139089d4feb493b02a0f27a429514f3251af5969f166aed4c6ce705855"
REV_SLOTS = set(range(4, 14))
REV_MISSES = set(range(2, 14))
COP_WIDE_ROWS = (1, 3, 4, 8, 12)
WORKER_TIMEOUT = 20


def require_rejection(study, alternatives):
    try:
        compare_many(study, alternatives)
    except ValueError:
        return
    raise AssertionError("Accepted an invalid comparison set")


def source_counts(pair, side, full, partial, unresolved, unsupported):
    assert pair["counts"][side] == dict(full=full, partial=partial, unresolved=unresolved,
                                         unsupported=unsupported), pair["counts"]


def changes_to_full(pair, key):
    before, after = ("library", "against") if key == "gained_full" else ("against", "library")
    changed = {row["feature"] for row in pair["features"]
               if row[before]["status"] != "full" and row[after]["status"] == "full"}
    assert pair["counts"][key] == len(changed)
    return changed


def check_gap(study, index, kind, rows, difference, required, actual):
    gap = unresolved_gap(study, index)
    assert isinstance(gap, Gap), (study.source_key, index, gap)
    assert (gap.kind, gap.rows) == (kind, rows), gap
    assert math.isclose(gap.difference_mm, difference, abs_tol=1e-8), gap
    assert math.isclose(gap.required_mm, required, abs_tol=1e-8), gap
    assert math.isclose(gap.actual_mm, actual, abs_tol=1e-8), gap
    reversed_library = replace(study.library, rows=study.library.rows[::-1])
    assert unresolved_gap(replace(study, library=reversed_library), index) == gap
    return gap


def require_error(kind, invoke):
    try:
        invoke()
    except kind:
        return
    raise AssertionError(f"Expected {kind.__name__}")


def check_ranked_studies(body, ordinary):
    reference = ordinary[A]
    scans = AssertionError("Ranking a comparison recognized geometry again")
    with patch.object(calculator, "scan_openings", side_effect=scans), \
            patch.object(calculator, "scan_slots", side_effect=scans):
        for expected in ordinary.values():
            library = expected.library
            actual = simulate_against(body, reference, library, cancelled=lambda: False)
            assert actual is not reference and actual.library is library
            assert actual == expected, (body.key, library.name)
            assert tuple(c.hole.key for c in actual.choices) == tuple(c.hole.key for c in reference.choices)
            # Dataclass equality covers ordered rows and holder profiles. The
            # computed evidence independently covers status and local volumes.
            assert report(actual) == report(expected)
            assert compare(reference, actual) == compare(reference, expected)
            for first, second in zip(actual.choices, expected.choices, strict=True):
                assert first.pocket_residual == second.pocket_residual
                assert first.residual == second.residual
                assert tuple(excluded(first.hole, c) for c in library.rows) == tuple(
                    excluded(second.hole, c) for c in library.rows)


def check_ranking_cancellation(long_body, drawer_body, long, drawer):
    reference = long[A]
    library = long[CARBIDE].library
    with patch.object(calculator, "excluded", side_effect=AssertionError("Ranked after cancellation")):
        require_error(InterruptedError, lambda: simulate_against(
            long_body, reference, library, cancelled=lambda: True))
    require_error(ValueError, lambda: simulate_against(
        drawer_body, reference, library, cancelled=lambda: False))
    require_error(ValueError, lambda: simulate_against(
        long_body, replace(reference, geometry=drawer[A].geometry), library, cancelled=lambda: False))

    def stop_inside(name, body, reference, library, maximum):
        calls = []
        real = getattr(calculator, name)

        def ranked(*args):
            result = real(*args)
            calls.append(1)
            return result

        with patch.object(calculator, name, side_effect=ranked):
            require_error(InterruptedError, lambda: simulate_against(
                body, reference, library, cancelled=lambda: bool(calls)))
        assert 0 < len(calls) < maximum, (name, len(calls))

    stop_inside("excluded", long_body, reference, library, len(library.rows))
    pocket = drawer[A].choices[0]
    assert pocket.partial and pocket.preview_candidates >= 5
    stop_inside("_pocket_volume", drawer_body, drawer[LANGMUIR], drawer[A].library,
                pocket.preview_candidates)


def check_public_gaps(long, rev, cover, drawer, sensor_body, sensor, display):
    carbide = rev[CARBIDE]
    slot = carbide.choices[3].hole
    assert slot.kind == "Through slot" and math.isclose(slot.diameter, 3.2)
    reasons = {c.row: excluded(slot, c) for c in carbide.library.rows}
    assert reasons == {
        1: "Flute shorter than the opening",
        2: "Only flat end mills are modeled.",
        3: "Only flat end mills are modeled.",
        4: "Only flat end mills are modeled.",
        5: "",
        6: "Only flat end mills are modeled.",
        7: "Wider than the opening",
        8: "Only flat end mills are modeled.",
        9: "Narrower than half the slot width",
        10: "Only flat end mills are modeled.",
    }
    for number in sorted(REV_MISSES):
        gap = check_gap(rev[A], number - 1, "too_wide", COP_WIDE_ROWS, .8, 3.2, 4.)
        assert unresolved_gap(carbide, number - 1) is None
        if number in REV_SLOTS:
            assert math.isclose(carbide.choices[number - 1].slot_offset_mm, .0125)
    try:
        gap.difference_mm = 0
    except FrozenInstanceError:
        pass
    else:
        raise AssertionError("Selected cutter gap is mutable")

    for number in range(1, 6):
        check_gap(long[CARBIDE], number - 1, "core", (7,), .65, 7., 6.35)
    for number in range(30, 70):
        assert unresolved_gap(long[CARBIDE], number - 1) is None
    assert math.isclose(display.choices[1].hole.depth, 7.75)
    check_gap(display, 1, "too_wide", (1, 3, 4, 8, 12), .5, 3.5, 4.)

    # Use untouched rows from the same pinned library and real sensor-box bore.
    # Row 1 fails both diameter and reach. Row 9 fits the diameter range but
    # falls short axially. Row 5 gives a closer number in another dimension.
    def rows(*numbers):
        selected = tuple(c for c in sensor.library.rows if c.row in numbers)
        return simulate(sensor_body, replace(sensor.library, rows=selected))

    assert math.isclose(sensor.choices[1].hole.diameter, 2.8)
    assert math.isclose(sensor.choices[1].hole.depth, 11.6)
    assert unresolved_gap(rows(1), 1) is None
    check_gap(rows(9), 1, "short_flute", (9,), 5.25, 11.6, 6.35)
    check_gap(rows(5), 1, "too_wide", (5,), .375, 2.8, 3.175)
    assert unresolved_gap(rows(5, 9), 1) is None
    assert unresolved_gap(sensor, 1) is None

    for study, index in ((carbide, 1), (sensor, 0), (drawer, 0), (cover, 2),
                         (display, 0), *((display, i) for i in range(2, 7))):
        assert unresolved_gap(study, index) is None
    for invalid_index in (-1, len(carbide.choices), True, 3.0):
        assert unresolved_gap(carbide, invalid_index) is None
    partial = sensor.choices[0]
    assert partial.partial and partial.tool is None and partial.preview.row == 9
    assert math.isclose(partial.pocket_residual.depth_mm3, 51.328125)
    assert math.isclose(partial.pocket_residual.corners_mm3, 3.43427151457377)


def compare_public_models(paths, bodies):
    libraries = {name: load_cutters(paths[name]) for name in NAMES}
    assert MAX_ALTERNATIVES == 8
    parts = []
    for case, (body, total) in enumerate(zip(bodies[:3], (69, 21, 13), strict=True)):
        studies = {name: simulate(body, libraries[name]) for name in NAMES}
        check_ranked_studies(body, studies)
        parts.append(studies)
        active = studies[A]
        alternatives = tuple(studies[name] for name in ALTERNATIVES)
        pairs = compare_many(active, alternatives)
        assert isinstance(pairs, tuple)
        assert pairs == tuple(compare(active, other) for other in alternatives)
        for pair, name in zip(pairs, ALTERNATIVES, strict=True):
            full, known_full = COVERAGE[name][case], COVERAGE[A][case]
            assert pair["sources_sha256"] == dict(
                part=body.key[5:], geometry=body.index.geometry_digest,
                library=FILES[A][0], against=FILES[name][0])
            assert pair["unclassified_faces"] == 6 and pair["counts"]["total"] == total
            source_counts(pair, "library", known_full, 0, total - known_full, 0)
            source_counts(pair, "against", full, 0, total - full, 0)
            assert [r["feature"] for r in pair["features"]] == list(range(1, total + 1))
            if case == 0:
                for side, export in (("library", A), ("against", name)):
                    full_rows = [r[side] for r in pair["features"] if r[side]["status"] == "full"]
                    assert sum(r["holder_available"] for r in full_rows) == COVERAGE[export][3]
                    assert sum(r["ties"] > 1 for r in full_rows) == COVERAGE[export][4]
                if name == CARBIDE:
                    assert changes_to_full(pair, "lost_full") == LONG_LOSSES
                    assert not changes_to_full(pair, "gained_full")
                    assert pair["counts"]["changed"] == 69
                    for row in pair["features"]:
                        if row["feature"] in LONG_LOSSES:
                            assert row["against"]["reason"] and row["against"]["tool_guid"] is None
                            assert row["nominal_mm3"] == row["remaining_delta_mm3"] > 0
                        else:
                            assert row["against"]["row"] == CANDIDATES[CARBIDE][4][0]
                            assert row["against"]["tool_guid"] == CARBIDE_SMALL_GUID
                            assert "tool_guid" in row["changes"] and row["remaining_delta_mm3"] == 0
            if case == 2:
                assert changes_to_full(pair, "gained_full") == REV_MISSES
                for row in pair["features"]:
                    if row["feature"] in REV_SLOTS:
                        method = row["against"]["slot_sweep"]
                        assert method["mode"] == "offset"
                        assert math.isclose(method["center_offset_mm"], .0125)
                assert not changes_to_full(pair, "lost_full")

    long, short, rev = parts
    reverse, = compare_many(long[CARBIDE], (long[A],))
    assert changes_to_full(reverse, "gained_full") == LONG_LOSSES
    assert not changes_to_full(reverse, "lost_full")
    forward = compare(long[A], long[CARBIDE])
    assert all(first["remaining_delta_mm3"] == -second["remaining_delta_mm3"]
               for first, second in zip(forward["features"], reverse["features"], strict=True))
    holders, = compare_many(long[DENHAC], (long[LANGMUIR],))
    source_counts(holders, "library", 69, 0, 0, 0)
    source_counts(holders, "against", 69, 0, 0, 0)
    assert sum("holder_available" in row["changes"] for row in holders["features"]) == 69

    good = long[CARBIDE]
    bad_members = (
        short[CARBIDE],
        replace(good, geometry="invalid"),
        replace(good, other_faces=good.other_faces + 1),
        replace(good, choices=good.choices[:-1]),
        replace(good, choices=good.choices[::-1]),
    )
    for bad in bad_members:
        require_rejection(long[A], (good, bad))
    require_rejection(long[A], ())
    require_rejection(long[A], (good,) * 9)
    assert compare_many(long[A], (good,) * 8) == (forward,) * 8

    drawer, cover, display, sensor = bodies[3:]
    drawer_studies = {name: simulate(drawer, libraries[name]) for name in NAMES}
    check_ranked_studies(drawer, drawer_studies)
    check_ranking_cancellation(bodies[0], drawer, long, drawer_studies)
    drawer_order = (A, CARBIDE, CATALYST, DENHAC)
    drawer_pairs = compare_many(drawer_studies[LANGMUIR], tuple(drawer_studies[n] for n in drawer_order))
    for pair in drawer_pairs:
        source_counts(pair, "library", 0, 1, 0, 0)
        source_counts(pair, "against", 0, 1, 0, 0)
    partial, = drawer_pairs[0]["features"]
    assert partial["library"]["holder_available"] and not partial["against"]["holder_available"]
    assert partial["against"]["ties"] == 5
    residual = (4 - math.pi) * (2**2 - 3.175**2) * 15.5
    assert math.isclose(partial["remaining_delta_mm3"], residual)

    cover_studies = {name: simulate(cover, libraries[name]) for name in NAMES}
    check_ranked_studies(cover, cover_studies)
    cover_a, cover_b = cover_studies[CARBIDE], cover_studies[A]
    cover_pair, = compare_many(cover_a, (cover_b,))
    assert cover_pair["counts"]["total"] == 3
    segment, = [row for row in cover_pair["features"] if row["kind"] == "Bore segment"]
    assert segment["nominal_mm3"] is segment["remaining_delta_mm3"] is None
    for side in ("library", "against"):
        assert segment[side]["status"] == "unsupported" and segment[side]["remaining_mm3"] is None
        source_counts(cover_pair, side, 2, 0, 0, 1)
    assert not segment["changes"]
    sensor_studies = {name: simulate(sensor, libraries[name]) for name in NAMES}
    display_studies = {name: simulate(display, libraries[name]) for name in NAMES}
    check_ranked_studies(sensor, sensor_studies)
    check_ranked_studies(display, display_studies)
    check_public_gaps(long, rev, cover_a, drawer_studies[LANGMUIR], sensor,
                      sensor_studies[CARBIDE], display_studies[A])
    assert compare(long[A], long[CARBIDE]) == forward
    assert compare(cover_a, cover_b) == cover_pair


def modal_run(trigger, *steps, progress=None):
    """Drive actual nested Qt dialogs and surface assertions outside event callbacks."""
    owner = W.QApplication.activeModalWidget()
    previous = owner
    remaining = list(steps)
    errors = []
    timer = C.QTimer()
    timer.setInterval(25)
    deadline = monotonic() + WORKER_TIMEOUT + 5
    handled_progress = False

    def inspect():
        nonlocal previous, handled_progress, deadline
        dialog = W.QApplication.activeModalWidget()
        try:
            assert monotonic() < deadline, f"Modal check timed out with {type(dialog).__name__} active"
            if dialog is None or dialog is owner or dialog is previous or not dialog.isActiveWindow():
                return
            if isinstance(dialog, ComparisonProgress):
                if progress is not None and not handled_progress:
                    handled_progress = progress(dialog)
                return
            timer.stop()
            assert remaining, f"Unexpected modal {dialog.windowTitle()}"
            kind, check = remaining.pop(0)
            assert isinstance(dialog, kind), f"Expected {kind.__name__}, found {type(dialog).__name__}"
            previous = dialog
            if remaining:
                deadline = monotonic() + WORKER_TIMEOUT + 5
                timer.start()
            check(dialog)
            assert not isValid(dialog) or not dialog.isVisible(), f"Expected dismissal of {dialog.windowTitle()}"
            # The last interaction can contain several bounded measurements.
            # Do not charge that work to the wait for the next modal or owner.
            deadline = monotonic() + WORKER_TIMEOUT + 5
            timer.start()
        except Exception as error:
            timer.stop()
            errors.append(error)
            # Abort the whole expected result chain, including any newly opened
            # nested dialog. A progress reject only requests cancellation.
            for window in (W.QApplication.activeModalWidget(), dialog, previous):
                if window is not None and window is not owner and isValid(window) and window.isVisible():
                    window.reject()

    timer.timeout.connect(inspect)
    timer.start()
    try:
        trigger()
        C.QCoreApplication.sendPostedEvents()
    finally:
        timer.stop()
    if errors:
        raise errors[0]
    assert progress is None or handled_progress, "Missing scheduled progress interaction"
    assert not remaining, f"Missing dialogs {[kind.__name__ for kind, _ in remaining]}"


class ComparisonShows(C.QObject):
    def __init__(self):
        super().__init__()
        self.dialogs = []

    def eventFilter(self, widget, event):
        if event.type() == C.QEvent.Show and isinstance(widget, (ComparisonProgress, Comparison, LibraryOverview)):
            self.dialogs.append(type(widget))
        return False


class ProgressDelivery(C.QObject):
    def __init__(self, receive):
        super().__init__()
        self.receive = receive

    @C.Slot(int)
    def deliver(self, count):
        self.receive(count)


def escape_dialog(dialog):
    QTest.keyClick(dialog.focusWidget() or dialog, Qt.Key_Escape)
    assert not dialog.isVisible()


def filter_rows(pair, text):
    index = pair.filter.findText(text)
    assert index >= 0, text
    pair.filter.setCurrentIndex(index)
    return {item.index + 1 for item in pair.items if not item.isHidden()}


def close_button(dialog):
    buttons = [b for b in dialog.findChildren(W.QPushButton) if b.text() == "Close"]
    assert len(buttons) == 1
    return buttons[0]


def expect_common_count(dialog, count):
    text = " ".join(label.text() for label in dialog.findChildren(W.QLabel) if label.isVisible())
    assert re.search(rf"\b{count} unresolved in every library\b", text, re.I), text


class WorkerGate:
    def __init__(self):
        self.waiting = Event()
        self.release = Event()
        self.expired = Event()

    def hold(self):
        self.waiting.set()
        if not self.release.wait(WORKER_TIMEOUT):
            self.expired.set()
            raise InterruptedError("Public comparison test gate timed out")

    def when_running(self, value, interact):
        heartbeat = Event()
        scheduled = False

        def poll(dialog):
            nonlocal scheduled
            if not self.waiting.is_set() or dialog.progress.value() != value:
                return False
            if not scheduled:
                scheduled = True
                C.QTimer.singleShot(0, heartbeat.set)
                return False
            if not heartbeat.is_set():
                return False
            try:
                if interact(dialog) is False:
                    return False
            except Exception:
                self.release.set()
                raise
            self.release.set()
            return True

        return poll


class ComparisonCalls:
    def __init__(self):
        self.reads = []
        self.ranks = []
        self.comparisons = []
        self.cancelled = []

    def counts(self):
        return len(self.reads), len(self.ranks), len(self.comparisons)


@contextmanager
def observe_worker_completion():
    replies = []
    finished = Event()
    real = comparison_ui._load_alternatives

    def run(source, reference, paths, reply):
        replies.append(reply)
        try:
            return real(source, reference, paths, reply)
        finally:
            finished.set()

    with patch.object(comparison_ui, "_load_alternatives", side_effect=run):
        yield replies, finished


@contextmanager
def track_worker(*, read_gate=None, rank_gate=None, compare_gate=None):
    """Observe the real I/O and calculator calls without substituting outcomes."""
    trace = ComparisonCalls()
    gui = get_ident()
    threads = set()

    def record(items, item):
        thread = get_ident()
        assert thread != gui, "Comparison work ran on the GUI thread"
        threads.add(thread)
        items.append(item)

    def hold(gate, index):
        if gate is not None and index == gate[0]:
            gate[1].hold()

    def read(path):
        record(trace.reads, path)
        loaded = load_cutters(path)
        hold(read_gate, len(trace.reads))
        return loaded

    def rank(body, reference, library, *, cancelled):
        record(trace.ranks, (body, reference, library))
        hold(rank_gate, len(trace.ranks))
        if cancelled():
            trace.cancelled.append(library.sha256)
        return simulate_against(body, reference, library, cancelled=cancelled)

    def assess(reference, candidate):
        record(trace.comparisons, (reference, candidate))
        result = compare(reference, candidate)
        hold(compare_gate, len(trace.comparisons))
        return result

    try:
        with patch("qcam_native.library_delta.load_cutters", side_effect=read), \
                patch("qcam_native.library_delta.simulate_against", side_effect=rank), \
                patch("qcam_native.library_delta.compare", side_effect=assess):
            yield trace
        assert len(threads) <= 1, "One comparison request used multiple worker threads"
    finally:
        for gate in (read_gate, rank_gate, compare_gate):
            if gate is not None:
                gate[1].release.set()
                assert not gate[1].expired.is_set(), "Public comparison test gate timed out"


class WorkspaceCheck:
    def __init__(self, reader, paths, private, views):
        self.reader = reader
        self.paths = paths
        self.private = private
        self.views = views
        self.shelf = DraftShelf(private / "Drafts")
        self.shelf.root.mkdir(mode=0o700)
        self.app = W.QApplication([])
        assert self.app.platformName() == "offscreen"
        self.window = MainWindow(reader_python=reader, recovery=self.shelf.new())
        self.sim = self.window.simulation

    def capture(self, widget, name):
        assert widget.width() <= self.window.width() and widget.height() <= self.window.height()
        if self.views:
            pixmap = widget.grab()
            assert not pixmap.isNull()
            assert pixmap.save(str(self.views / f"{name}-{self.window.width()}.png"))

    def load(self, name, active=A):
        assert self.sim.connect_file(self.paths[active])
        assert self.window.open_path(self.paths[name], preview=True)
        wait(lambda: not self.window.job)
        assert self.sim.active and self.sim.source is self.window.doc.primary
        assert self.sim.study.library is self.sim.library

    def snapshot(self):
        w, sim = self.window, self.sim
        fixture, motion = sim.fixture, sim.motion
        assert not sim.timer.isActive() and not w.job and not w.publication
        files = tuple((p.relative_to(self.private), sha256(p.read_bytes()).hexdigest())
                      for p in sorted(self.shelf.root.rglob("*")) if p.is_file())
        return dict(
            study=id(sim.study), source=id(sim.source), library=id(sim.library),
            active_path=sim.library_path, active_digest=sha256(sim.library_path.read_bytes()).hexdigest(),
            camera=sim.stock_view.camera_pose(), openings_camera=sim.view.camera_pose(),
            scene=sim.scenes.currentIndex(),
            opening=sim.current(), slider=sim.slider.value(),
            inspector=(w.inspector_button.isChecked(), sim.panel.isVisible()),
            fixture=(id(fixture.body), getattr(fixture, "offset", None), fixture.index,
                     tuple(field.value() for field in fixture.axes)),
            motion=(id(motion.spindle), motion.axis.currentIndex(), motion.slider.value(),
                    tuple(field.value() for field in motion.offsets), motion.request, motion.selected),
            host=(w.mode, w.ticket), dirty=(w.dirty, w.draft),
            review=sha256(encode(w.review_document(), w.stock, w.pin)).hexdigest(),
            preference=sim.memory.record.read_bytes(), drafts=files,
        )

    def unchanged(self, before):
        assert W.QApplication.activeModalWidget() is None
        assert self.snapshot() == before

    def chooser(self, paths, trigger, *steps, prepare=None, called=True, progress=None, running=None):
        expected_dir = self.sim.library_path.parent

        def selected(parent, caption, directory, suffixes):
            assert parent is self.window and "fusion" in caption.casefold()
            assert Path(directory) == expected_dir and "*.tools" in suffixes and "*.json" in suffixes
            assert not self.sim.timer.isActive()
            if prepare:
                prepare()
            return [str(path) for path in paths], ""

        shows = ComparisonShows()
        self.app.installEventFilter(shows)
        try:
            with patch.object(W.QFileDialog, "getOpenFileNames", side_effect=selected) as picker:
                modal_run(trigger, *steps, progress=progress)
        finally:
            self.app.removeEventFilter(shows)
        assert picker.call_count == int(called)
        results = any(kind in (Comparison, LibraryOverview) for kind, _ in steps)
        if progress is not None or results:
            running = True
        if running is not None:
            assert shows.dialogs.count(ComparisonProgress) == int(running), shows.dialogs
        if not results:
            assert all(kind is ComparisonProgress for kind in shows.dialogs), shows.dialogs

    def search(self, activate=False, present=True, stale=False):
        def inspect(dialog):
            assert dialog.query.hasFocus()
            QTest.keyClicks(dialog.query, "compare libraries")
            assert dialog.results.count() == int(present)
            if present:
                item = dialog.results.currentItem()
                assert dialog.entries[item.data(Qt.UserRole)][1] is self.sim.delta
            if stale:
                self.sim.delta.setEnabled(False)
            if activate:
                QTest.keyClick(dialog.query, Qt.Key_Return)
            else:
                escape_dialog(dialog)
        return CommandDialog, inspect

    def command(self):
        QTest.keyClick(self.window, Qt.Key_K, Qt.ControlModifier)

    def compare_click(self):
        assert self.sim.delta.isVisible() and self.sim.delta.isEnabled()
        QTest.mouseClick(self.sim.delta, Qt.LeftButton)

    def pair(self, check):
        def inspect(dialog):
            assert not self.sim.timer.isActive()
            assert not dialog.tree.horizontalScrollBar().isVisible()
            assert dialog.width() <= self.window.width() and dialog.height() <= self.window.height()
            check(dialog)
        return Comparison, inspect

    def overview(self, entries, check, totals=None):
        def inspect(dialog):
            assert not self.sim.timer.isActive()
            tree = dialog.tree
            assert tree.accessibleName() == "Library coverage against active study"
            assert dialog.inspect.text() == "Inspect changes"
            assert dialog.summary.textFormat() == Qt.PlainText
            assert not tree.horizontalScrollBar().isVisible()
            assert tree.topLevelItemCount() == len(entries)
            assert tree.currentItem().data(0, Qt.UserRole) == 0
            assert [tree.headerItem().text(i) for i in range(tree.columnCount())] == [
                "Library", "Full", "Partial", "Unresolved", "Unsupported", "Gained", "Lost",
                "Changed", "Holders",
            ]
            labels = " ".join(label.text() for label in dialog.findChildren(W.QLabel))
            library = self.sim.library
            names = [field for field in dialog.findChildren(W.QLabel)
                     if field.isVisible() and field.accessibleName() ==
                     f"A   Active {library.name}, SHA-256 {library.sha256}"]
            assert len(names) == 1 and library.sha256[:12] in labels
            if names[0].fontMetrics().horizontalAdvance(library.name) < 180:
                assert names[0].text() == library.name
            else:
                assert names[0].text().startswith(library.name[:6]) and names[0].text().endswith(library.name[-6:])
            assert names[0].width() >= names[0].fontMetrics().horizontalAdvance(names[0].text())
            assert library.sha256 in names[0].toolTip() and "<selection>" not in names[0].toolTip()
            assert self.sim.source.key[5:13] in labels
            for i, (name, digest) in enumerate(entries):
                item = tree.topLevelItem(i)
                visible = " ".join(item.text(c) for c in range(tree.columnCount()))
                extra = " ".join(item.toolTip(c) for c in range(tree.columnCount()))
                accessible = " ".join(str(item.data(c, Qt.AccessibleTextRole) or "")
                                      for c in range(tree.columnCount()))
                assert item.data(0, Qt.UserRole) == i
                assert re.search(rf"\b{i + 1}\b", item.text(0).split(digest[:8])[0])
                assert digest[:12] in item.text(0), visible
                assert tree.fontMetrics().horizontalAdvance(item.text(0)) <= tree.columnWidth(0)-16, visible
                assert name[:3] in item.text(0), (name, visible)
                assert name in visible + extra + accessible, (name, visible)
                assert digest in extra + accessible, extra
                counts = tuple(item.data(c, Qt.DisplayRole) for c in range(1, tree.columnCount()))
                assert all(type(count) is int for count in counts), counts
                if totals:
                    assert counts == totals[i], (name, counts, totals[i])
            check(dialog)
        return LibraryOverview, inspect

    def test_fit(self):
        w, sim = self.window, self.sim
        for width in (1149, 1150):
            w.resize(width, 900)
            QTest.qWait(35)
            assert w.width() == width and (w.rail.width() < 60) == (width < 1150)
        for inner in (819, 820):
            # The inspector, rail and outer layout all contribute to the target width.
            for _ in range(3):
                w.resize(w.width() + inner - sim.view_bar.width(), 900)
                QTest.qWait(35)
                if sim.view_bar.width() == inner:
                    break
            assert sim.view_bar.width() == inner
            assert all(button.iconSize().width() == (16 if inner == 820 else 0) for button in sim.buttons)

    def test_matched_layouts(self):
        self.load("short")
        w, sim = self.window, self.sim
        before = self.snapshot()
        self.test_fit()
        self.unchanged(before)
        entries = [(name, FILES[name][0]) for name in ALTERNATIVES]
        selections = [self.paths[name] for name in ALTERNATIVES]
        totals = [(COVERAGE[name][1], 0, 21 - COVERAGE[name][1], 0, 0,
                   21 - COVERAGE[name][1], 21, COVERAGE[name][1] if name == LANGMUIR else 0)
                  for name in ALTERNATIVES]

        def cutter_a(dialog):
            assert len(dialog.cutters) == FILES[A][1]
            assert dialog.selected.row == CANDIDATES[A][14][0]
            assert dialog.selected.guid == COPENHAGEN_LARGE_GUID
            assert "Full coverage" in dialog.summary.text()
            assert "No holder declared." in dialog.detail.toPlainText()
            self.capture(dialog, "cutter-a")
            escape_dialog(dialog)

        def cutter_b(dialog):
            assert len(dialog.cutters) == FILES[CARBIDE][1] and not dialog.selected
            assert "No coverage" in dialog.summary.text()
            for n, reason in ((1, "Flute shorter"), (5, "leaves a core"), (7, "leaves a core")):
                assert reason in dialog.table.item(n - 1, 3).text()
            self.capture(dialog, "cutter-b")
            escape_dialog(dialog)

        def loss_pair(dialog):
            assert not filter_rows(dialog, "Gained full coverage")
            assert not any(b.isEnabled() for b in (dialog.focus, dialog.inspect_a, dialog.inspect_b))
            assert filter_rows(dialog, "Lost full coverage") == {1}
            dialog.tree.sortItems(0, Qt.AscendingOrder)
            assert dialog.tree.currentItem().index == 0
            assert "Unresolved" in dialog.details[1].text()
            self.capture(dialog, "loss-filter")
            modal_run(lambda: click(dialog.inspect_a), (CutterDialog, cutter_a))
            assert dialog.isVisible() and dialog.tree.currentItem().index == 0
            assert dialog.isActiveWindow() and dialog.inspect_a.hasFocus()
            modal_run(lambda: click(dialog.inspect_b), (CutterDialog, cutter_b))
            assert dialog.isVisible() and dialog.tree.currentItem().index == 0
            assert dialog.isActiveWindow() and dialog.inspect_b.hasFocus()
            escape_dialog(dialog)

        def lang_pair(dialog):
            assert dialog.rows[0]["against"]["row"] == CANDIDATES[LANGMUIR][14][0]
            assert dialog.rows[0]["against"]["holder_available"]

            def cutter_holder(cutter):
                assert cutter.profile.isVisible() and HOLDER_LONG in cutter.detail.toPlainText()
                self.capture(cutter, "cutter-holder")
                escape_dialog(cutter)

            modal_run(lambda: click(dialog.inspect_b), (CutterDialog, cutter_holder))
            click(close_button(dialog))

        def inspect_set(dialog):
            tree = dialog.tree
            assert tree.hasFocus()
            first = dialog.summary.text()
            assert "full" in first.casefold() and "unresolved" in first.casefold(), first
            assert re.search(r"\b1\b", first), first
            self.capture(dialog, "overview")
            QTest.keyClick(tree, Qt.Key_Down)
            assert tree.currentItem().data(0, Qt.UserRole) == 1
            assert dialog.summary.text() != first
            assert self.snapshot() == snapshot
            QTest.keyClick(tree, Qt.Key_Up)
            assert tree.currentItem().data(0, Qt.UserRole) == 0
            modal_run(lambda: QTest.keyClick(tree, Qt.Key_Return), self.pair(loss_pair))
            assert dialog.isVisible() and tree.currentItem().data(0, Qt.UserRole) == 0
            assert tree.hasFocus()
            last = tree.topLevelItem(3)
            tree.scrollToItem(last)
            point = tree.visualItemRect(last).center()
            QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=point)
            modal_run(lambda: QTest.mouseDClick(tree.viewport(), Qt.LeftButton, pos=point),
                      self.pair(lang_pair))
            assert tree.currentItem().data(0, Qt.UserRole) == 3
            escape_dialog(dialog)

        for (width, height), fraction in (((1024, 680), 0), ((1440, 900), 720)):
            w.resize(width, height)
            w.activateWindow()
            QTest.qWait(60)
            assert (w.width(), w.height()) == (width, height) and sim.panel.isVisible()
            click(sim.stock_view.cameras["Plan"])
            sim.slider.setValue(fraction)
            assert sim.stock_view.cameras["Plan"].isChecked()
            assert sim.stock_view.cameras["Plan"].text() == "YZ" and sim.current() == 0
            snapshot = self.snapshot()
            self.capture(w, "stock-before")
            outer = self.overview(entries, inspect_set, totals)
            if width == 1024:
                self.chooser(selections, self.compare_click, outer)
                assert sim.delta.hasFocus(), "Pointer return did not restore comparison control"
            else:
                self.chooser(selections, self.command, self.search(activate=True), outer)
                assert sim.delta.hasFocus(), "Command return did not restore comparison control"
            self.unchanged(snapshot)
            self.capture(w, "stock-after")
            sim.delta.setEnabled(False)
            modal_run(self.command, self.search(present=False))
            sim.delta.setEnabled(True)
            self.chooser([], self.command, self.search(activate=True, stale=True), called=False)
            sim.delta.setEnabled(True)
            click(w.inspector_button)
            assert not sim.panel.isVisible()
            modal_run(self.command, self.search(present=False))
            click(w.inspector_button)
            self.unchanged(snapshot)

            # Frame a small hole first. A deliberate handoff must still reveal
            # a distant slot. Merely inspecting another library keeps this pose.
            click(sim.buttons[1])
            sim.jump(1)
            click(sim.view.cameras["Entry"])
            assert sim.view.camera_pose()[2] > 1
            pose = self.snapshot()
            self.chooser(selections, self.compare_click, self.overview(entries, escape_dialog, totals))
            self.unchanged(pose)
            target = sim.study.choices[20].hole.center
            viewport = C.QRectF(sim.view.rect()).adjusted(0, 42, 0, -42)
            assert not viewport.contains(sim.view._model_point(target))

            # Select a filtered row through the visible, sorted tree and navigate A.
            def show_feature(pair):
                assert filter_rows(pair, "Lost full coverage") == {1}
                assert filter_rows(pair, "Changed only") == set(range(1, 22))
                pair.tree.sortItems(0, Qt.AscendingOrder)
                assert pair.tree.hasFocus()
                QTest.keyClick(pair.tree, Qt.Key_End)
                assert pair.tree.currentItem().index == 20
                focus = pair.focus
                for _ in range(10):
                    if focus.hasFocus():
                        break
                    QTest.keyClick(pair.focusWidget(), Qt.Key_Tab)
                assert focus.hasFocus(), "Show feature is unreachable with Tab"
                QTest.keyClick(focus, Qt.Key_Space)
            self.chooser([self.paths[CARBIDE]], self.compare_click, self.pair(show_feature))
            assert sim.study.library.sha256 == FILES[A][0] and sim.current() == 20
            assert sim.view.isVisible() and sim.slider.hasFocus()
            assert viewport.contains(sim.view._model_point(target))
            self.capture(w, "distant-slot")
            click(sim.view.cameras["Iso"])
            click(sim.buttons[0])

        # A loaded study on another page must not offer the comparison.
        click(w.nav["catalog"])
        modal_run(self.command, self.search(present=False))
        click(w.nav["setup"])

    def test_selection_limits_and_stale(self):
        self.load("long")
        w, sim = self.window, self.sim
        w.resize(1024, 680)
        w.activateWindow()
        QTest.qWait(60)
        assert w.adjust_inspection(w.generation, note="Public plate comparison check")
        assert w.local_copy and w.dirty and w.recovery.path.is_file()
        click(sim.stock_view.cameras["Plan"])
        sim.slider.setValue(720)

        def denied(paths, terms=(), running=False, counts=(0, 0, 0)):
            w.message()
            snapshot = self.snapshot()
            with track_worker() as trace:
                self.chooser(paths, self.compare_click, running=running)
                assert trace.counts() == counts, trace.counts()
            self.unchanged(snapshot)
            if terms:
                message = w.alert.text().casefold()
                assert w.alert.isVisible() and all(re.search(term, message, re.I) for term in terms), message
                assert str(self.private) not in w.alert.text()
            else:
                assert not w.alert.isVisible(), w.alert.text()

        sim.toggle()
        assert sim.timer.isActive()
        self.chooser([], self.compare_click)
        assert not sim.timer.isActive() and not w.alert.isVisible()
        assert sim.current() == 0
        denied([])

        invalid = self.private / "Invalid second.json"
        copyfile(self.paths["long"], invalid)
        draft = self.shelf.root / "Shelf export.json"
        copyfile(self.paths[CATALYST], draft)
        paths = [self.paths[name] for name in ALTERNATIVES]
        denied([invalid] + paths * 2, (r"\b(?:8|eight)\b", "try again"))
        denied([paths[0], invalid], (r"invalid second\.json", "choose"),
               running=True, counts=(2, 1, 1))
        denied([paths[0], draft], ("selection 2", "draft", "try again"))
        busy = object()
        w.publication = busy
        try:
            self.chooser(paths, self.compare_click, called=False)
            assert w.publication is busy
        finally:
            w.publication = None

        stale = self.private / "Replace after preview.json"
        removed = self.private / "Delete after preview.json"
        copyfile(self.paths[CARBIDE], stale)
        copyfile(self.paths[CARBIDE], removed)

        def attempt(dialog, mutate):
            assert dialog.change.isEnabled()
            mutate()
            click(dialog.change)

        for candidate, mutate, reason in (
                (stale, lambda: copyfile(self.paths[LANGMUIR], stale), "changed"),
                (removed, removed.unlink, "cannot open")):
            snapshot = self.snapshot()
            w.message()
            distinct = [(candidate.name, FILES[CARBIDE][0]), (DENHAC, FILES[DENHAC][0])]

            def try_switch(overview):
                modal_run(lambda: click(overview.inspect),
                          self.pair(lambda pair: attempt(pair, mutate)))
                # A failed switch may close the whole comparison or leave it available.
                if overview.isVisible():
                    escape_dialog(overview)

            self.chooser([candidate, self.paths[DENHAC]], self.compare_click,
                         self.overview(distinct, try_switch))
            assert w.alert.isVisible() and reason in w.alert.text().casefold(), w.alert.text()
            self.unchanged(snapshot)

        # Changing the session in the chooser invalidates the entire selection.
        latest = []

        def replace_active():
            assert sim.connect_file(self.paths[DENHAC])
            latest[:] = [self.snapshot()]

        with track_worker() as trace:
            self.chooser(paths, self.compare_click, prepare=replace_active, running=False)
            assert trace.counts() == (0, 0, 0)
        self.unchanged(latest[0])
        assert sim.library_path == self.paths[DENHAC]
        assert sim.connect_file(self.paths[A])

        # Changing the session inside a pair invalidates that pair's action.
        def changed_in_pair(pair):
            replace_active()
            click(pair.change)

        self.chooser([self.paths[CARBIDE]], self.compare_click, self.pair(changed_in_pair))
        self.unchanged(latest[0])
        assert sim.library_path == self.paths[DENHAC]
        assert sim.connect_file(self.paths[A])

    def paused_stock(self):
        sim = self.sim
        click(sim.buttons[0])
        click(sim.stock_view.cameras["Plan"])
        sim.slider.setValue(29 * STEPS + 720)
        assert sim.current() == 29 and sim.stock_view.cameras["Plan"].isChecked()
        assert sim.stock_view.cameras["Plan"].text() == "YZ" and not sim.timer.isActive()

    def check_progress(self, dialog, value, maximum):
        sim = self.sim
        assert dialog.windowTitle() == "Preparing library comparison"
        assert dialog.context.accessibleName() == "Current comparison context"
        assert dialog.context.textFormat() == Qt.PlainText
        context = dialog.context.text()
        assert sim.library.name in context and sim.library.sha256[:12] in context, context
        assert re.search(r"\bOpening\s+#?30\s+of\s+69\b", context, re.I), context
        assert title(sim.study.choices[29]) in context, context
        assert len(context.splitlines()) == 2
        assert all(dialog.context.fontMetrics().horizontalAdvance(row) <= dialog.context.contentsRect().width()
                   for row in context.splitlines())
        assert sim.library.sha256 in dialog.context.accessibleDescription() + dialog.context.toolTip()
        bar = dialog.progress
        assert bar.accessibleName() == "Library comparison progress"
        assert (bar.minimum(), bar.value(), bar.maximum()) == (0, value, maximum)
        labels = [label.text() for label in dialog.findChildren(W.QLabel) if label.isVisible()]
        if bar.isTextVisible():
            labels.append(bar.text())
        assert any(re.fullmatch(rf"{value}\s*(?:of|/)\s*{maximum}", text) for text in labels), labels
        assert dialog.cancel.text() == "Cancel comparison" and dialog.cancel.hasFocus()
        assert dialog.cancel.isEnabled() and not sim.timer.isActive()
        for widget in (dialog.context, bar, dialog.cancel):
            bounds = C.QRect(widget.mapTo(dialog, C.QPoint()), widget.size())
            assert widget.isVisible() and dialog.rect().contains(bounds), widget.accessibleName()

    def test_preparation(self):
        w, sim = self.window, self.sim
        paths = [self.paths[name] for name in ALTERNATIVES]
        entries = [(name, FILES[name][0]) for name in ALTERNATIVES]
        totals = [(COVERAGE[name][0], 0, 69 - COVERAGE[name][0], 0, 0, 69 - COVERAGE[name][0],
                   69, COVERAGE[name][3]) for name in ALTERNATIVES]
        for width, height in ((1024, 680), (1440, 900)):
            w.resize(width, height)
            w.activateWindow()
            assert w.size() == C.QSize(width, height) and sim.panel.isVisible()
            w.message()
            self.paused_stock()
            before = self.snapshot()
            self.capture(w, "cam-set-stock-before")

            def cancel_on_second(dialog):
                self.check_progress(dialog, 1, len(paths))
                with patch.object(W.QFileDialog, "getOpenFileNames") as overlap:
                    assert not compare_libraries(sim), "A second comparison started in this workspace"
                    overlap.assert_not_called()
                self.capture(dialog, "cam-set-progress")
                if width == 1024:
                    QTest.mouseClick(dialog.cancel, Qt.LeftButton)
                else:
                    QTest.keyClick(dialog.cancel, Qt.Key_Escape)
                assert dialog.isVisible() and not dialog.cancel.isEnabled()
                words = " ".join([dialog.windowTitle(), *(label.text() for label in dialog.findChildren(W.QLabel))])
                assert "Stopping comparison" in words, words
                caption, = [field for field in dialog.findChildren(W.QLabel) if "Stopping comparison" in field.text()]
                assert caption.isVisible() and caption.fontMetrics().horizontalAdvance(caption.text()) <= caption.width()
                assert dialog.progress.value() == 1 and dialog._count.text() == "1 of 4"
                assert not trace.cancelled
                self.capture(dialog, "cam-set-stopping")

            gate = WorkerGate()
            with track_worker(rank_gate=(2, gate)) as trace:
                cancel = gate.when_running(1, cancel_on_second)
                if width == 1024:
                    self.chooser(paths, self.compare_click, progress=cancel)
                else:
                    self.chooser(paths, self.command, self.search(activate=True), progress=cancel)
                assert trace.counts() == (2, 2, 1), trace.counts()
                assert trace.reads == paths[:2]
                assert trace.cancelled == [FILES[CATALYST][0]]
            assert sim.delta.hasFocus(), "Cancellation did not return focus to the comparison control"
            assert not w.alert.isVisible()
            self.unchanged(before)
            self.capture(w, "cam-set-stock-cancelled")

            def lost_openings(pair):
                assert pair.tree.hasFocus() and pair.selected_index() == 29
                assert "Straight sweep" in pair.details[0].text() and "Offset sweep" in pair.details[1].text()
                assert filter_rows(pair, "Lost full coverage") == LONG_LOSSES
                assert pair.selected_index() == 0
                assert "Full" in pair.details[0].text() and "Unresolved" in pair.details[1].text()
                self.capture(pair, "cam-set-loss-filter")
                escape_dialog(pair)

            def inspect_completed(overview):
                assert trace.counts() == (4, 4, 4), trace.counts()
                assert overview.tree.hasFocus()
                first = overview.summary.text()
                assert "Opening 30 of 69" in first and "Different cutter" in first, first
                assert "Straight sweep" in first and "Offset sweep" in first, first
                self.capture(overview, "cam-set-overview")
                size = overview.size()
                overview.resize(size.width() - 40, size.height())
                QTest.keyClick(overview.tree, Qt.Key_Down)
                assert overview.tree.currentItem().data(0, Qt.UserRole) == 1
                QTest.keyClick(overview.tree, Qt.Key_Up)
                assert overview.summary.text() == first
                overview.resize(size)
                modal_run(lambda: QTest.keyClick(overview.tree, Qt.Key_Return), self.pair(lost_openings))
                assert overview.tree.hasFocus() and overview.tree.currentItem().data(0, Qt.UserRole) == 0
                assert trace.counts() == (4, 4, 4), "Browsing a finished comparison called the worker"
                assert self.snapshot() == before
                escape_dialog(overview)

            gate = WorkerGate()
            with track_worker(read_gate=(1, gate)) as trace:
                initial = gate.when_running(0, lambda d: self.check_progress(d, 0, len(paths)))
                outcome = self.overview(entries, inspect_completed, totals)
                if width == 1024:
                    self.chooser(paths, self.command, self.search(activate=True), outcome, progress=initial)
                else:
                    self.chooser(paths, self.compare_click, outcome, progress=initial)
                assert trace.reads == paths
                assert all(body is sim.source and reference is sim.study for body, reference, _ in trace.ranks)
            assert sim.delta.hasFocus(), "Dismissing the comparison did not restore the origin"
            self.unchanged(before)
            self.capture(w, "cam-set-stock-after")

    def test_startup_failure_and_retry(self):
        w, sim = self.window, self.sim
        selected = self.paths[CARBIDE]
        before = self.snapshot()
        private_error = "Private comparison startup fault"

        def invoke():
            assert compare_libraries(sim) is False

        for constructor in ("ComparisonProgress", "Thread"):
            w.message()
            with patch.object(comparison_ui, constructor, side_effect=RuntimeError(private_error)) as fail, \
                    track_worker() as trace:
                self.chooser([selected], invoke, running=False)
                fail.assert_called_once()
                assert trace.counts() == (0, 0, 0), trace.counts()
            pending = getattr(sim, "_comparison_work_done", None)
            assert not sim._comparison_active and (pending is None or pending.is_set()), constructor
            assert sim.delta.hasFocus(), constructor
            alert = w.alert.text().casefold()
            assert w.alert.isVisible() and "cannot start" in alert and "choose" in alert, alert
            assert private_error.casefold() not in alert, alert
            self.unchanged(before)

            w.message()
            with track_worker() as trace:
                self.chooser([selected], self.compare_click, self.pair(escape_dialog))
                assert trace.counts() == (1, 1, 1), trace.counts()
            assert not w.alert.isVisible()
            self.unchanged(before)

    def test_stale_delivery(self):
        w, sim = self.window, self.sim
        paths = [self.paths[CARBIDE], self.paths[CATALYST]]
        original = sim.study
        replacement = []
        w.message()

        def change_workspace(dialog):
            if not replacement:
                self.check_progress(dialog, 1, len(paths))
                w.ticket += 1
                assert sim.connect_file(self.paths[DENHAC])
                assert sim.study is not original and sim.library.sha256 == FILES[DENHAC][0]
                replacement.append(self.snapshot())
                return False
            # Leave the real final comparison gated until the UI itself notices
            # that the pinned workspace changed and requests a cooperative stop.
            return not dialog.cancel.isEnabled()

        gate = WorkerGate()
        with track_worker(compare_gate=(2, gate)) as trace, patch.object(w, "message", wraps=w.message) as messages:
            self.chooser(paths, self.compare_click, progress=gate.when_running(1, change_workspace))
            assert trace.counts() == (2, 2, 2), trace.counts()
            assert all(reference is original for reference, _ in trace.comparisons)
            assert all(not args or not args[0] for args, _ in messages.call_args_list), messages.call_args_list
        self.unchanged(replacement[0])
        assert not w.alert.isVisible()

        with track_worker() as trace:
            self.chooser(paths, self.compare_click,
                         self.overview([(path.name, FILES[path.name][0]) for path in paths], escape_dialog))
            assert trace.counts() == (2, 2, 2), trace.counts()
            assert all(reference is sim.study for reference, _ in trace.comparisons)
        self.unchanged(replacement[0])
        assert sim.connect_file(self.paths[A])

        def close_progress(dialog):
            self.check_progress(dialog, 0, len(paths))
            dialog.close()
            assert dialog.isVisible() and not dialog.cancel.isEnabled()

        before = self.snapshot()
        gate = WorkerGate()
        with track_worker(read_gate=(1, gate)) as trace:
            self.chooser(paths, self.compare_click, progress=gate.when_running(0, close_progress))
            assert trace.counts() == (1, 0, 0), trace.counts()
        assert not w.alert.isVisible() and sim.delta.hasFocus()
        self.unchanged(before)

    def test_queued_stale_completion(self):
        w = self.window
        selected = self.paths[CARBIDE]
        replacements = []
        errors = []
        receivers = []
        gate = WorkerGate()
        w.message()

        def queue_invalidation(dialog):
            self.check_progress(dialog, 0, 1)

            def after_final_progress(count):
                try:
                    assert get_ident() == gui and finished.is_set()
                    assert count == dialog.progress.value() == 1 and dialog.cancel.isEnabled()
                    w.ticket += 1
                    replacements.append(self.snapshot())
                except Exception as error:
                    errors.append(error)

            receiver = ProgressDelivery(after_final_progress)
            receivers.append(receiver)
            # Native progress is connected first. Queue invalidation after its
            # final update and ahead of completion, without the watchdog.
            replies[0].advanced.connect(receiver.deliver, Qt.QueuedConnection)
            dialog._watch.stop()
            gate.release.set()
            assert finished.wait(WORKER_TIMEOUT), "Final comparison did not queue its result"
            assert not replacements and dialog.progress.value() == 0

        gui = get_ident()
        with observe_worker_completion() as (replies, finished), track_worker(compare_gate=(1, gate)) as trace:
            self.chooser([selected], self.compare_click, progress=gate.when_running(0, queue_invalidation))
            assert trace.counts() == (1, 1, 1), trace.counts()
        if errors:
            raise errors[0]
        assert len(replacements) == 1 and not w.alert.isVisible()
        self.unchanged(replacements[0])
        self.chooser([selected], self.compare_click, self.pair(escape_dialog))
        self.unchanged(replacements[0])

    def test_owner_disposal(self):
        main = self.window, self.sim
        before = self.snapshot()
        recovery = self.shelf.new()
        owner = MainWindow(reader_python=self.reader, recovery=recovery)
        self.window, self.sim = owner, owner.simulation
        paths = [self.paths[CARBIDE], self.paths[CATALYST]]
        gate = WorkerGate()
        try:
            owner.resize(1024, 680)
            owner.show()
            owner.activateWindow()
            self.load("long")
            self.paused_stock()

            def dispose(dialog):
                if not gate.waiting.is_set():
                    return False
                self.check_progress(dialog, 0, len(paths))
                owner.deleteLater()
                return True

            with observe_worker_completion() as (replies, finished), track_worker(read_gate=(1, gate)) as trace:
                self.chooser(paths, self.compare_click, progress=dispose)
                assert not isValid(owner), "Disposed owner survived its comparison dialog"
                assert replies[0].cancelled.is_set() and not finished.is_set()
                gate.release.set()
                assert finished.wait(WORKER_TIMEOUT), "Disposed comparison did not finish its bounded read"
                assert trace.reads == paths[:1] and trace.counts() == (1, 0, 0), trace.counts()
        finally:
            self.window, self.sim = main
            if isValid(owner):
                owner.hide()
                owner.deleteLater()
            recovery.release()
        modal_run(C.QCoreApplication.sendPostedEvents)
        self.unchanged(before)

    def test_file_replaced_during_preparation(self):
        w, sim = self.window, self.sim
        candidate = self.private / "Replace during preparation.json"
        copyfile(self.paths[CARBIDE], candidate)
        self.paused_stock()
        active = sim.study
        before = self.snapshot()
        first_digest = FILES[CARBIDE][0]
        next_digest = FILES[LANGMUIR][0]
        w.message()

        def replace_selected(dialog):
            self.check_progress(dialog, 0, 1)
            copyfile(self.paths[LANGMUIR], candidate)

        def old_result(pair):
            label, = [item for item in pair.findChildren(W.QLabel)
                      if item.accessibleName() == f"B   Compare {candidate.name}, SHA-256 {first_digest}"]
            assert label.isVisible() and pair.selected_index() == 29
            assert filter_rows(pair, "Lost full coverage") == LONG_LOSSES
            click(pair.change)

        gate = WorkerGate()
        with track_worker(rank_gate=(1, gate)) as trace:
            self.chooser([candidate], self.compare_click, self.pair(old_result),
                         progress=gate.when_running(0, replace_selected))
            assert trace.counts() == (1, 1, 1)
            assert trace.reads == [candidate] and trace.ranks[0][2].sha256 == first_digest
        assert w.alert.isVisible() and "changed" in w.alert.text().casefold(), w.alert.text()
        self.unchanged(before)

        rebuilt = []

        def rebuild(body, library):
            result = simulate(body, library)
            rebuilt.append(result)
            return result

        def new_result(pair):
            assert pair.selected_index() == 29
            assert sum(row["against"]["status"] == "full" for row in pair.rows) == 69
            assert sum(row["against"]["status"] == "full" and row["against"]["holder_available"]
                       for row in pair.rows) == 69
            assert not rebuilt
            reread.assert_not_called()
            click(pair.change)

        with track_worker() as trace, \
                patch("qcam_native.simulation.simulate", side_effect=rebuild) as full_run, \
                patch("qcam_native.simulation.load_cutters", wraps=load_cutters) as reread:
            self.chooser([candidate], self.compare_click, self.pair(new_result))
            assert trace.counts() == (1, 1, 1)
            assert trace.reads == [candidate] and trace.ranks[0][2].sha256 == next_digest
            full_run.assert_called_once_with(sim.source, sim.library)
            reread.assert_called_once_with(candidate, expected_sha256=next_digest)
        assert sim.study is rebuilt[0] and sim.study is not active
        assert sim.library_path == candidate and sim.library.sha256 == next_digest
        assert sim.study == trace.comparisons[0][1] and sim.study is not trace.comparisons[0][1]
        assert sim.current() == 29 and sim.slider.hasFocus()
        assert sim.connect_file(self.paths[A])

    def test_one_digest_per_request(self):
        sim = self.sim
        before = self.snapshot()
        copy_a = self.private / "Copenhagen duplicate.tools"
        copy_b = self.private / "Carbide3D duplicate.json"
        copyfile(self.paths[A], copy_a)
        copyfile(self.paths[CARBIDE], copy_b)
        paths = [self.paths[A], self.paths[CARBIDE], copy_b, copy_a,
                 copy_b, self.paths[A], self.paths[CARBIDE], copy_a]
        digests = [FILES[name][0] for name in (A, CARBIDE, CARBIDE, A, CARBIDE, A, CARBIDE, A)]

        def show_copies(dialog):
            assert trace.counts() == (8, 1, 8), trace.counts()
            assert trace.reads == paths
            body, reference, ranked = trace.ranks[0]
            assert body is sim.source and reference is sim.study and ranked.sha256 == FILES[CARBIDE][0]
            libraries = [study.library for first, study in trace.comparisons if first is reference]
            assert len({id(library) for library in libraries}) == 8 and all(l is not sim.library for l in libraries)
            assert [(l.name, l.sha256) for l in libraries] == list(zip((p.name for p in paths), digests, strict=True))
            for index, target in enumerate(("A", None, "#2", "A", "#2", "A", "#2", "A")):
                row = dialog.tree.topLevelItem(index)
                label = row.data(0, Qt.AccessibleTextRole)
                if target is not None:
                    assert f"Copy of {target}" in label, label
                else:
                    assert "Copy of" not in label, label
            self.capture(dialog, "cam-set-one-new-digest")
            escape_dialog(dialog)

        entries = list(zip((path.name for path in paths), digests, strict=True))
        with track_worker() as trace:
            self.chooser(paths, self.compare_click, self.overview(entries, show_copies))
        self.unchanged(before)

    def test_copies_and_switch(self):
        w, sim = self.window, self.sim
        snapshot = self.snapshot()
        long_name = "Carbide3D & <selection> " + "detail " * 18 + "copy.json"
        alias = self.private / long_name
        equal_a = self.private / "Active bytes under another name.tools"
        same_name = self.private / "Same basename"
        same_name.mkdir(mode=0o700)
        same_name = same_name / CARBIDE
        for origin, target in ((CARBIDE, alias), (A, equal_a), (LANGMUIR, same_name)):
            copyfile(self.paths[origin], target)

        def same_pair(pair):
            assert not pair.change.isEnabled()
            assert not any(row["changes"] for row in pair.rows)
            escape_dialog(pair)

        self.chooser([equal_a], self.compare_click, self.pair(same_pair))
        self.unchanged(snapshot)

        choices = [self.paths[CARBIDE], alias, self.paths[DENHAC], same_name, self.paths[CATALYST],
                   self.paths[LANGMUIR], self.paths[A], equal_a]
        originals = (CARBIDE, CARBIDE, DENHAC, LANGMUIR, CATALYST, LANGMUIR, A, A)
        entries = [(path.name, FILES[name][0]) for path, name in zip(choices, originals, strict=True)]
        totals = []
        for name in originals:
            full, _, _, holders, _ = COVERAGE[name]
            totals.append((full, 0, 69 - full, 0, 0, 69 - full, 0 if name == A else 69, holders))

        def inspect_copies(dialog):
            expect_common_count(dialog, 0)
            tree = dialog.tree
            rows = [tree.topLevelItem(i) for i in range(len(choices))]
            assert rows[0].text(0) != rows[3].text(0), "Same basename obscured distinct digests"
            for pos in (1, 5, 6, 7):
                evidence = (rows[pos].text(0) + " " + rows[pos].toolTip(0)
                            + " " + str(rows[pos].data(0, Qt.AccessibleTextRole) or ""))
                assert re.search(r"\b(cop(y|ies)|identical|same bytes)\b", evidence, re.I), evidence
            assert "<selection>" not in rows[1].toolTip(0)
            assert tree.hasFocus()
            QTest.keyClick(tree, Qt.Key_End)
            assert tree.currentItem().data(0, Qt.UserRole) == 7
            assert tree.viewport().rect().intersects(tree.visualItemRect(rows[7]))
            self.capture(dialog, "eight-choices")
            for _ in range(10):
                if dialog.inspect.hasFocus():
                    break
                QTest.keyClick(dialog.focusWidget(), Qt.Key_Tab)
            assert dialog.inspect.hasFocus(), "Inspect changes is unreachable with Tab"
            modal_run(lambda: QTest.keyClick(dialog.inspect, Qt.Key_Space), self.pair(same_pair))
            assert tree.currentItem().data(0, Qt.UserRole) == 7
            escape_dialog(dialog)

        self.chooser(choices, self.compare_click, self.overview(entries, inspect_copies, totals))
        self.unchanged(snapshot)
        w.resize(1440, 900)
        QTest.qWait(60)

        def switch_pair(pair):
            assert pair.rows[0]["against"]["holder_available"]
            assert not filter_rows(pair, "Lost full coverage")
            assert filter_rows(pair, "All features") == set(range(1, 70))
            pair.tree.sortItems(0, Qt.AscendingOrder)
            assert pair.tree.hasFocus()
            QTest.keyClick(pair.tree, Qt.Key_End)
            assert pair.tree.currentItem().index == 68
            click(pair.change)

        def select_distinct(dialog):
            QTest.keyClick(dialog.tree, Qt.Key_Down)
            assert dialog.tree.currentItem().data(0, Qt.UserRole) == 1
            modal_run(lambda: click(dialog.inspect), self.pair(switch_pair))
            assert not dialog.isVisible()

        self.chooser([choices[0], same_name], self.compare_click,
                     self.overview([entries[0], entries[3]], select_distinct, [totals[0], totals[3]]))
        assert sim.library_path == same_name and sim.library.sha256 == FILES[LANGMUIR][0]
        assert sim.study.simulated == 69 and sim.current() == 68
        assert math.isclose(sim.study.choices[68].slot_offset_mm, .4125)
        assert sim.view.isVisible() and sim.slider.hasFocus() and w.dirty
        after = self.snapshot()
        for field in ("source", "camera", "inspector", "dirty", "review", "preference", "drafts"):
            assert after[field] == snapshot[field], field

        # Two identical alternatives must keep their individual paths when switched.
        w.resize(1024, 680)
        QTest.qWait(60)

        def select_copy(dialog, index):
            QTest.keyClick(dialog.tree, Qt.Key_End if index else Qt.Key_Home)
            assert dialog.tree.currentItem().data(0, Qt.UserRole) == index
            modal_run(lambda: click(dialog.inspect), self.pair(lambda pair: click(pair.change)))
            assert not dialog.isVisible()

        for index, path in enumerate((choices[0], alias)):
            assert sim.connect_file(same_name)
            self.chooser([choices[0], alias], self.compare_click,
                         self.overview(entries[:2], lambda dialog: select_copy(dialog, index)))
            assert sim.library_path == path and sim.library.sha256 == FILES[CARBIDE][0]

        def gains(pair):
            assert filter_rows(pair, "Gained full coverage") == LONG_LOSSES
            assert not filter_rows(pair, "Lost full coverage")
            assert not filter_rows(pair, "Unresolved in both")
            escape_dialog(pair)

        snapshot = self.snapshot()
        self.chooser([self.paths[A]], self.compare_click, self.pair(gains))
        self.unchanged(snapshot)

        def common_holes(dialog, expected):
            expect_common_count(dialog, len(expected))

            def inspect(pair):
                assert filter_rows(pair, "Unresolved in every library") == expected
                assert pair.focus.isEnabled() == bool(expected)
                escape_dialog(pair)

            modal_run(lambda: click(dialog.inspect), self.pair(inspect))
            escape_dialog(dialog)

        for names, expected in (((CATALYST, CARBIDE), LONG_LOSSES), ((CATALYST, LANGMUIR), set())):
            self.chooser([self.paths[n] for n in names], self.compare_click,
                         self.overview([(n, FILES[n][0]) for n in names],
                                       lambda dialog: common_holes(dialog, expected)))
            self.unchanged(snapshot)

    def test_local_evidence(self):
        self.load("drawer", LANGMUIR)
        snapshot = self.snapshot()
        entries = [(A, FILES[A][0]), (DENHAC, FILES[DENHAC][0])]

        def drawer_a(dialog):
            assert dialog.preview and not dialog.selected
            assert "Partial coverage" in dialog.summary.text()
            assert "Segments from the lower holder face (mm)" in dialog.detail.toPlainText()
            assert dialog.profile.isVisible()
            escape_dialog(dialog)

        def drawer_b(dialog):
            assert dialog.preview and not dialog.selected
            assert "5 tied for preview" in dialog.summary.text()
            assert "No holder declared." in dialog.detail.toPlainText()
            assert not dialog.profile.isVisible()
            escape_dialog(dialog)

        def drawer_pair(pair):
            assert "Sharp corners" in pair.details[0].text()
            self.capture(pair, "drawer-pair")
            modal_run(lambda: click(pair.inspect_a), (CutterDialog, drawer_a))
            modal_run(lambda: click(pair.inspect_b), (CutterDialog, drawer_b))
            escape_dialog(pair)

        def drawer_overview(dialog):
            assert "partial" in dialog.summary.text().casefold()
            assert all(dialog.tree.topLevelItem(i).text(8) == "0" for i in range(2))
            modal_run(lambda: click(dialog.inspect), self.pair(drawer_pair))
            escape_dialog(dialog)

        self.chooser([self.paths[A], self.paths[DENHAC]], self.compare_click,
                     self.overview(entries, drawer_overview))
        self.unchanged(snapshot)
        self.load("cover", CARBIDE)

        def cover_pair(pair):
            segment, = [item for item in pair.items if pair.rows[item.index]["kind"] == "Bore segment"]
            pair.tree.setCurrentItem(segment)
            assert segment.text(4) == "Unknown"
            assert "Unsupported" in pair.details[0].text() and "Unsupported" in pair.details[1].text()
            escape_dialog(pair)

        snapshot = self.snapshot()
        self.chooser([self.paths[A]], self.compare_click, self.pair(cover_pair))
        self.unchanged(snapshot)

    def test_selected_gap(self):
        self.load("rev")
        w, sim = self.window, self.sim
        names = (CARBIDE, CATALYST, DENHAC, LANGMUIR)
        choices = [self.paths[n] for n in names]
        entries = [(n, FILES[n][0]) for n in names]

        def copenhagen_gap(text):
            assert "0.8 mm" in text and "wider than the opening" in text.casefold(), text
            assert "Rows 1, 3, 4, 8, 12" in text, text

        def offset_result(text):
            assert "Offset sweep" in text and "0.0125 mm" in text, text
            assert "Row 5" in text and "Full" in text, text

        def browser(dialog):
            assert dialog.study is sim.study and dialog.body is sim.source
            assert dialog.table.item(dialog.table.currentRow(), 0).data(Qt.UserRole) == 3
            copenhagen_gap(dialog.detail.toPlainText())
            dialog.query.setText("#13")
            assert dialog.table.rowCount() == 1
            assert dialog.table.item(0, 0).data(Qt.UserRole) == 12
            copenhagen_gap(dialog.detail.toPlainText())
            self.capture(dialog, "rev-gap-browser")
            escape_dialog(dialog)

        def pair_check(pair, *, reverse=False, accept=False):
            gap, offset = (1, 0) if reverse else (0, 1)
            change = "Lost full coverage" if reverse else "Gained full coverage"
            assert filter_rows(pair, change) == REV_MISSES
            assert pair.tree.currentItem().index == 3
            copenhagen_gap(pair.details[gap].text())
            offset_result(pair.details[offset].text())
            pair.tree.sortItems(0, Qt.AscendingOrder)
            QTest.keyClick(pair.tree, Qt.Key_End)
            assert pair.tree.currentItem().index == 12
            copenhagen_gap(pair.details[gap].text())
            offset_result(pair.details[offset].text())
            if accept:
                click(pair.focus)
            else:
                self.capture(pair, "rev-gap-reverse" if reverse else "rev-gap-pair")
                escape_dialog(pair)

        def open_overview(dialog, accept=False):
            expect_common_count(dialog, 0)
            assert dialog.tree.currentItem().data(0, Qt.UserRole) == 0
            copenhagen_gap(dialog.summary.text())
            offset_result(dialog.summary.text())
            if not accept:
                self.capture(dialog, "rev-gap-overview")
            with patch("qcam_native.library_delta.simulate_against",
                       side_effect=AssertionError("Viewing a compared opening rebuilt the study")) as rerun, \
                    patch("qcam_native.library_delta.load_cutters",
                          side_effect=AssertionError("Viewing a compared opening reopened its library")) as reread:
                modal_run(lambda: click(dialog.inspect),
                          self.pair(lambda pair: pair_check(pair, accept=accept)))
                rerun.assert_not_called()
                reread.assert_not_called()
            if accept:
                assert not dialog.isVisible()
            else:
                assert dialog.isVisible() and dialog.tree.currentItem().data(0, Qt.UserRole) == 0
                escape_dialog(dialog)

        for width, height in ((1024, 680), (1440, 900)):
            w.resize(width, height)
            w.activateWindow()
            QTest.qWait(60)
            assert (w.width(), w.height()) == (width, height)
            click(sim.buttons[0])
            sim.slider.setValue(2 * STEPS)
            assert sim.current() == 2 and not sim.section.isVisible()
            with patch("qcam_native.simulation.simulate",
                       side_effect=AssertionError("Navigating rebuilt the active study")) as rerun, \
                    patch("qcam_core.setup_project.import_step",
                          side_effect=AssertionError("Navigating reopened the STEP")) as reread:
                click(sim.next)
                assert sim.current() == 3 and sim.detail.isVisible()
                copenhagen_gap(sim.detail.text())
                sim.slider.setValue(3 * STEPS + 720)
                before = self.snapshot()
                self.capture(w, "rev-gap-simulation")
                modal_run(lambda: click(sim.explore), (FeatureBrowser, browser))
                self.unchanged(before)
                self.chooser(choices, self.compare_click, self.overview(entries, open_overview))
                self.unchanged(before)
                self.chooser(choices, self.compare_click,
                             self.overview(entries, lambda d: open_overview(d, accept=True)))
                assert sim.current() == 12 and sim.slider.value() == 12 * STEPS
                assert sim.view.isVisible() and sim.study is sim.view.study
                after = self.snapshot()
                for field in ("study", "source", "library", "active_path", "active_digest", "review", "dirty"):
                    assert after[field] == before[field], field
                rerun.assert_not_called()
                reread.assert_not_called()

            assert sim.connect_file(self.paths[CARBIDE])
            sim.slider.setValue(3 * STEPS + 720)
            before = self.snapshot()
            self.chooser([self.paths[A]], self.compare_click,
                         self.pair(lambda pair: pair_check(pair, reverse=True)))
            self.unchanged(before)
            assert sim.connect_file(self.paths[A])

    def run(self):
        self.window.show()
        self.window.activateWindow()
        self.sim.memory.read()
        self.sim.memory.remember(self.paths[A], FILES[A][0])
        try:
            self.test_matched_layouts()
            self.test_selection_limits_and_stale()
            self.test_preparation()
            self.test_startup_failure_and_retry()
            self.test_stale_delivery()
            self.test_queued_stale_completion()
            self.test_file_replaced_during_preparation()
            self.test_one_digest_per_request()
            self.test_copies_and_switch()
            self.test_local_evidence()
            self.test_selected_gap()
            self.test_owner_disposal()
        finally:
            # The private draft is checked before disposal, with its own lock.
            self.window.hide()
            self.window.recovery.release()
            self.app.processEvents()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("plate", "short_plate", "libraries"):
        parser.add_argument(name, type=Path)
    for name in ("rev", "fixtures", "recesses"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--views", type=Path)
    args = parser.parse_args()
    paths = dict(long=args.plate, short=args.short_plate, rev=args.rev,
                 drawer=args.fixtures / "Voltavox.step",
                 cover=args.recesses / "COVERCHECK_BOTTOM.STEP",
                 display=args.recesses / "MINI-display-box.STEP",
                 sensor=args.recesses / SENSOR_BOX)
    part_digests = (PLATE, PLATES[1][0][5:], REV, PART,
                    "2b9b78c100c49496123c06c7da94850c7630f883134e8533d4165c1f7f530c39",
                    DISPLAY_BOX_SHA, SENSOR_BOX_SHA)
    part_names = tuple(paths)
    digests = dict(zip(paths, part_digests, strict=True))
    paths.update({name: args.libraries / name for name in NAMES})
    digests.update({name: FILES[name][0] for name in NAMES})
    paths = {name: path.resolve(strict=True) for name, path in paths.items()}

    def verify_originals():
        for name, expected in digests.items():
            path = paths[name]
            assert not path.is_relative_to(ROOT), path
            assert sha256(path.read_bytes()).hexdigest() == expected, path.name

    verify_originals()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)
    reader = Path(os.environ["QCAM_READER_PYTHON"])
    try:
        with TemporaryDirectory() as folder:
            bodies = tuple(import_step(paths[n], reader, Event())
                           for n in part_names)
            assert tuple(b.key for b in bodies) == tuple("step:" + hashcode for hashcode in part_digests)
            compare_public_models(paths, bodies)
            check = WorkspaceCheck(reader, paths, Path(folder).resolve(), args.views)
            check.run()
    finally:
        verify_originals()
    print("PASS multi-library comparison", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    main()
