"""Exercise files from the extracted engineering preview via offscreen QCAM Create."""

from hashlib import sha256
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch


def run(root, reader, parts, captures, home):
    sys.path[:0] = [str(root), str(root / "engine")]
    os.environ.clear()
    os.environ.update(HOME=home, TMPDIR=home, LANG="en_US.UTF-8", PATH=os.defpath,
                      QT_QPA_PLATFORM="offscreen", XDG_CONFIG_HOME=home, XDG_CACHE_HOME=home)
    from studio import launch

    guard = launch.quiet_guard()
    from PySide6 import QtWidgets as W
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from studio.window import Window

    app = launch.setup()
    captures.mkdir()
    errors = []
    sys.excepthook = lambda kind, value, trace: errors.append(kind.__name__)

    def wait(condition):
        end = monotonic() + 40
        while not condition() and monotonic() < end and not errors:
            QTest.qWait(20)
        assert not errors, errors
        assert condition(), "Desktop did not finish rebuilding"
        QTest.qWait(90)

    def open_file(path):
        with patch.object(W.QFileDialog, "getOpenFileName", return_value=(str(path), "")) as picker:
            QTest.keyClick(page.open_button, Qt.Key_O, Qt.ControlModifier)
            picker.assert_called_once()

    def step(n):
        return (parts / f"Plate{n}.step").read_bytes()

    for width, height, lengths in [(1024, 680, range(36,45)), (1440,900,(36,41,44))]:
        ui = Window(reader, None)
        ui.resize(width, height)
        ui.show()
        ui.activateWindow()
        try:
            wait(lambda: ui.chat.prompt.hasFocus())
            assert ui.chat.provider == "local"
            QTest.mouseClick(ui.manual, Qt.LeftButton)
            wait(lambda: ui.design_page is not None)
            page = ui.design_page
            for n in lengths:
                open_file(parts / f"Plate{n}.qdesign")
                wait(lambda: not page.job and page.receipt)
                assert page.saved == page.features and page.features[-1]["length"] == n
                receipt = page.receipt
                assert (Path(page.asset.name) / "model.step").read_bytes() == step(n)
                assert receipt["step"] == sha256(step(n)).hexdigest()
                if n == 36:
                    continue
                path = parts / f"Plate{n}.qcompare"
                open_file(path)
                review = page.review
                assert review is not None and review.saved
                wait(lambda: not review.job)
                assert review.report, review.note.text()
                for key, slot in (("before", 36), ("after", n)):
                    assert (Path(review.asset.name) / key / "model.step").read_bytes() == step(slot)
                delta = review.report["material"]
                assert abs(delta["removed"]["volume_mm3"] - (n-36)*80) < 1e-7
                assert delta["added"]["volume_mm3"] == 0
                wait(lambda: review.canvas.ready or review.canvas.problem)
                assert review.canvas.image and not review.canvas.problem
                if n == 41:
                    assert ui.grab().save(str(captures / f"{width}-41mm.png"))
                    QTest.mouseClick(review.views["removed"], Qt.LeftButton)
                    wait(lambda: review.canvas.ready and review.current == "removed")
                    assert ui.grab().save(str(captures / f"{width}-removed.png"))
                QTest.keyClick(review.back, Qt.Key_Escape)
                wait(lambda: page.review is None)
                assert page.receipt is receipt and page.open_button.hasFocus()
                if n == 41:
                    bad = Path(home) / "Altered.qcompare"
                    bad.write_bytes(path.read_bytes().replace(b"Slot 41 mm", b"Slot 42 mm"))
                    assert bad.read_bytes() != path.read_bytes()
                    open_file(bad)
                    assert page.receipt is receipt and not page.review and "valid .qcompare" in page.problem.text()
                    print(width, "Altered comparison refused and sketch preserved", flush=True)
                print(width, n, "mm · reopened design and comparison · STEP A and B identical to files", flush=True)
            assert not errors, errors
        finally:
            ui.close()
            app.processEvents()
    os.close(guard)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    os.umask(0o077)
    with TemporaryDirectory(prefix="qcam-demo-check-") as test_home:
        run(*(Path(p).absolute() for p in sys.argv[1:]), test_home)
