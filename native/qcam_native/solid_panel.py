"""Session-only comparison of one committed instance and the primary STEP solid."""
from hashlib import sha256
from threading import Event, Thread

from qcam_core import assembly, solid_overlap as core
from .qt_compat import QtWidgets as W, Qt, Signal
from .review_panel import text, bar, button


class SolidPanel(W.QWidget):
    finished = Signal(int, object)

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.primary_bounds = assembly._bounds(owner.r.part["vertices"])
        self.sources = {}
        self.source_bounds = {}
        self.current = self.job = self.result = self.token = None
        self.serial = 0
        self.finished.connect(self.complete, Qt.QueuedConnection)
        col = W.QVBoxLayout(self)
        col.setContentsMargins(3, 15, 3, 6)
        col.setSpacing(9)
        self.title = text("", "title")
        self.pair = text()
        self.bounds = text("", "muted")
        self.verdict = text("", "title")
        self.metric = text()
        self.provenance = text("", "muted")
        self.provenance.setTextInteractionFlags(Qt.TextSelectableByMouse)
        for field in (self.title, self.pair, self.bounds):
            col.addWidget(field)
        col.addSpacing(7)
        col.addWidget(self.verdict)
        col.addWidget(self.metric)
        row = bar(col)
        self.check = button(row, "Check solids", self.start, True)
        self.stop = button(row, "Cancel", self.cancel)
        self.stop.setAccessibleName("Cancel solid check")
        row.addStretch()
        col.addStretch()
        col.addWidget(self.provenance)
        col.addWidget(text("Selected pair at this pose only. Results stay in this session.", "muted"))

    def bind(self, sources):
        # Only called after a successful transaction. No file paths or snapshots
        # are exposed to the scene serializer or stored in review folders.
        self.sources.update({key: raw for key, raw in sources.items() if raw is not None})
        self.token = None
        self.sync()

    def sync(self):
        a = self.owner
        keys = set(a.assets) | {a.r.index.source_key}
        self.sources = {k: v for k, v in self.sources.items() if k in keys}
        self.source_bounds = {k: v for k, v in self.source_bounds.items() if k in a.assets}
        state = (a.epoch, a.side, a.selected_id, a.draft, a.pending is not None)
        if self.token == state:
            return
        self.token = state
        self.cancel()
        self.current = self.result = None
        self.title.setText("Part and fixture")
        self.bounds.clear()
        self.provenance.clear()
        self.provenance.setToolTip("")
        self.pair.clear()
        self.pair.setToolTip("")
        self.stop.hide()
        self.check.hide()
        self.verdict.setText("Unassessed")
        if a.draft or a.pending:
            self.metric.setText("Apply or revert the placement." if a.draft else "Reading fixture…")
            return
        poses = a.poses[a.side]
        i = next((i for i, p in enumerate(poses) if p["id"] == a.selected_id), None)
        if i is None or not poses[i]["visible"]:
            self.metric.setText("Select a visible instance in Placement.")
            return
        pose = poses[i]
        key = pose["asset_key"]
        primary = a.r.index.source_key
        self.title.setText(f'Arrangement {"AB"[a.side]} · Instance {i+1}')
        self.pair.setText("Part  ×  " + self.fontMetrics().elidedText(a.names[key], Qt.ElideMiddle, 230))
        self.pair.setToolTip(a.names[key])
        relation = core.bounds_relation(self.primary_bounds, a.scenes[a.side][i].mesh.bounds_mm)
        self.bounds.setText("Mesh bounds " + relation)
        if primary not in self.sources or key not in self.sources or not a.reader.reader_python:
            self.metric.setText("Bounds only. Open both original STEP solids with the local reader.")
            return
        if key not in self.source_bounds:
            self.source_bounds[key] = assembly._bounds(a.assets[key]["vertices"])
        try:
            self.current = core.request(a.r.index, pose, a.side, self.source_bounds[key])
        except (OverflowError, ValueError):
            self.metric.setText("Bounds only. Unsupported placement.")
            return
        self.provenance.setText(f"Part {primary[5:15]}   ·   Fixture {key[5:15]}\n"
                                f"Pose {sha256(self.current).hexdigest()[:16]}")
        center = ", ".join(f"{x:.8g}" for x in pose["center_mm"])
        angles = ", ".join(f"{x:.8g}" for x in pose["rotation_deg"])
        self.provenance.setToolTip(f"Center XYZ (mm)  {center}\nRotation XYZ (°)  {angles}\n"
                                   f"Instance  {pose['id']}\nPart  {primary[5:]}\nFixture  {key[5:]}\n"
                                   f"Pose  {sha256(self.current).hexdigest()}")
        self.verdict.setText("Solid overlap")
        self.metric.setText("Unassessed")
        self.check.show()
        self.check.setEnabled(True)

    def start(self):
        a = self.owner
        self.sync()
        if self.job or self.current is None or not a.r.active:
            return
        a.r.pause()
        self.serial += 1
        serial, cancel, data = self.serial, Event(), self.current
        pair = (self.sources[a.r.index.source_key],
                self.sources[next(p["asset_key"] for p in a.poses[a.side] if p["id"] == a.selected_id)])
        python = a.reader.reader_python
        self.job = cancel
        self.result = None
        self.metric.setText("Reading both STEP solids…")
        self.verdict.setText("Checking this pose")
        self.stop.show()
        self.check.setEnabled(False)

        def run():
            try:
                result = core.assess(data, *pair, python, cancel)
            except Exception:
                result = core.Result(sha256(data).hexdigest(), reason="Solid check failed")
            if not cancel.is_set():
                try:
                    self.finished.emit(serial, result)
                except RuntimeError:
                    pass  # document already closed

        Thread(target=run, name="QCAM static STEP pair", daemon=False).start()

    def cancel(self):
        if self.job:
            self.serial += 1
            self.job.set()
            self.job = None
            self.stop.hide()
            self.check.setEnabled(True)
            self.verdict.setText("Unassessed")
            self.metric.setText("Canceled · Bounds only")

    def complete(self, serial, result):
        self.sync()
        if not self.job or serial != self.serial:
            return
        if (not self.owner.r.active or not self.current
                or result.request_id != sha256(self.current).hexdigest()):
            self.cancel()
            return
        self.job = None
        self.result = result
        self.stop.hide()
        self.check.setEnabled(True)
        if result.kind == "overlap":
            headline = "Solids overlap"
            detail = f"{result.shared_mm3:.6g} mm³ shared volume"
        elif result.kind == "separated":
            headline = "Solids separated"
            detail = f"{result.gap_mm:.6g} mm minimum distance"
        elif result.kind == "uncertain":
            headline = "Near contact · Uncertain"
            detail = f"Contact or thin overlap. Review band {result.band_mm:.5g} mm."
        else:
            headline = "Unassessed"
            detail = result.reason + " · Bounds only"
        self.verdict.setText(headline)
        self.metric.setText(detail)
