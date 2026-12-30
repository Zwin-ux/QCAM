"""Owner-thread controls for a local review's optional programmed-feed clock."""
from decimal import Decimal
from threading import Event, Thread

from qcam_core import mill_feed_clock
from .qt_compat import Qt, QtCore as C
from .mill_controls import ContextLabel, toggle


_TIP = ("Play by modeled feed time. Frames show completed events. Rapid travel, state "
        "changes, end markers and unmeasured feeds have no timed wait. "
        "Actual cycle time and rapid travel unknown.")
_FAILED = "Feed pace unavailable. Use Events/s or reopen the path to try again."


def _seconds(value):
    if not value:
        return "0 s"
    if value >= 1_000_000 or value < Decimal("0.0001"):
        return f"{value:.3g} s"
    return f"{value:,.4f}".rstrip("0").rstrip(".") + " s"


def _term(clock, index, line):
    selected = clock.selected(index, line)
    if selected is None:
        return f"No evaluated event on L{line}"
    if selected.feed_seconds is not None:
        return ("Arc" if selected.kind == "arc" else "Feed") + " " + _seconds(
            Decimal(str(selected.feed_seconds)))
    if selected.kind == "rapid":
        return "Rapid time unavailable"
    if selected.kind in ("end", "state"):
        return "No modeled duration"
    if selected.basis == "outside-arc-scope":
        return "Arc outside measurement scope"
    if selected.basis == "unknown-start":
        return "Feed start unknown"
    return "Feed duration unrepresentable"


def _reading(clock, index, line):
    report = clock.report
    elapsed = _seconds(Decimal(clock.boundary_ns(index)).scaleb(-9))
    total = _seconds(Decimal(clock.boundaries_ns[-1]).scaleb(-9))
    coverage = f"{report.feed_seconds_count:,}/{report.feed_count:,} feeds measured"
    parts = [f"Feed clock {elapsed} / {total}"]
    if report.coverage != "ended":
        parts.append("Assessed prefix")
    if report.coverage == "unended":
        parts.append("No end marker")
    parts.extend((coverage, "Rapid and state time omitted", _term(clock, index, line)))
    detail = [" · ".join(parts), _TIP, "Supported XY arcs use the interpreted curve."]
    if report.outside_scope_arc_count:
        detail.append(f"{report.outside_scope_arc_count:,} arcs outside measurement scope.")
    if report.feed_seconds_count != report.feed_count:
        detail.append(f"{report.feed_count - report.feed_seconds_count:,} feed times unavailable.")
    if report.coverage == "stopped":
        detail.append(f"Interpretation stopped at L{clock.review.blocker.line}.")
    return detail[0], " ".join(detail)


class _Request:
    """Pure worker payload. Never call into Qt from the computation."""
    def __init__(self, review):
        self.review = review
        self.cancel = Event()
        self.done = Event()
        self.result = None

    def run(self):
        try:
            self.result = mill_feed_clock.build(self.review, cancelled=self.cancel.is_set)
        except (ValueError, MemoryError, ArithmeticError):
            pass
        finally:
            self.done.set()


class FeedPace:
    """At most one calculation in flight, with a replaceable waiting request."""
    def __init__(self, player, combo):
        self.p = player
        self.clock = self.pending = self.running = self.anchor = None
        self.token, self.pressed = object(), None
        self.notice = ""
        self.poll = C.QTimer(player)
        self.poll.setInterval(25)
        self.poll.timeout.connect(self._receive)
        b = player.feed_pace = toggle("Feed pace", self._toggle, False, _TIP)
        b.pressed.connect(self._press)
        b.setAccessibleName("Programmed feed pace")
        rate = player.feed_rate = combo("Feed pace multiplier", [("¼×", 1), ("1×", 4), ("4×", 16)])
        rate.setCurrentIndex(1)
        rate.currentIndexChanged.connect(self._speed)
        rate.setToolTip("Review speed only. Changing speed pauses at the displayed event.")
        player.feed_clock_status = ContextLabel("", "muted", Qt.ElideRight)
        self.sync()

    def _press(self):
        # Freeze the displayed event before capturing the activation. Otherwise
        # a normal playback tick between press and release retires the token.
        self.p.pause()
        self.pressed = self.token

    def _speed(self):
        self.p.pause()
        self.token = object()

    def changed(self):
        self.token = object()
        self.cancel()

    def cancel(self):
        if self.pending is None:
            return False
        self.pending.cancel.set()
        self.pending = None
        self.token = object()
        self.sync()
        return True

    def reset(self):
        self.clock = self.anchor = None
        self.notice = ""
        self.changed()
        with C.QSignalBlocker(self.p.feed_rate):
            self.p.feed_rate.setCurrentIndex(1)
        self.sync()

    def _toggle(self):
        p = self.p
        pressed, self.pressed = self.pressed, None
        if (pressed is not self.token or p.ref_mode or not p.run or not p.events
                or not p.isVisible() or not p.feed_pace.isEnabled()):
            self.sync()
            return
        p.pause()
        if self.cancel():
            return
        if self.clock is not None:
            self.reset()
            return
        self.notice = ""
        self.pending = _Request(p.run.review)
        self.token = object()
        self.sync()
        self._receive()

    def _receive(self):
        p = self.p
        if self.running is not None:
            if not self.running.done.is_set():
                return
            # A completed calculation must not replace Cancel pace under the
            # pointer. Defer this exact result until release or drag-out.
            if (self.running is self.pending and self.pressed is self.token
                    and p.feed_pace.isDown()):
                return
            job, self.running = self.running, None
            if job is self.pending:
                self.pending = None
                self.token = object()
                if (p.isVisible() and p.run and p.run.review is job.review
                        and not p.ref_mode and not p.timer.isActive() and not job.cancel.is_set()):
                    result = job.result
                    if (result is None or result.review is not job.review
                            or len(result.boundaries_ns) != len(p.events)):
                        self.notice = _FAILED
                    elif not result.available:
                        self.notice = "No measured feed with positive duration. Use Events/s."
                    else:
                        self.clock = result
                self.sync()
        if self.pending is None:
            self.poll.stop()
            return
        self.running = self.pending
        try:
            Thread(target=self.running.run, daemon=True, name="Feed pace").start()
        except (RuntimeError, MemoryError):
            self.pending = self.running = None
            self.token = object()
            self.notice = _FAILED
            self.sync()
            self.poll.stop()
        else:
            self.poll.start()

    def sync(self):
        p = self.p
        local = bool(p.run and not p.ref_mode)
        busy = self.pending is not None
        active = self.clock is not None
        unavailable = local and not p.events
        button = p.feed_pace
        button.setVisible(local)
        button.setEnabled(local and not unavailable)
        button.setText("Cancel pace" if busy else "Feed pace")
        button.setAccessibleName("Cancel programmed feed pace" if busy else "Programmed feed pace")
        button.setChecked(active or busy)
        button.setToolTip("Cancel preparation and keep Events/s." if busy else _TIP)
        p.feed_rate.setVisible(active)
        p.pace.setVisible(not active)
        text = self.notice
        detail = ""
        if unavailable:
            text = "Feed pace unavailable. No assessed events."
        elif busy:
            text = "Preparing feed pace…"
        elif active:
            text, detail = _reading(self.clock, p.index, p.line)
        status = p.feed_clock_status
        status.setText(text)
        status.setAccessibleName(text)
        status.setAccessibleDescription(detail or text)
        status.setToolTip(detail or text)
        status.setVisible(local and bool(text))

    def start(self, now_ns):
        self.anchor = (self.p.index, now_ns, self.p.feed_rate.currentData())

    def tick(self, now_ns):
        p = self.p
        if (self.anchor is None or not p.run or self.clock.review is not p.run.review
                or p.ref_mode or not p.stops.playback):
            p.pause()
            return
        if p.index == len(p.events) - 1:
            if p.problem:
                p.blocker()
            else:
                p.pause()
            return
        start, began, quarters = self.anchor
        due = self.clock.due_index(start, max(0, now_ns - began) * quarters // 4)
        if due <= p.index:
            return
        # The stop policy owns even zero-duration ties. Only the capped frame
        # may be published, via the ordinary stock cursor and source selection.
        target = p.stops.playback.advance(p.index, due - p.index)
        if target is None:
            p.pause()
        elif target.index is None:
            p.blocker()
        else:
            p._move(target.index)
            if (p.index != target.index or target.reasons
                    or (not p.problem and p.index == len(p.events) - 1)):
                p.pause()
