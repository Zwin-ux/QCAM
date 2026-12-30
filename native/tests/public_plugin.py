"""Exercise Design and CAM review sharing with public inputs and offscreen Qt."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import select
import shutil
import socket
import stat
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from qcam_core import review_brief, setup_project, study_report
from qcam_native import review_access, terminal
from qcam_native.qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from qcam_native.workspace import MainWindow
from tests.plugin_protocol import Rpc, WAIT, approved, error, wire
from tests.public_cutters import FILES
from tests.public_rim import click
from tests.public_stock import PLATES
from tests.public_workbench import modal, wait


def check_review(rpc, expected=None):
    request = rpc.send("tools/call", {"name": "qcam_review", "arguments": {}})
    deadline = time.monotonic() + WAIT
    # The native listener only accepts a connection when the Qt timer can run.
    while not select.select([rpc.process.stdout], [], [], 0)[0]:
        assert time.monotonic() < deadline, "Node did not answer while Qt was pumping"
        QTest.qWait(10)
    reply = rpc.receive(request, "qcam_review")
    if expected is None:
        assert "share review" in error(reply, "no verified grant").lower()
        return
    guidance = approved(reply, {"summary": expected}, expected["kind"])
    assert "unassessed" in guidance
    assert ("review brief" if expected["kind"] == "design" else "nominal") in guidance


def exercise(app, plate, tools, home, node, server, width, height, views):
    window = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
    sim = window.simulation
    clipboard = app.clipboard()
    folder = home / ".qcam-link"
    endpoint = folder / "review.sock"
    study_endpoint = folder / "study"
    marker = "unchanged clipboard"
    clipboard.setText(marker)

    def capture(widget, name):
        assert widget.isVisible() and widget.width() <= width and widget.height() <= height
        if views:
            assert widget.grab().save(str(views / f"{name}-{width}.png"))

    def closed():
        assert not window.stop_sharing.isVisible()
        assert not os.path.lexists(endpoint)
        assert sim.link.server is None and not os.path.lexists(folder / "study")
        check_review(rpc)

    def commands(*queries):
        def inspect(dialog):
            assert dialog.query.hasFocus()
            for query, target in queries:
                dialog.query.clear()
                QTest.keyClicks(dialog.query, query)
                hits = [dialog.entries[dialog.results.item(i).data(Qt.UserRole)][1]
                        for i in range(dialog.results.count())]
                assert hits == ([] if target is None else [target]), query
                assert all(button.isVisible() and button.isEnabled() for button in hits)
            QTest.keyClick(dialog.query, Qt.Key_Escape)

        window.activateWindow()
        window.commands.setFocus()
        wait(lambda: window.isActiveWindow() and window.commands.hasFocus())
        modal(lambda: QTest.keyClick(window.commands, Qt.Key_K, Qt.ControlModifier), inspect)

    def review(inspect):
        def share_tab(dialog):
            assert dialog.windowTitle() == "Code" and dialog.tabs.currentIndex() == 0
            assert dialog.tabs.tabText(1) == "Share review"
            click(dialog.tabs, dialog.tabs.tabRect(1).center())
            assert dialog.tabs.currentIndex() == 1 and dialog.review_title.isVisible()
            inspect(dialog)

        modal(lambda: click(window.code_button), share_tab)

    def preview(dialog, expected):
        kind = expected["kind"]
        assert not dialog.locate.isVisible()
        assert dialog.review_title.text() == ("CAM" if kind == "cam" else "Design") + " review"
        assert dialog.copy.isVisible() and dialog.copy.isEnabled() and dialog.raw.isReadOnly()
        assert dialog.grid.isVisible() and dialog.details.isVisible() and dialog.scope.isVisible()
        assert not dialog.raw.isVisible() and dialog.toggle.text() == "Show data"
        cells = {row[0].text(): row[1].text() for row in dialog.grid.rows if row[0].isVisible()}
        if kind == "design":
            assert cells == {name: f"{expected[key]:,}" for key, name in (
                ("faces", "Faces"), ("features", "Recognized features"),
                ("through_holes", "Through holes"), ("blind_holes", "Blind holes"),
                ("slots", "Slots"), ("other_features", "Other features"))}
        else:
            assert "21 of 21 openings fully covered" in dialog.details.text()
            assert cells == {"Full": "21", "Partial": "0", "Unresolved": "0", "Unsupported": "0",
                             "Unclassified faces": str(expected["unclassified_faces"]), "First issue": "None"}
        click(dialog.toggle)
        assert dialog.raw.isVisible() and not dialog.grid.isVisible() and dialog.toggle.text() == "Show counts"
        contents = json.loads(dialog.raw.toPlainText())
        assert contents == expected
        assert all(type(contents[key]) is type(value) for key, value in expected.items())
        click(dialog.toggle)
        QTest.qWait(10)
        assert dialog.grid.isVisible() and dialog.scope.height() >= dialog.scope.heightForWidth(dialog.scope.width())
        assert "10 minutes" in dialog.scope.text() and "any app" in dialog.scope.text()
        assert dialog.rect().contains(dialog.copy.mapTo(dialog, dialog.copy.rect().center()))

    def copy_summary(dialog):
        assert clipboard.text() == marker
        exact = wire(json.loads(dialog.raw.toPlainText())).decode("ascii")
        click(dialog.copy)
        assert clipboard.text() == exact
        return exact

    def grant(expected, *, failure=False):
        def approve(dialog):
            preview(dialog, expected)
            assert dialog.share.text() == "Share for 10 minutes"
            assert not dialog.stop.isVisible()
            click(dialog.share)
            assert dialog.isVisible() == failure
            if failure:
                assert "could not share" in dialog.notice.text().lower()

        review(approve)
        assert window.stop_sharing.isVisible() != failure
        assert sim.link.server is None and not os.path.lexists(folder / "study")
        if not failure:
            assert window.share_status.isVisible()
            kind = {"design": "Design", "cam": "CAM"}[expected["kind"]]
            assert f"Sharing {kind} counts with local apps" in window.share_status.text()
            assert stat.S_IMODE(folder.lstat().st_mode) == 0o700
            info = endpoint.lstat()
            assert info.st_uid == os.geteuid() and stat.S_ISSOCK(info.st_mode)
            assert stat.S_IMODE(info.st_mode) == 0o600
            check_review(rpc, expected)

    def empty(dialog):
        assert dialog.review_title.text() == "No review to share"
        assert not dialog.raw.isVisible() and not dialog.copy.isEnabled() and not dialog.share.isEnabled()
        QTest.keyClick(dialog.tabs, Qt.Key_Escape)
        assert not dialog.isVisible()

    def exclusive_access(expected):
        link, access = sim.link, window.review_access
        doc, study, frame = window.doc, sim.study, sim.slider.value()

        def blocked_share(dialog):
            assert dialog.review_title.text() == "CAM review"
            assert dialog.copy.isVisible() and dialog.copy.isEnabled()
            assert dialog.share.isVisible() and not dialog.share.isEnabled()
            assert any("stop link" in label.text().lower()
                       for label in (dialog.scope, dialog.notice) if label.isVisible())
            clipboard.setText(marker)
            assert json.loads(copy_summary(dialog)) == expected
            assert not access.start(study, expected)

        def blocked_link():
            with patch.object(window, "message") as message, \
                    patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel) as prompt:
                click(link.button)
                prompt.assert_not_called()
                assert message.call_count == 1 and "stop sharing" in message.call_args.args[0].lower()
            assert link.server is None and not os.path.lexists(study_endpoint)

        # Approve the real native Link using an intercepted confirmation in this test HOME.
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Yes) as prompt:
            click(link.button)
            prompt.assert_called_once()
        active_pipe = study_endpoint.lstat()
        active_link = link.server
        assert stat.S_ISFIFO(active_pipe.st_mode) and active_link is not None
        assert link.button.text() == "Stop link"
        review(blocked_share)
        assert not window.stop_sharing.isVisible() and not os.path.lexists(endpoint)
        check_review(rpc)
        assert link.server == active_link and os.path.samestat(active_pipe, study_endpoint.lstat())
        # If another window creates a review socket, end Link on its next
        # poll. Leave the other window's endpoint and the current study untouched.
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as other:
            other.bind(str(endpoint))
            other.listen(1)
            sibling = endpoint.lstat()
            link._poll()
            assert link.server is None and not os.path.lexists(study_endpoint)
            assert os.path.samestat(sibling, endpoint.lstat())
        endpoint.unlink()
        closed()

        # A sibling FIFO can belong to another or departed window.
        os.mkfifo(study_endpoint, 0o600)
        sibling = study_endpoint.lstat()
        review(blocked_share)
        assert link.server is None and os.path.samestat(sibling, study_endpoint.lstat())
        assert not window.stop_sharing.isVisible() and not os.path.lexists(endpoint)
        study_endpoint.unlink()
        closed()

        # A live or stale sibling review socket blocks native Link without owning the socket.
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as other:
            other.bind(str(endpoint))
            endpoint.chmod(0o600)
            other.listen(1)
            sibling = endpoint.lstat()
            blocked_link()
            assert os.path.samestat(sibling, endpoint.lstat())
        blocked_link()
        assert os.path.samestat(sibling, endpoint.lstat())
        endpoint.unlink()
        closed()

        grant(expected)
        own_review = endpoint.lstat()
        blocked_link()
        assert window.stop_sharing.isVisible() and os.path.samestat(own_review, endpoint.lstat())
        check_review(rpc, expected)

        # Queue an actual Node read before introducing the sibling. The native poll
        # must reject the pending connection and leave the foreign FIFO in place.
        listener = access.server
        access.timer.stop()
        try:
            request = rpc.send("tools/call", {"name": "qcam_review", "arguments": {}})
            deadline = time.monotonic() + WAIT
            while not select.select([listener], [], [], 0)[0]:
                assert time.monotonic() < deadline, "Node did not connect to the approved review"
                QTest.qWait(10)
            os.mkfifo(study_endpoint, 0o600)
            sibling = study_endpoint.lstat()
            access.poll()
            reply = rpc.receive(request, "Link appeared during review")
            assert "share review" in error(reply, "Link appeared during review").lower()
            assert not window.stop_sharing.isVisible() and not os.path.lexists(endpoint)
            assert link.server is None and os.path.samestat(sibling, study_endpoint.lstat())
            study_endpoint.unlink()
        finally:
            if access.server is listener:
                access.timer.start()
        closed()
        assert sim.active and window.doc is doc and sim.study is study and sim.slider.value() == frame

    try:
        window.resize(width, height)
        window.show()
        window.activateWindow()
        with Rpc(node, server, home, home) as rpc:
            assert window.size() == C.QSize(width, height)
            closed()
            review(empty)
            closed()
            assert clipboard.text() == marker

            assert window.open_path(tools)
            # Hold the real STEP read so the disabled action can be queried deterministically.
            read_model = setup_project.load
            begin = Event()

            def delayed_read(*args, **kwargs):
                assert begin.wait(15), "Busy-state inspection never released the reader"
                return read_model(*args, **kwargs)

            with patch.object(setup_project, "load", side_effect=delayed_read):
                try:
                    assert window.open_path(plate, preview=True)
                    assert window.job and window.code_button.isVisible() and not window.code_button.isEnabled()
                    commands(("codex", None), ("stop sharing", None))
                finally:
                    begin.set()
                wait(lambda: not window.job)
            assert sim.active and window.doc.primary is sim.source and sim.stock.available
            doc, study = window.doc, sim.study
            click(window.nav["setup"])
            assert window.doc is doc and not sim.active and window.brief.isVisible()
            geometry = review_brief.observe(doc)["geometry"]
            counts = geometry["counts"]
            assert counts["Through hole"] == 9  # The pin-verified plate has one 14 mm and eight 4 mm holes.
            recognized = len(geometry["features"])
            through, blind, slots = (counts.get(kind, 0) for kind in ("Through hole", "Blind hole", "Slot"))
            design = dict(schema="qcam.review/1", kind="design", faces=geometry["faces"],
                          features=recognized, through_holes=through, blind_holes=blind,
                          slots=slots, other_features=recognized - through - blind - slots)
            report = study_report.report(study)
            assert len(report["features"]) == 21 and all(row["status"] == "full" for row in report["features"])
            cam = dict(schema="qcam.review/1", kind="cam", features=21, full=21, partial=0, unresolved=0,
                       unsupported=0, unclassified_faces=report["unclassified_faces"],
                       first_issue=0, first_status="none")
            commands(("codex", window.code_button), ("claude", window.code_button),
                     ("chatgpt", window.code_button), ("stop sharing", None))

            def copy_and_dismiss(dialog):
                preview(dialog, design)
                capture(dialog, "design-review")
                copy_summary(dialog)
                QTest.keyClick(dialog.tabs, Qt.Key_Escape)
                assert not dialog.isVisible()

            review(copy_and_dismiss)
            copied_design = clipboard.text()

            def copy_only(dialog):
                assert dialog.copy.isEnabled() and not dialog.share.isEnabled()
                assert "unavailable" in dialog.scope.text()
                clipboard.setText(marker)
                assert copy_summary(dialog) == copied_design

            with patch.object(review_access, "supported", return_value=False):
                review(copy_only)
            closed()

            # A bind succeeded but chmod failed. Remove only this socket and allow a retry.
            change_mode = Path.chmod

            def fail_chmod(path, *args, **kwargs):
                if path == endpoint:
                    raise PermissionError
                return change_mode(path, *args, **kwargs)

            with patch.object(Path, "chmod", fail_chmod):
                grant(design, failure=True)
            closed()
            grant(design)
            assert clipboard.text() == copied_design
            commands(("stop sharing", window.stop_sharing))
            capture(window, "design-shared")
            click(window.stop_sharing)
            closed()
            commands(("stop sharing", None))

            folder.mkdir(mode=0o700, exist_ok=True)

            def replace_socket(path, *args, **kwargs):
                if path == endpoint:
                    path.unlink()
                    path.write_text("preserve me")
                    raise PermissionError
                return change_mode(path, *args, **kwargs)

            with patch.object(Path, "chmod", replace_socket):
                grant(design, failure=True)
            assert endpoint.read_text() == "preserve me"
            endpoint.unlink()
            closed()
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as other:
                other.bind(str(endpoint))
                endpoint.chmod(0o600)
                other.listen(1)
                identity = endpoint.lstat()
                grant(design, failure=True)
                assert os.path.samestat(identity, endpoint.lstat())
            grant(design, failure=True)
            assert os.path.samestat(identity, endpoint.lstat())
            check_review(rpc)
            endpoint.unlink()
            closed()

            # Advance only one clock per layout, with the other staying at its original reading.
            clock = SimpleNamespace(wall=1000, monotonic=2000)
            source_time = SimpleNamespace(time=lambda: clock.wall, monotonic=lambda: clock.monotonic)
            with patch.object(review_access, "time", source_time):
                grant(design)
                clock_field = "wall" if width == 1024 else "monotonic"
                setattr(clock, clock_field, getattr(clock, clock_field) + 599)
                check_review(rpc, design)
                assert "0:01 left" in window.share_status.text()
                setattr(clock, clock_field, getattr(clock, clock_field) + 1)
                wait(lambda: not window.stop_sharing.isVisible())
                closed()

            click(window.sim_button)
            assert sim.active and window.doc is doc and sim.study is study and sim.panel.isVisible()
            click(sim.play)
            wait(lambda: sim.slider.value() > 0)
            assert sim.timer.isActive()
            clipboard.setText(marker)

            def paused_preview(dialog):
                assert not sim.timer.isActive()
                frame = sim.slider.value()
                preview(dialog, cam)
                capture(dialog, "cam-review")
                copy_summary(dialog)
                assert sim.slider.value() == frame
                click(dialog.close_button)

            review(paused_preview)
            closed()
            exclusive_access(cam)

            def stale(dialog):
                preview(dialog, cam)
                # Simulate a pending workspace transition while the modal owns input.
                sim.leave()
                assert not sim.active and window.doc is doc
                if width == 1024:
                    click(dialog.share)
                    assert "could not share" in dialog.notice.text().lower()
                else:
                    click(dialog.copy)
                    assert "review changed" in dialog.notice.text().lower()
                    assert clipboard.text() == marker
                assert dialog.isVisible()
                preview(dialog, design)

            clipboard.setText(marker)
            review(stale)
            closed()
            click(window.sim_button)
            click(window.inspector_button)
            assert not sim.panel.isVisible()
            grant(cam)
            assert clipboard.text() == marker
            capture(window, "cam-shared")
            click(window.inspector_button)
            assert sim.panel.isVisible()
            check_review(rpc, cam)
            click(sim.play)
            assert sim.timer.isActive()
            check_review(rpc, cam)
            click(window.nav["setup"])
            closed()
            retained_frame = sim.slider.value()
            assert not sim.timer.isActive() and not sim.active
            assert window.doc is doc and sim.study is study and not window.dirty
            click(window.nav["catalog"])
            assert not window.code_button.isVisible()
            commands(("terminal", None), ("stop sharing", None))
            click(window.nav["setup"])
            click(window.sim_button)
            assert sim.study is study and sim.slider.value() == retained_frame and window.doc is doc
            grant(cam)
            assert window.close()
            closed()
    finally:
        window.close()
        app.processEvents()
    assert list(folder.iterdir()) == []


def issues(args, rpc, tools, width, height):
    """A local jump must use the ordinal the designer inspected, with no grant required."""
    cases = (
        (args.recesses, "COVERCHECK_BOTTOM.STEP",
         "2b9b78c100c49496123c06c7da94850c7630f883134e8533d4165c1f7f530c39",
         (3, 2, 0, 0, 1, 69, 3, "unsupported")),
        (args.recesses, "MINI-display-box.STEP",
         "0cbce7139089d4feb493b02a0f27a429514f3251af5969f166aed4c6ce705855",
         (7, 1, 0, 1, 5, 181, 2, "unresolved")),
        (args.fixtures, "Voltavox.step",
         "eb2ca0dc954416e628931b09fa0285e4f8809c49c0dbc8bc5962b475bee597bf",
         (1, 0, 1, 0, 0, 25, 1, "partial")),
    )
    keys = ("features", "full", "partial", "unresolved", "unsupported",
            "unclassified_faces", "first_issue", "first_status")
    for folder, name, digest, values in cases:
        if folder is None:
            continue
        model = folder.absolute() / name
        assert sha256(model.read_bytes()).hexdigest() == digest
        expected = dict(schema="qcam.review/1", kind="cam", **dict(zip(keys, values, strict=True)))
        number, status = values[-2:]
        owner = MainWindow(reader_python=Path(os.environ["QCAM_READER_PYTHON"]))
        try:
            owner.resize(width, height)
            owner.show()
            owner.activateWindow()
            assert owner.open_path(tools) and owner.open_path(model, preview=True)
            wait(lambda: not owner.job)
            sim = owner.simulation
            assert sim.active and sim.study is not None
            doc, study = owner.doc, sim.study
            sim.jump(0)
            if width == 1440:
                click(owner.inspector_button)
                assert not sim.panel.isVisible()
            previous = W.QApplication.clipboard().text()

            def inspect(dialog, *, share=False):
                click(dialog.tabs, dialog.tabs.tabRect(1).center())
                QTest.qWait(15)
                assert dialog.locate.text() == f"Show feature {number}"
                assert dialog.locate.isVisible() and dialog.locate.isEnabled()
                assert dialog.scope.height() >= dialog.scope.heightForWidth(dialog.scope.width())
                assert json.loads(dialog.raw.toPlainText()) == expected
                cells = {row[0].text(): row[1].text() for row in dialog.grid.rows if row[0].isVisible()}
                assert cells["First issue"] == f"Feature {number} · {status}"
                if args.views and not share:
                    assert dialog.grab().save(str(args.views / f"cam-{status}-{width}.png"))
                if share:
                    click(dialog.share)
                elif width == 1440:
                    click(dialog.locate)
                else:
                    for _ in range(12):
                        if dialog.locate.hasFocus():
                            break
                        QTest.keyClick(W.QApplication.focusWidget(), Qt.Key_Tab)
                    assert dialog.locate.hasFocus()
                    QTest.keyClick(dialog.locate, Qt.Key_Return)
                assert not dialog.isVisible()

            modal(lambda: click(owner.code_button), inspect)
            assert study is sim.study and owner.doc is doc and sim.current() == number - 1
            assert sim.panel.isVisible() == (width == 1024)
            assert not owner.dirty and not sim.timer.isActive()
            assert owner.review_access.server is None and W.QApplication.clipboard().text() == previous
            check_review(rpc)
            if args.views:
                assert owner.grab().save(str(args.views / f"inspect-{status}-{width}.png"))
            modal(lambda: click(owner.code_button), lambda dialog: inspect(dialog, share=True))
            check_review(rpc, expected)
            click(owner.stop_sharing)
            check_review(rpc)
            assert owner.doc is doc and sim.study is study and sim.current() == number - 1
            assert W.QApplication.clipboard().text() == previous
        finally:
            owner.close()
            W.QApplication.processEvents()
        assert sha256(model.read_bytes()).hexdigest() == digest
        print("PASS", width, "locate and share", status, "at feature", number, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plate", type=Path)
    parser.add_argument("libraries", type=Path)
    parser.add_argument("--views", type=Path)
    parser.add_argument("--recesses", type=Path)
    parser.add_argument("--fixtures", type=Path)
    parser.add_argument("--server", type=Path, default=ROOT / "plugins/qcam/server/index.js")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions.")
    if not args.server.is_absolute() or args.server.name != "index.js" or not args.server.is_file():
        parser.error("Use an absolute path to the QCAM Node index.js.")
    node = shutil.which("node")
    if node is None:
        parser.error("Node.js is needed on PATH.")
    plate, tools = args.plate.absolute(), args.libraries.absolute() / "Copenhagen.tools"
    assert "step:" + sha256(plate.read_bytes()).hexdigest() == PLATES[1][0]
    assert sha256(tools.read_bytes()).hexdigest() == FILES[tools.name][0]
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT)
        args.views.mkdir(mode=0o700)

    scratch = Path("/private/tmp" if sys.platform == "darwin" else "/tmp")
    assert scratch.is_dir() and scratch.resolve() == scratch
    with TemporaryDirectory(prefix="qcam-p-", dir=scratch) as temp:
        home = Path(temp)
        info = home.lstat()
        assert home.parent == scratch and home.resolve() == home and info.st_uid == os.geteuid()
        assert stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700
        assert len(os.fsencode(home / ".qcam-link" / "review.sock")) < 100
        with patch.dict(os.environ, HOME=temp, TMPDIR=temp, XDG_DATA_HOME=temp, XDG_CACHE_HOME=temp,
                        XDG_CONFIG_HOME=temp, QT_QPA_PLATFORM="offscreen"), \
                patch.object(terminal, "executable", return_value=None), \
                patch.object(terminal, "request", side_effect=AssertionError("Unexpected client launch")) as launch, \
                patch.object(G.QDesktopServices, "openUrl", side_effect=AssertionError("Unexpected desktop launch")) as desktop:
            app = W.QApplication([])
            assert app.platformName() == "offscreen" and Path.home() == home
            for width, height in ((1024, 680), (1440, 900)):
                exercise(app, plate, tools, home, Path(node).resolve(), args.server, width, height, args.views)
                if args.recesses or args.fixtures:
                    with Rpc(Path(node).resolve(), args.server, home, home) as rpc:
                        issues(args, rpc, tools, width, height)
            launch.assert_not_called()
            desktop.assert_not_called()
    assert "step:" + sha256(plate.read_bytes()).hexdigest() == PLATES[1][0]
    assert sha256(tools.read_bytes()).hexdigest() == FILES[tools.name][0]
    print("PASS offscreen Design and CAM review sharing through Node at 1024 × 680 and 1440 × 900")


if __name__ == "__main__":
    main()
