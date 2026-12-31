"""Verify local Mill estimates from original public pins with no equipment or program output."""
import argparse
from dataclasses import FrozenInstanceError, replace
from hashlib import sha256
from math import copysign, isclose
from pathlib import Path
import re
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
PINS = {
    "A": ("camotics/tests/tplTests/SquareTest/expect/stdout",
          "bdc846019d398f837cc8875c67d785d2631885a91aa5a297be94379df216bc58"),
    "B": ("linuxcnc/tests/interp/g81/g17/g98/g17-g98-g81.ngc",
          "d17f3733f49379b4273924c9186876b0ed444109e911cfa6461e4c785da64f20"),
    "B record": ("linuxcnc/tests/interp/g81/g17/g98/expected",
                 "d5817727fc68f385b1645d62dea4b5e03fa56b44ea1ccb09a96302e6e061a0b6"),
    "C": ("linuxcnc/tests/interp/good/good-arc.small.metric.center-format.ngc",
          "e9d0dcf149f31edf40506beb3071ae6736f443e4c34d458d6e522aab1f6d058a"),
    "D": ("linuxcnc/tests/interp/cam-nisley/cam.ngc",
          "53b44dd2d014595eaccae098364aaf904fbd27bc2278bf3f368536a961972a4a"),
    "D record": ("linuxcnc/tests/interp/cam-nisley/expected",
                 "eaa5ccb98fa0c852c3141f9b229450b09aea313a4b53d06995f291e9704856fc"),
    "E": ("linuxcnc/tests/interp/g81/g18/g98/g18-g98-g81.ngc",
          "6dafd834152dac05567e526de0614074eb92b1b9228954417547bcc025ce3fdb"),
    "F": ("camotics/tests/tplTests/StarTest/expect/stdout",
          "97f4176de479deabe512a768c3c116272a132e0a03a8bf420553c139ea3c6a5b"),
    "F project": ("camotics/tests/tplTests/StarTest/data/project.xml",
                  "44b7abc43180e7c4c491ff91e3cbf52df7b503200d71d50718ed8cdba4e9f129"),
    "G": ("camotics/examples/scorpion/scorpion.nc",
          "237ab729c95c191687489ed9228ded17d5fb912dc85802d9233dc6970fd886ba"),
}
MODES = {"A": "tplang", "B": "explicit", "C": "xy", "D": "explicit", "E": "explicit",
         "F": "tplang", "G": "project"}
A_SETUP = ((0, 0, -4), (12, 12, 0), 2, 1000)
A_SMALL_SETUP = ((.95, .95, -.1), (1.05, 1.05, 0), 2, 1000)
A_FIRST_FEED = 5
B_SETUP = ((274.4, 20.4, -5), (310.4, 56.4, 0), 2, 1000)
B_FIRST_HOLE = ((20.4, 20.4, -5), (30.4, 30.4, 0), 2, 1000)
B_BASE_FRAME = (9, 18, 1, 4)
B_VISITS = ((21, 33, 1, 3), (25, 33, 2, 3))
B_COMMENT = 17


def pin_paths(root):
    paths = {}
    for label, (relative, digest) in PINS.items():
        path = root / relative
        assert path.is_file(), f"Missing public pin {label}"
        assert sha256(path.read_bytes()).hexdigest() == digest, f"Changed public pin {label}"
        paths[label] = path
    return paths


def refusal(action, label, words=()):
    try:
        action()
    except ValueError as exc:
        message = str(exc).strip()
        assert message and (not words or any(w in message.casefold() for w in words)), (label, message)
    else:
        raise AssertionError(f"Accepted {label}")


def close(actual, expected):
    assert isclose(actual, expected, rel_tol=0, abs_tol=1e-8), (actual, expected)


def check_ledger(removal, events, expected):
    from qcam_core.mill_material import event_change

    assert len(removal.offsets) == len(removal.volumes) == len(events) + 1
    assert len(removal.feed_extents) == len(events)
    assert removal.offsets[0] == removal.volumes[0] == 0
    for i, event in enumerate(events):
        change = event_change(removal, i)
        cells, volume = expected.get(i, (0, 0))
        assert change.cells == cells and change.feed == (event.kind == "feed"), (i, event.kind, change)
        close(change.volume, volume)
        previous = max((k for k in expected if k < i), default=None)
        following = min((k for k in expected if k > i), default=None)
        assert (change.previous, change.following) == (previous, following), (i, change)
        assert (removal.feed_extents[i] is not None) == (event.kind == "feed")


def insert_space(session, line_number):
    snapshot = session.working
    line = snapshot.lines[line_number - 1]
    session.replace(session.revision, line.end, line.end, " ")
    assert session.working.data == snapshot.data[:line.end] + b" " + snapshot.data[line.end:]


def case_perimeter(study, raw, local, material):
    setup = local.Setup(*A_SETUP)
    assert setup.lo == (0., 0., -4.) and all(type(value) is float for value in setup.lo + setup.hi)
    assert not hasattr(setup, "__dict__")
    equivalent = local.Setup((-0.0, 0.0, -4.0), (12.0, 12.0, -0.0), 2.0, 1000)
    assert copysign(1, equivalent.lo[0]) == copysign(1, equivalent.hi[2]) == 1
    assert local.reason(study) == ""
    result = local.solve(study, raw, raw, setup)
    assert result.setup == setup and result.current(study, raw, raw, equivalent)
    assert re.fullmatch(r"[0-9a-f]{64}", result.key) and not hasattr(result, "__dict__")
    for item, field, value in ((setup, "diameter", 3), (result, "key", "")):
        try:
            setattr(item, field, value)
        except FrozenInstanceError:
            pass
        else:
            raise AssertionError(f"Mutable {field}")
    again = local.solve(study, raw, raw, equivalent)
    assert again.key == result.key and again.removal == result.removal
    r = result.removal
    assert isinstance(r, material.Removal) and (r.columns, r.rows) == (12, 12)
    assert (r.pitch_x, r.pitch_y) == (1, 1)
    assert (r.stock.lo, r.stock.hi, r.stock.spans, r.stock.volume, r.stock.radius, r.stock.shape) == (
        setup.lo, setup.hi, (12, 12, 4), 576, 1, "cylindrical")
    assert not hasattr(r.stock, "source") and not hasattr(r.stock, "length")
    events = study.working.review.events
    assert tuple(event.line for event in events[5:10]) == tuple(range(6, 11))
    check_ledger(r, events, {5: (4, 12), 6: (20, 60), 7: (20, 60), 8: (20, 60), 9: (16, 48)})
    a, b = r.cursor(), r.cursor()
    blank = a.heights.tobytes()
    assert a.index == b.index == -1 and a.volume == b.volume == 0
    for index, volume in enumerate((12, 72, 132, 192, 240), 5):
        assert a.seek(index) == volume
    assert a.seek(len(events) - 1) == 240 and r.stock.volume - a.volume == 336
    final = a.heights.tobytes()
    assert list(a.heights) == [0. if 2 <= x < 10 and 2 <= y < 10 else -3.
                               for y in range(12) for x in range(12)]
    assert r.history(0) == ((5, 0., -3.),) and r.history(6 * 12 + 6) == ()
    assert b.index == -1 and b.heights.tobytes() == blank
    assert a.seek(-1) == 0 and a.heights.tobytes() == blank
    assert a.seek(len(events) - 1) == 240 and a.heights.tobytes() == final
    assert b.seek(6) == 72 and a.heights.tobytes() == final
    clipped = local.solve(study, raw, raw, replace(setup, lo=(0, 0, -2))).removal
    assert clipped.volumes[-1] == 160 and min_after(clipped) == -2
    away = local.solve(study, raw, raw, replace(setup, lo=(40, 40, -4), hi=(52.25, 52.5, 0))).removal
    assert (away.columns, away.rows) == (13, 13)
    close(away.pitch_x, 12.25 / 13)
    close(away.pitch_y, 12.5 / 13)
    assert not any(away.volumes) and not any(away.offsets)
    close(away.stock.volume, 12.25 * 12.5 * 4)
    refined = local.solve(study, raw, raw, replace(setup, pitch=500))
    assert refined.key != result.key and (refined.removal.columns, refined.removal.rows) == (24, 24)
    assert not result.current(study, raw, raw, refined.setup)
    assert not replace(result, removal=refined.removal).current(study, raw, raw, setup)
    tiny = local.Setup((10, .85, 0), (10.01, 1.1, 1), 1., 250)
    tiny_grid = local.solve(study, raw, raw, tiny).removal
    assert (tiny_grid.columns, tiny_grid.rows) == (1, 1)
    close(tiny_grid.pitch_x, .01)
    close(tiny_grid.pitch_y, .25)
    # The first feed crosses XY (1, 1) and lowers the only sample to the floor.
    small = local.solve(study, raw, raw, local.Setup(*A_SMALL_SETUP)).removal
    assert (small.columns, small.rows) == (1, 1)
    close(small.stock.volume, .001)
    check_ledger(small, events, {A_FIRST_FEED: (1, .001)})
    close(small.volumes[-1], .001)
    return result


def min_after(removal):
    cursor = removal.cursor()
    cursor.seek(len(removal.feed_extents) - 1)
    return min(cursor.heights)


def case_cycles(study, unpaired, raw, local, material):
    setup = local.Setup(*B_SETUP)
    events = study.working.review.events
    assert len(events) == 44 and len(study.reference.motions) == 38
    assert study.alignment.complete
    first, second = (frame[0] for frame in B_VISITS)
    for index, line, visit, leg in B_VISITS:
        e = events[index]
        assert (e.line, e.occurrence, e.leg, e.kind) == (line, visit, leg, "feed")
    assert [e.kind for e in events[first + 1:second]] == ["rapid"] * 3
    assert local.reason(study) == local.reason(unpaired) == ""
    with_record = local.solve(study, raw, raw, setup)
    without_record = local.solve(unpaired, raw, raw, setup)
    r = with_record.removal
    assert r == without_record.removal and with_record.key != without_record.key
    assert not with_record.current(unpaired, raw, raw, setup)
    assert (r.columns, r.rows) == (36, 36)
    check_ledger(r, events, {first: (4, 20), second: (3, 15)})
    c = r.cursor()
    close(r.stock.volume, 6480)
    for index, removed in ((-1, 0), (first - 1, 0), (first, 20), (second - 1, 20),
                           (second, 35), (43, 35), (first, 20), (second, 35)):
        close(c.seek(index), removed)
    first_change = material.event_change(r, first)
    close(first_change.floor, -20.4)
    close(first_change.side, 4.)
    assert min_after(r) == -5 and list(c.heights).count(-5.) == 7
    other = local.solve(study, raw, raw, local.Setup(*B_FIRST_HOLE)).removal
    close(other.volumes[-1], 20.)
    return with_record


def case_identity(session, build, pristine, paired_preview, local):
    original = session.original
    setup = paired_preview.setup
    insert_space(session, B_COMMENT)
    edited = build("B", session, record=True)
    working = session.working
    assert session.original is original and working.digest != original.digest
    assert not paired_preview.current(edited, original.data, working.data, setup)
    new = local.solve(edited, original.data, working.data, setup)
    assert new.key != paired_preview.key and new.removal == paired_preview.removal
    assert new.current(edited, original.data, working.data, setup)
    cases = (
        (edited, working.data, working.data, setup),
        (edited, original.data, original.data, setup),
        (edited, bytearray(original.data), working.data, setup),
        (edited, original.data, memoryview(working.data), setup),
        (replace(edited, key="0" * 64), original.data, working.data, setup),
        (replace(edited, mode="xy"), original.data, working.data, setup),
        (edited, original.data, working.data, None),
    )
    for index, args in enumerate(cases):
        assert not new.current(*args), index
        refusal(lambda: local.solve(*args), f"identity {index}")
    other_setup = replace(setup, diameter=4)
    assert not new.current(edited, original.data, working.data, other_setup)
    assert local.solve(edited, original.data, working.data, other_setup).key != new.key
    review = edited.working.review
    index = B_VISITS[0][0]
    event = review.events[index]
    altered = replace(review, events=review.events[:index] + (replace(event, occurrence=2),)
                      + review.events[index + 1:])
    forged = replace(edited, working=replace(edited.working, review=altered))
    assert forged.key == edited.key and not new.current(forged, original.data, working.data, setup)
    refusal(lambda: local.solve(forged, original.data, working.data, setup), "substituted event")
    session.undo(session.revision)
    assert session.working.data == original.data
    undone = build("B", session, record=True)
    assert undone.key == pristine.key and not paired_preview.current(undone, original.data, original.data, setup)
    after_undo = local.solve(undone, original.data, original.data, setup)
    assert after_undo.key != paired_preview.key and after_undo.removal == paired_preview.removal
    session.redo(session.revision)
    assert session.working.data == working.data
    redone = build("B", session, record=True)
    assert not new.current(redone, original.data, working.data, setup)
    assert local.solve(redone, original.data, working.data, setup).key != new.key


def case_boundaries(build, sessions, local, perimeter):
    setup = perimeter.setup
    invalid = (
        {"lo": [0, 0, -4]}, {"lo": (0, 0)}, {"lo": (False, 0, -4)},
        {"hi": (12, 12, "0")}, {"lo": (0, 0, float("nan"))},
        {"hi": (12, float("inf"), 0)}, {"hi": (12, 12, -4)},
        {"hi": (12, 12, -5)}, {"hi": (.009, 12, 0)}, {"hi": (12, 12, 100_001)},
        {"hi": (12, 12, 10_000)}, {"diameter": -.01}, {"diameter": .009},
        {"diameter": 1000.01}, {"diameter": True}, {"diameter": float("nan")},
        {"pitch": True}, {"pitch": 250.0}, {"pitch": 251},
        {"hi": (8193, 1, 0)}, {"hi": (2000, 801, 0)},
    )
    for index, proposal in enumerate(invalid):
        refusal(lambda: replace(setup, **proposal), f"setup boundary {index}")
    for lo, hi, diameter, pitch in (
        ((0, 0, 0), (.01, .01, .01), .01, 125),
        ((0, 0, -10_000), (8192, 1, 0), 1000, 1000),
        ((0, 0, -1), (2000, 800, 0), 1000, 1000),
    ):
        local.Setup(lo, hi, diameter, pitch)
    insert_space(sessions["G"], 1)
    for name, words in (("C", ("arc",)), ("D", ("line 1",)), ("E", ("xy", "plane")),
                        ("F", ("paired", "project")), ("G", ("tool",))):
        study = build(name, sessions[name], record=name == "D")
        issue = local.reason(study)
        assert any(word in issue.casefold() for word in words), (name, issue)
        s = sessions[name]
        refusal(lambda: local.solve(study, s.original.data, s.working.data, setup), name, words)
    opening = sessions["A"]
    original = opening.original.data
    study = build("A", opening)
    refusal(lambda: local.solve(study, original, original, setup, cancelled=lambda: True),
            "pre-cancel", ("cancel",))
    refusal(lambda: local.solve(study, original, original, setup, cancelled=lambda: 0),
            "non-bool cancellation", ("bool",))
    calls = 0

    def count():
        nonlocal calls
        calls += 1
        return False

    assert local.solve(study, original, original, setup, cancelled=count).removal == perimeter.removal
    stop = calls + 32
    calls = 0

    def delayed():
        return count() or calls >= stop

    large = local.Setup((0, 0, -4), (120, 120, 0), 200, 125)
    refusal(lambda: local.solve(study, original, original, large, cancelled=delayed),
            "delayed cancel", ("cancel",))
    assert calls >= stop
    assert perimeter.removal.volumes[-1] == 240

    # Changing only existing whitespace permits local review of the working copy.
    # The original retains its independently paired project and legacy samples.
    s = sessions["F"]
    insert_space(s, 1)
    paired_study = build("F", s, material=True)
    assert local.reason(paired_study) == ""
    paired = paired_study.removal
    assert paired is not None and paired_study.pitch == 250 and paired.stock.source.name == "Rotating squares"
    c = paired.cursor()
    assert c.seek(136) == 10952.25 and c.seek(286) == 20169.75
    entered = local.solve(paired_study, s.original.data, s.working.data, setup)
    assert (entered.removal.stock.lo, entered.removal.stock.hi) == (setup.lo, setup.hi)
    assert entered.removal is not paired
    assert paired_study.removal is paired and c.seek(136) == 10952.25


def core(paths):
    from qcam_core import mill_local_stock as local, mill_material as material, mill_source, mill_study

    sessions = {}
    for label in MODES:
        s = mill_source.Session()
        s.open(paths[label])
        sessions[label] = s

    def build(label, session, *, record=False, material=False):
        return mill_study.build(session.original.data, session.working.data, session.revision, MODES[label],
                                record=paths[f"{label} record"].read_bytes() if record else None,
                                material=paths[f"{label} project"].read_bytes() if material else None)

    a, b = sessions["A"], sessions["B"]
    perimeter = case_perimeter(build("A", a), a.original.data, local, material)
    pristine = build("B", b, record=True)
    paired_preview = case_cycles(pristine, build("B", b), b.original.data, local, material)
    case_identity(b, build, pristine, paired_preview, local)
    case_boundaries(build, sessions, local, perimeter)
    assert not any(name == "PySide6" or name.startswith("PySide6.") for name in sys.modules)
    print("PASS local stock core, seven pinned sources, exact events, geometry, revisions and cancellation")


def check_large_seeks(paths):
    """Compare the optimized renderer against individual writes and scalar shading."""
    from array import array
    from unittest.mock import patch
    from qcam_core import mill_local_stock as local, mill_study
    from qcam_native.mill_surface import Surface

    raw = paths["A"].read_bytes()
    study = mill_study.build(raw, raw, 1, MODES["A"])
    for floor in (-4, -2):
        setup = local.Setup((0, 0, floor), (24.125, 24, 0), 20, 125)
        record = local.solve(study, raw, raw, setup).removal
        assert (record.columns, record.rows) == (193, 192)
        cells = record.columns * record.rows
        fast, reference = Surface(record), Surface(record)
        assert record.offsets[-1] > max(4096, cells // 5)
        for index in (9, 4, 5, 7, -1, 6, 9, -1):
            end = record.offsets[index+1]
            values = array("d", [0.]) * cells
            for j in range(end):
                values[reference.cursor.ids[j]] = reference.cursor.after[j]
            fast.seek(index)
            assert fast.cursor.heights == values and fast.cursor.volume == record.volumes[index+1]
            reference.cursor.heights = values
            with patch.object(reference, "_flat_runs", return_value=range(cells)):
                reference._update(range(cells))
            assert fast.height == reference.height and fast.shade == reference.shade, (floor, index)
    print("PASS broad forward and reverse seeks, scalar heights and shading")


def native(paths, views, run_root):
    import os
    from threading import Event
    from unittest.mock import patch

    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Use tools/quiet_check.py"
    from PySide6.QtTest import QTest
    from qcam_core import mill_local_stock as local, mill_project, mill_recovery
    from qcam_native.mill_local_stock import StockDialog
    from qcam_native.navigation import CommandDialog
    from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W
    from qcam_native.recovery import DraftShelf
    from qcam_native.review_window import ReviewWindow
    from qcam_native.workspace import MainWindow

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    check_large_seeks(paths)

    def wait(test, label, attempts=2400):
        for _ in range(attempts):
            if test():
                return
            QTest.qWait(10)
        raise AssertionError(f"Timed out waiting for {label}")

    def click(button):
        assert button.isVisible() and button.isEnabled(), button.accessibleName()
        QTest.mouseClick(button, Qt.LeftButton)
        QTest.qWait(20)

    def modal(owner, trigger, dialog_type, inspect, *, delay=70):
        errors, calls = [], []

        def check():
            widget = app.activeModalWidget()
            calls.append(type(widget).__name__)
            try:
                assert isinstance(widget, dialog_type) and widget is not owner, calls
                wait(widget.isActiveWindow, "offscreen dialog activation", attempts=100)
                inspect(widget)
            except Exception as error:
                errors.append(error)
            finally:
                if widget is not None and widget is not owner and widget.isVisible():
                    widget.reject()

        timer = C.QTimer(owner)
        timer.setSingleShot(True)
        timer.timeout.connect(check)
        timer.start(delay)
        try:
            trigger()
            assert len(calls) == 1, calls
            if errors:
                raise errors[0]
        finally:
            timer.stop()
            timer.deleteLater()

    def exercise(width, height, folder):
        win = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]),
                         recovery=DraftShelf(folder / "Drafts").new())
        win.resize(width, height)
        win.show()

        def new_dialog():
            owner = ReviewWindow(win)
            owner.setModal(True)
            owner.resize(width, height)
            owner.show()
            owner.activateWindow()
            QTest.qWait(80)
            assert (owner.width(), owner.height()) == (width, height)
            return owner

        owner = new_dialog()
        m, p = owner.mill, owner.mill.player
        e, f = m.editor, m.files
        setup = local.Setup(*B_SETUP)
        replacement = local.Setup(*B_FIRST_HOLE)

        def snap(name, widget=None):
            QTest.qWait(65)
            assert owner.isVisible() and (owner.width(), owner.height()) == (width, height)
            widget = widget if widget is not None else owner
            assert widget.isVisible()
            if views:
                capture = views / f"{name}-{width}.png"
                assert widget.grab().save(str(capture))
                capture.chmod(0o600)

        def present():
            wait(lambda: m.job is None, "review or preview")
            QTest.qWait(35)
            assert p.isVisible() and m.study is p.study and m._current(m.study), e.status.text()
            assert not p.timer.isActive()

        def open_public(name):
            m.show_editor()
            assert e.open_path(paths[name]), e.status.text()
            click(m.run_button)
            present()

        def frame():
            v = p.view
            event = p.events[p.index]
            return (p.index, p.line, event.occurrence, event.leg), (v.yaw, v.pitch, v.zoom, v.pan)

        def mode(name):
            index = p.mode.findData(name)
            assert index >= 0
            p.mode.setCurrentIndex(index)
            QTest.qWait(25)
            assert p.mode.currentData() == name

        def visible_controls():
            controls = [button for _, button, _ in owner.actions_here()]
            assert all(b.isVisibleTo(owner) and b.isEnabled() for b in controls)
            return controls

        def commands(inspect):
            owner.activateWindow()
            QTest.qWait(35)
            target = owner.focusWidget() or owner
            modal(owner, lambda: QTest.keyClick(target, Qt.Key_K, Qt.ControlModifier), CommandDialog, inspect)

        def find_stock(dialog, *, available):
            assert dialog.query.hasFocus()
            for query in ("stock", "set stock"):
                dialog.query.clear()
                QTest.keyClicks(dialog.query, query)
                hits = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)][1]
                        for i in range(dialog.results.count())]
                assert hits.count(p.local_stock) == int(available), (query, available)
                assert all(b.isVisibleTo(owner) and b.isEnabled() for b in hits)
                if query == "set stock":
                    assert hits == ([p.local_stock] if available else [])

        def hidden_commands():
            def inspect(dialog):
                find_stock(dialog, available=False)
                QTest.keyClick(dialog.query, Qt.Key_Return)
                assert dialog.isVisible()
                QTest.keyClick(dialog.query, Qt.Key_Escape)
                assert not dialog.isVisible()

            assert p.local_stock not in visible_controls()
            commands(inspect)

        def stock_dialog(inspect, *, by_command=False):
            if by_command:
                owner.activateWindow()
                QTest.qWait(25)
                target = owner.focusWidget() or owner
                errors = []

                def select():
                    dialog = app.activeModalWidget()
                    try:
                        assert isinstance(dialog, CommandDialog)
                        wait(dialog.isActiveWindow, "command activation", attempts=50)
                        find_stock(dialog, available=True)
                        QTest.keyClick(dialog.query, Qt.Key_Return)
                        assert not dialog.isVisible()
                    except Exception as error:
                        errors.append(error)
                        if isinstance(dialog, CommandDialog):
                            dialog.reject()

                def trigger():
                    C.QTimer.singleShot(35, select)
                    QTest.keyClick(target, Qt.Key_K, Qt.ControlModifier)

                try:
                    modal(owner, trigger, StockDialog, inspect, delay=220)
                finally:
                    if errors:
                        raise errors[0]
            else:
                modal(owner, lambda: QTest.mouseClick(p.local_stock, Qt.LeftButton), StockDialog, inspect)
            QTest.qWait(20)

        def fill(dialog, proposal, *, tabbed=False):
            fields = dialog.minimum + dialog.maximum + (dialog.diameter,)
            names = tuple(f"{bound} {axis}" for bound in ("Min", "Max") for axis in "XYZ") + ("diameter",)
            assert all(field.isVisible() and field.isEnabled() for field in fields)
            assert all(name in field.accessibleName() and "mm" in field.accessibleName()
                       for name, field in zip(names, fields))
            assert dialog.width() < owner.width() and dialog.height() < owner.height()
            assert "mm" in dialog.spacing.accessibleName()
            values = proposal.lo + proposal.hi + (proposal.diameter,)
            for field, value in zip(fields, values):
                if tabbed:
                    assert dialog.focusWidget() is field, (field.accessibleName(), dialog.focusWidget())
                    field.selectAll()
                    QTest.keyClicks(field, f"{value:g}")
                    QTest.keyClick(field, Qt.Key_Tab)
                else:
                    field.setText(f"{value:g}")
            if tabbed:
                assert dialog.spacing.hasFocus()
            dialog.spacing.setCurrentIndex(dialog.spacing.findData(proposal.pitch))
            assert dialog.spacing.currentText().endswith(" mm")

        def details(*phrases):
            def inspect(dialog):
                (report,) = dialog.findChildren(W.QPlainTextEdit)
                content = report.toPlainText().casefold()
                assert all(phrase.casefold() in content for phrase in phrases), phrases
                QTest.keyClick(report, Qt.Key_Escape)

            modal(owner, lambda: QTest.mouseClick(p.evidence_button, Qt.LeftButton), W.QDialog, inspect)

        def blank_keyboard(dialog):
            assert not p.timer.isActive()
            assert all(not field.text() for field in dialog.minimum + dialog.maximum + (dialog.diameter,))
            assert not dialog.clear.isEnabled() and dialog.spacing.currentData() == 250
            assert not dialog.issue.isVisible()
            fill(dialog, setup, tabbed=True)
            assert dialog.grid_summary.isVisible() and "36 × 36 samples" in dialog.grid_summary.text()
            assert dialog.preview.isEnabled() and not dialog.issue.isVisible() and not m.previewing_stock
            dialog.spacing.setCurrentIndex(dialog.spacing.findData(500))
            assert "72 × 72 samples" in dialog.grid_summary.text()
            dialog.spacing.setCurrentIndex(dialog.spacing.findData(1000))
            assert "36 × 36 samples" in dialog.grid_summary.text()
            dialog.diameter.setText("0.01")
            assert dialog.issue.isVisible() and "between samples" in dialog.issue.text()
            assert dialog.preview.isEnabled()
            dialog.diameter.setText("2")
            assert not dialog.issue.isVisible() and dialog.preview.isEnabled()
            snap("set-stock", dialog)
            # Submit from a numeric field to exercise the default action.
            QTest.keyClick(dialog.spacing, Qt.Key_Backtab)
            assert dialog.diameter.hasFocus()
            QTest.keyClick(dialog.diameter, Qt.Key_Return)
            assert not dialog.isVisible()

        def set_matching_panes():
            for button in (p.left_button, p.side_button):
                if not button.isChecked():
                    click(button)
            assert p.left_side.isVisible() and p.info.isVisible()
            assert p.cameras["Iso"].isChecked() and p.unit.currentData() == "mm"

        def fitting():
            for widget in (p.local_stock, p.temporary, p.play_button, p.track):
                assert widget.isVisible() and widget.width() > 0
                origin = widget.mapTo(owner, C.QPoint(0, 0))
                assert owner.rect().contains(C.QRect(origin, widget.size())), widget.accessibleName()
            assert p.view.width() > 200 and p.view.height() > 160
            assert p.context.toolTip() == p.context.text()

        def check_presented(proposal, volume):
            assert p.local_preview.setup == proposal and p.view.surface.result is p.local_preview.removal
            assert p.display.currentData() == "stock"
            assert p.temporary.isVisible() and p.temporary.text() == "Temporary · Entered stock"
            close(p.view.surface.cursor.volume, volume)
            assert not p.finer.isVisible() and not p.info.comparison.isVisible()
            coverage = p.display.buttons.get("coverage")
            assert coverage is None or not coverage.isVisible()
            assert all(b not in visible_controls() for b in (p.finer, coverage))
            assert p.play_button.isEnabled() and not p.timer.isActive()

        def keep_old_preview(old, saved_frame, pin):
            assert p.local_preview is old and frame() == saved_frame and p.view.pin == pin
            assert p.view.surface.result is old.removal and not p.timer.isActive()

        def selected_line_fully_visible():
            assert p.lines.isVisible() and p.lines.currentIndex().row() == p.line - 1
            row = p.lines.visualRect(p.lines.currentIndex())
            viewport = p.lines.viewport().rect()
            assert row.isValid() and viewport.top() <= row.top() <= row.bottom() <= viewport.bottom(), (
                width, p.line, row, viewport
            )
            assert not p.lines.hasFocus()

        def stock_help(*, below_floor):
            text = p.info.source.text().casefold()
            assert text.count("contact is unknown") == 1, text
            assert ("below" in text and "floor" in text) == below_floor, text
            assert "xy" in text, text

        def small_volume():
            def readings(text):
                return tuple((bool(match["bound"]), float(match["number"].replace(",", "")))
                             for match in re.finditer(
                                 r"(?P<bound><\s*)?(?P<number>\d[\d,]*(?:\.\d+)?"
                                 r"(?:e[+-]?\d+)?)\s*mm³", text.casefold()))

            open_public("A")
            p.seek(A_FIRST_FEED - 1)
            proposal = local.Setup(*A_SMALL_SETUP)
            assert m.preview_stock(proposal)
            present()
            if not p.side_button.isChecked():
                click(p.side_button)
            check_presented(proposal, 0)
            assert readings(p.info.removed.text()) == ((False, 0.),)
            assert readings(p.info.material.text()) == ((False, .001),)
            assert readings(p.scope.text()) == ((False, 0.), (False, .001))
            p.seek(A_FIRST_FEED)
            assert p.line == 6 and p.events[p.index].kind == "feed"
            close(p.view.surface.cursor.volume, .001)
            assert readings(p.info.change.text()) == readings(p.info.removed.text()) == ((False, .001),)
            assert readings(p.info.material.text()) == ((False, 0.),)
            assert readings(p.scope.text()) == ((False, .001), (False, 0.))
            stock_help(below_floor=True)

            tiny = local.Setup((.995, .995, -.01), (1.005, 1.005, 0), 2, 1000)
            assert m.preview_stock(tiny)
            present()
            close(p.view.surface.cursor.volume, .000001)
            for field in (p.info.removed, p.info.change, p.scope):
                assert readings(field.text())[0] == (True, .0001)
                assert "≈ <" not in field.text()

            # Real perimeter at eight times the initial test's linear resolution.
            detailed = local.Setup(*A_SETUP[:3], 125)
            assert m.preview_stock(detailed)
            present()
            p.seek(9)
            p.view.view("Iso")
            check_presented(detailed, 5072 * 3 * .125**2)
            snap("perimeter")
            p.view.view("XY")
            snap("perimeter-plan")

        def start_gate(proposal):
            entered, release, returned, queued = Event(), Event(), Event(), Event()
            real = local.solve

            def solve(*args, **kwargs):
                entered.set()
                try:
                    if not release.wait(15):
                        raise ValueError("The test did not release the sampling worker.")
                    return real(*args, **kwargs)
                finally:
                    returned.set()

            with patch.object(local, "solve", solve):
                assert m.preview_stock(proposal)
                assert entered.wait(5), "Sampling worker did not enter"
            token = m.job

            def emitted(reply, _result, _issue):
                if reply is token:
                    queued.set()

            # Qt posts the real result to the GUI before this direct worker-side notification.
            # Waiting on the event leaves the GUI queue unprocessed until cancellation.
            m.stock_finished.connect(emitted, Qt.DirectConnection)
            return token, release, returned, queued, emitted

        gates = []
        try:
            assert not p.local_stock.isVisible()
            open_public("B")
            study, session = m.study, e.session
            assert len(p.events) == 44 and m.study.alignment.total == 38
            p.seek(B_BASE_FRAME[0])
            set_matching_panes()
            before = frame()
            assert before[0] == B_BASE_FRAME and p.view.surface is None
            assert p.local_stock.text() == "Set stock…"
            assert p.local_stock.accessibleName() == "Set temporary stock and flat cutter"
            assert visible_controls().count(p.local_stock) == 1
            snap("before")
            p.pace.setCurrentIndex(p.pace.findData(1))
            click(p.play_button)
            assert p.timer.isActive()
            stock_dialog(blank_keyboard, by_command=True)
            present()
            assert m.study is study and e.session is session and not e.dirty()
            assert frame() == before and p.view.pin is None
            set_matching_panes()
            check_presented(setup, 0)
            assert "0.00" in p.info.removed.text() and "remaining" in p.info.material.text()
            assert "No centers lowered" in p.info.source.text()
            stock_help(below_floor=False)
            details("Entered stock", "program XYZ min", "274.4", "310.4", "maximum sample spacing",
                    "1 mm", "vertical flat cutter", "2.0 mm", "feeds only", "work offsets", "unassessed")
            fitting()
            snap("entered")

            for expected, caption, volume in zip(B_VISITS, ("visit-1", "visit-2"), (20, 35)):
                click(p.changes[1])
                assert frame()[0] == expected
                close(p.view.surface.cursor.volume, volume)
                stock_help(below_floor=True)
                snap(caption)
            click(p.changes[-1])
            assert frame()[0] == B_VISITS[0] and p.index == 21
            assert "-20.4000" in p.info.distances.text() and "+4.0000" in p.info.distances.text()
            for button in (p.left_button, p.side_button):
                click(button)
            assert not p.left_side.isVisible() and not p.info.isVisible()
            fitting()
            snap("entered-panels-closed")
            set_matching_panes()
            v = p.view
            v.setFocus()
            for key, camera in ((Qt.Key_2, "XY"), (Qt.Key_3, "XZ"), (Qt.Key_4, "YZ"), (Qt.Key_1, "Iso")):
                QTest.keyClick(v, key)
                assert p.cameras[camera].isChecked() and frame()[0] == B_VISITS[0]
            QTest.keyClick(v, Qt.Key_2)
            cell = next(i for i, z in enumerate(p.view.surface.cursor.heights) if z == -5)
            v.pin_cell(cell)
            assert p.probe.isVisible() and v.pin == cell and "1 of 1 cut" in p.probe.text.text()
            click(p.display.buttons["depth"])
            assert p.display.currentData() == "depth" and p.temporary.isVisible()
            stock_help(below_floor=True)
            click(p.display.buttons["stock"])
            old, saved_frame = p.local_preview, frame()
            assert v.pin == cell

            def invalid(dialog):
                assert dialog.clear.isEnabled() and float(dialog.diameter.text()) == setup.diameter
                assert tuple(float(x.text()) for x in dialog.minimum) == setup.lo
                assert tuple(float(x.text()) for x in dialog.maximum) == setup.hi
                dialog.diameter.setText("-3")
                assert dialog.isVisible() and dialog.issue.isVisible()
                assert "diameter" in dialog.issue.text().casefold() and dialog.diameter.isEnabled()
                assert not dialog.grid_summary.isVisible() or "36 × 36 samples" not in dialog.grid_summary.text()
                assert not m.previewing_stock
                dialog.diameter.setText(f"{setup.diameter:g}")
                assert not dialog.issue.isVisible() and "36 × 36 samples" in dialog.grid_summary.text()
                QTest.keyClick(dialog.diameter, Qt.Key_Escape)
                assert not dialog.isVisible()

            stock_dialog(invalid)
            assert owner.focusWidget() in (p.local_stock, v)
            keep_old_preview(old, saved_frame, cell)

            p.lines.scrollTo(p.lines.currentIndex(), W.QAbstractItemView.PositionAtBottom)
            QTest.qWait(20)
            selected_line_fully_visible()
            gate = start_gate(replacement)
            gates.append(gate)
            token, release, returned, _, _ = gate
            assert m.previewing_stock is True and not p.mode.isEnabled()
            assert not m.preview_stock(setup) and m.job is token
            assert p.cancel_preview in visible_controls() and p.local_stock not in visible_controls()
            hidden_commands()
            selected_line_fully_visible()
            click(p.cancel_preview)
            assert m.previewing_stock is False and token.is_set() and not p.cancel_preview.isVisible()
            release.set()
            assert returned.wait(5)
            keep_old_preview(old, saved_frame, cell)
            selected_line_fully_visible()
            snap("canceled")
            click(p.dismiss_stock)
            assert not p.stock_status.isVisible()
            keep_old_preview(old, saved_frame, cell)
            selected_line_fully_visible()

            gate = start_gate(replacement)
            gates.append(gate)
            token, release, _, queued, _ = gate
            release.set()
            assert queued.wait(10) and m.job is token
            QTest.keyClick(owner, Qt.Key_Escape)
            assert token.is_set() and owner.isVisible() and not m.previewing_stock
            finer = replace(setup, pitch=500)
            gate = start_gate(finer)
            gates.append(gate)
            next_token, next_release, _, _, _ = gate
            QTest.qWait(70)
            assert m.job is next_token and m.previewing_stock is True
            keep_old_preview(old, saved_frame, cell)
            next_release.set()
            present()
            # At 0.5 mm the first disk covers 12 quarters rather than four whole cells.
            check_presented(finer, 15)
            assert p.view.pin is None and p.local_preview.key != old.key and frame() == saved_frame
            assert p.local_preview.removal.columns == 72

            live = p.local_preview
            with patch.object(local, "solve", side_effect=ValueError("Sample work budget exhausted.")):
                assert m.preview_stock(replacement)
                present()
            assert p.local_preview is live and "budget" in p.stock_message.text().casefold()
            for name in ("original", "record", "working"):
                mode(name)
                if name != "working":
                    assert p.view.surface is None and not p.temporary.isVisible() and not p.probe.isVisible()
                    hidden_commands()
                else:
                    assert p.local_preview is live and p.view.surface.result is live.removal
            p.seek(B_VISITS[1][0])
            for new_width in (1079, 1080, 1109, 1110, 1189, 1190, 1440, 1190, 1189, 1110, 1109, 1080, 1079, width):
                prior = frame()
                owner.resize(new_width, height)
                QTest.qWait(15)
                assert owner.width() == new_width
                assert bool(owner.commands.text()) == (owner.width() >= 1190)
                assert m.review.text() == ("Path review" if owner.width() >= 1080 else "Path")
                assert bool(p.display.buttons["stock"].iconSize().width()) == (p.width() >= 1110)
                assert frame() == prior and p.local_preview is live
                fitting()

            def clear(dialog):
                assert dialog.clear.isEnabled() and dialog.spacing.currentData() == 500
                QTest.mouseClick(dialog.clear, Qt.LeftButton)
                assert not dialog.isVisible()

            stock_dialog(clear)
            assert p.local_preview is None and p.view.surface is None and not p.temporary.isVisible()
            baseline_project = f.capture()
            assert baseline_project.display == "path" and baseline_project.event == B_VISITS[1][0]
            v.yaw, v.pitch = 17., 0.
            v.redraw()
            tilted_path = frame()

            def rebuild(dialog):
                assert all(not field.text() for field in dialog.minimum + dialog.maximum + (dialog.diameter,))
                fill(dialog, setup)
                QTest.mouseClick(dialog.preview, Qt.LeftButton)

            stock_dialog(rebuild)
            present()
            check_presented(setup, 35)
            assert p.index == B_VISITS[1][0] and f.capture() == baseline_project
            assert p.cameras["Iso"].isChecked()
            click(p.display.buttons["path"])
            assert frame() == tilted_path and not p.temporary.isVisible()
            click(p.display.buttons["stock"])
            assert p.cameras["Iso"].isChecked()
            preview_key = p.local_preview.key

            gate = start_gate(replacement)
            gates.append(gate)
            token, release, _, queued, _ = gate
            release.set()
            assert queued.wait(10)
            owner.park("review")
            assert not owner.isVisible() and not m.previewing_stock and token.is_set()
            click(win.nav["review"])
            win.nav["review"].setFocus()
            parked_focus = win.focusWidget()
            QTest.qWait(65)
            assert not owner.isVisible() and owner.mill.player.local_preview.setup == setup
            assert owner.mill.editor.session is session and not e.dirty()
            assert win.desk.isVisible() and win.focusWidget() is parked_focus
            owner.show()
            owner.activateWindow()
            QTest.qWait(50)
            check_presented(setup, 35)

            # Persist through the real save and draft paths without a native chooser.
            def disclosure(dialog):
                assert "temporary stock" in dialog.informativeText().casefold()
                assert "this session" in dialog.informativeText().casefold()
                QTest.keyClick(dialog, Qt.Key_Escape)

            modal(owner, f.save_dialog, W.QMessageBox, disclosure)
            project_path = folder / "resume.millproject"
            def approve(dialog):
                assert "Flat cutter" in dialog.informativeText()
                QTest.mouseClick(dialog.button(W.QMessageBox.Save), Qt.LeftButton)

            with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(project_path), "")):
                modal(owner, f.save_stock_dialog, W.QMessageBox, approve)
            selected = f.stock_selection()
            assert selected == (baseline_project, setup, "stock")
            assert mill_project.load_stock(project_path) == selected
            raw_project = project_path.read_bytes()
            for target, pin in ((project_path, raw_project[:64].decode()), (folder / "stale.millproject", "0"*64)):
                try:
                    mill_project.save_stock(target, *selected, pin)
                except ValueError:
                    pass
                else:
                    raise AssertionError("Replaced an existing project or accepted stale consent")
            assert project_path.read_bytes() == raw_project and not (folder / "stale.millproject").exists()
            broken = folder / "changed.millproject"
            broken.write_bytes(raw_project[:-3])
            assert not f.open_path(broken)
            assert f.stock_selection() == selected
            assert f.drafts.protect() and f.drafts.retained()
            assert mill_project.decode(f.drafts.entry.data) == baseline_project
            destination = folder / "entered.millreview"
            with patch.object(mill_project, "publish", side_effect=ValueError("Private test write refusal")):
                assert not f.save_path(destination, f.disclosure().pin)
            assert not destination.exists() and f.drafts.pending
            assert p.local_preview.key == preview_key
            hidden_commands()
            assert not m.preview_stock(replacement)
            assert not f.drafts.check(destination) and not f.drafts.pending
            assert f.save_path(destination, f.disclosure().pin)
            assert mill_project.load(destination) == baseline_project
            receipt = folder / "receipt.json"
            assert f.save_path(receipt, f.disclosure(receipt=True).pin, receipt=True)
            assert f.verify_path(receipt)
            data = receipt.read_bytes()
            assert preview_key.encode("ascii") not in data
            assert all(x not in data for x in (b"274.4", b"310.4", b"diameter", b"Entered stock"))

            if width == 1024:
                # Keep a separate draft of the earlier visit in the same private shelf.
                p.seek(B_VISITS[0][0])
                sibling = f.capture()
                assert sibling.event != baseline_project.event and sibling.line == baseline_project.line
                mill_recovery.checkpoint(f.drafts.root, mill_project.encode(sibling))
                p.seek(B_VISITS[1][0])

            # A fresh window owns an independent session and rebuilds only the saved path.
            cold = new_dialog()
            try:
                cm, cp = cold.mill, cold.mill.player
                assert cm.files.open_path(destination)
                wait(lambda: cm.job is None, "independent reopen")
                assert cp.isVisible() and cp.local_preview is None and cp.view.surface is None
                assert cm.files.capture() == baseline_project and cm.editor.session is not session
                assert cm.study.alignment.complete and cp.index == 25 and cp.line == 33
                assert cp.mode.currentData() == "working" and cp.display.currentData() == "path"
                assert not cp.timer.isActive() and not cp.temporary.isVisible()
                if views:
                    capture = views / f"reopened-{width}.png"
                    assert cold.grab().save(str(capture))
                    capture.chmod(0o600)
                modal(cold, lambda: cm.files.open_path(project_path), W.QMessageBox,
                      lambda dialog: QTest.keyClick(dialog, Qt.Key_Escape))
                assert cm.job is None and cp.local_preview is None
                modal(cold, lambda: cm.files.open_path(project_path), W.QMessageBox,
                      lambda dialog: QTest.mouseClick(dialog.button(W.QMessageBox.Open), Qt.LeftButton))
                wait(lambda: cm.job is None, "verified project rebuild")
                assert cm.files.stock_selection() == selected, cm.editor.status.text()
                assert cp.index == 25 and cp.line == 33 and not cp.timer.isActive()
                close(cp.view.surface.cursor.volume, 35)
                if views:
                    assert cold.grab().save(str(views / f"project-{width}.png"))
            finally:
                cold.hide()
                cold.deleteLater()
                owner.activateWindow()
                QTest.qWait(35)

            # Pending typing is an in-memory edit to an existing comment.
            assert p.local_preview is not None
            click(p.edit_button)
            e._choose_line(B_COMMENT)
            e.editor.setText(e.editor.text() + " ")
            assert e._pending() and m.study is None and p.local_preview is None
            hidden_commands()
            click(e.apply_button)
            assert e.dirty() and e.session.original.data == paths["B"].read_bytes()
            click(m.run_button)
            present()
            assert p.local_preview is None and not m.previewing_stock
            assert m.preview_stock(setup)
            present()
            m.show_editor()
            click(e.undo_button)
            assert m.study is None and p.local_preview is None
            click(e.redo_button)
            assert m.study is None and p.local_preview is None
            # Retain the modified working copy only in this test window.
            assert e.session.working.digest != e.session.original.digest
            click(e.undo_button)
            assert e.session.working.digest == e.session.original.digest
            e.mark_saved()
            click(m.run_button)
            present()
            assert m.preview_stock(setup)
            present()
            m.profile.setCurrentIndex(m.profile.findData("xy"))
            assert m.study is None and p.local_preview is None and not p.local_stock.isVisible()

            small_volume()
            open_public("D")
            assert p.problem.line == 1 and p.issue.isVisible() and p.study.reference is not None
            hidden_commands()
            details("temporary stock unavailable", "line 1")
            snap("blocked")
            open_public("F")
            assert m.study.pitch == 250 and not p.local_stock.isVisible()
            click(p.display.buttons["stock"])
            p.seek(136)
            assert p.view.surface.cursor.volume == 10952.25 and not p.temporary.isVisible()
            snap("paired")
            p.seek(286)
            assert p.view.surface.cursor.volume == 20169.75
            click(p.edit_button)
            e._choose_line(1)
            e.editor.setText(e.editor.text() + " ")
            click(e.apply_button)
            click(m.run_button)
            present()
            assert p.local_stock.isVisible() and p.view.surface is None and m.study.pitch == 250
            paired = m.study.removal
            assert paired is not None and m.preview_stock(local.Setup(*A_SETUP))
            present()
            assert p.view.surface.result is p.local_preview.removal and p.view.surface.result is not paired
            assert not p.display.buttons["coverage"].isVisible() and not p.finer.isVisible()
            mode("original")
            assert p.local_stock not in visible_controls() and not p.temporary.isVisible()
            click(p.display.buttons["stock"])
            p.seek(136)
            assert p.view.surface.result is paired and p.view.surface.cursor.volume == 10952.25
            assert p.display.buttons["coverage"].isVisible() and p.finer.isVisible()
            mode("working")
            assert p.view.surface.result is p.local_preview.removal and m.study.removal is paired
        finally:
            m.cancel_stock_preview()
            for _, release, returned, _, emitted in gates:
                release.set()
                returned.wait(5)
                m.stock_finished.disconnect(emitted)
            owner.hide()
            owner.deleteLater()
            win.hide()
            win.deleteLater()
            app.processEvents()
        print(f"PASS offscreen local stock {width} × {height}, commands, cancellation, replay and layout")

    try:
        for width, height in ((1024, 680), (1440, 900)):
            folder = run_root / str(width)
            folder.mkdir(mode=0o700)
            exercise(width, height, folder)
    finally:
        C.QCoreApplication.sendPostedEvents(None, C.QEvent.Type.DeferredDelete)
        app.quit()


def cold_reopen(paths, inputs, run_root):
    import os
    import stat
    from tempfile import gettempdir

    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Use tools/quiet_check.py"
    assert run_root.is_absolute() and run_root.resolve(strict=True) == run_root
    assert run_root.name.startswith("qcam-local-stock-")
    assert not run_root.is_relative_to(ROOT) and not run_root.is_relative_to(inputs)
    home = run_root / "cold-home"
    folder = run_root / "1024"
    for path in (run_root, home, folder):
        info = path.lstat()
        assert stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700
        assert info.st_uid == os.geteuid()
    assert Path.home().resolve() == Path(gettempdir()).resolve() == home

    from qcam_core import mill_project, mill_recovery

    saved = folder / "entered.millreview"
    info = saved.lstat()
    assert stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
    assert info.st_uid == os.geteuid() and info.st_nlink == 1
    project = mill_project.load(saved)
    assert project.original == project.working == paths["B"].read_bytes()
    assert project.record == paths["B record"].read_bytes() and project.material is None
    assert (project.page, project.line, project.event, project.display) == ("working", 33, 25, "path")
    drafts = folder / "Drafts" / "Mill"
    (slot,), unavailable = mill_recovery.scan(drafts)
    assert not unavailable
    sibling = mill_recovery.recover(drafts, slot)
    earlier = replace(project, event=B_VISITS[0][0])
    assert sibling.status == "editing" and mill_project.decode(sibling.data) == earlier

    from PySide6.QtTest import QTest
    from qcam_native.qt_compat import QtWidgets as W
    from qcam_native.recovery import DraftShelf
    from qcam_native.review_window import ReviewWindow
    from qcam_native.workspace import MainWindow

    app = W.QApplication([])
    assert app.platformName() == "offscreen"
    win = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]),
                     recovery=DraftShelf(folder / "Drafts").new())
    win.resize(1024, 680)
    win.show()
    owner = ReviewWindow(win)
    owner.resize(1024, 680)
    owner.show()
    m, p = owner.mill, owner.mill.player
    try:
        assert m.editor.session.working is None and m.files.drafts.entry is None
        assert m.files.open_path(saved)
        for _ in range(1000):
            if m.job is None:
                break
            QTest.qWait(10)
        assert m.job is None and p.isVisible() and m.study is p.study, m.editor.status.text()
        assert m.study.alignment.complete and not m.editor.dirty() and m.editor.source_path is None
        event = p.events[p.index]
        assert (p.index, p.line, event.occurrence, event.leg) == B_VISITS[1] and event.kind == "feed"
        assert p.track.value() == p.index and not p.timer.isActive() and not m.previewing_stock
        assert p.mode.currentData() == "working" and p.display.currentData() == "path"
        assert p.local_preview is None and p.surface is None and p.view.surface is None
        assert not p.temporary.isVisible() and not p.info.removed.isVisible() and "mm³" not in p.scope.text()
        assert m.files.capture() == project and m.files.drafts.entry is None
        assert mill_project.load(saved) == project
        assert mill_recovery.scan(drafts) == ((slot,), 0) and mill_recovery.recover(drafts, slot) == sibling
        from unittest.mock import patch
        with patch.object(m.files, "_confirm_stock", return_value=True):
            assert m.files.open_path(folder / "resume.millproject")
        for _ in range(1000):
            if m.job is None:
                break
            QTest.qWait(10)
        assert m.job is None and p.local_preview is not None
        assert m.files.capture() == project and p.display.currentData() == "stock"
        assert (p.index, p.line) == (25, 33) and not p.timer.isActive()
        close(p.view.surface.cursor.volume, 35)
        print("PASS cold Mill project and rebuilt temporary stock")
    finally:
        m.cancel()
        owner.hide()
        owner.deleteLater()
        win.hide()
        win.deleteLater()
        app.processEvents()
    print("PASS cold process reopened Working event 26 at line 33 without temporary stock or draft replacement",
          flush=True)


def run_cold_process(inputs, run_root):
    import os
    import subprocess

    home = run_root / "cold-home"
    home.mkdir(mode=0o700)
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QCAM_PYTHON=sys.executable,
               HOME=str(home), TMPDIR=str(home), XDG_DATA_HOME=str(home),
               XDG_CACHE_HOME=str(home), XDG_CONFIG_HOME=str(home))
    subprocess.run([sys.executable, "-IB", str(Path(__file__).resolve()), str(inputs), "--cold-root", str(run_root)],
                   cwd=ROOT, env=env, check=True, stdin=subprocess.DEVNULL, timeout=30)


def main():
    from tempfile import TemporaryDirectory

    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("--views", type=Path)
    phase = parser.add_mutually_exclusive_group()
    phase.add_argument("--core-only", action="store_true")
    phase.add_argument("--cold-root", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.cold_root and args.views:
        parser.error("The cold process uses the driver's private directory.")
    runpy.run_path(str(ROOT / "launch.py"))["verify"]()
    sys.path.insert(0, str(ROOT))
    inputs = args.inputs.resolve(strict=True)
    paths = pin_paths(inputs)
    views = args.views.resolve() if args.views else None
    if views and not args.core_only:
        assert not views.is_relative_to(ROOT) and not views.is_relative_to(inputs)
        views.mkdir(mode=0o700)
    try:
        if args.cold_root:
            cold_reopen(paths, inputs, args.cold_root)
            return
        core(paths)
        if not args.core_only:
            with TemporaryDirectory(prefix="qcam-local-stock-") as directory:
                run_root = Path(directory).resolve()
                native(paths, views, run_root)
                run_cold_process(inputs, run_root)
    finally:
        pin_paths(inputs)


if __name__ == "__main__":
    main()
