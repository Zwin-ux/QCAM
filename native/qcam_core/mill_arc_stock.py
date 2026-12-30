"""Bounded stock sampling along the visual interpolation of a level XY curve."""
from bisect import bisect_left, bisect_right
from math import atan2, ceil, floor, hypot, pi, ulp


_ARC_INTERVAL_LIMIT = 8192
_STUDY_INTERVAL_LIMIT = 180_000
_MAX_REFINEMENT = 20
_MISS, _UNCERTAIN, _HIT = range(3)


class _Chord:
    __slots__ = ("start", "end", "left", "right", "vx", "vy", "length_sq", "margin")

    def __init__(self, start, end, left, right, deviation, guard):
        self.start, self.end = start, end
        self.left, self.right = left, right
        self.vx, self.vy = end[0] - start[0], end[1] - start[1]
        self.length_sq = self.vx**2 + self.vy**2
        self.margin = deviation * (right - left)**2 + guard

    def classify(self, x, y, radius):
        px, py = x - self.start[0], y - self.start[1]
        projection = px * self.vx + py * self.vy
        if projection <= 0:
            distance = hypot(px, py)
        elif projection >= self.length_sq:
            distance = hypot(x - self.end[0], y - self.end[1])
        else:
            t = projection / self.length_sq
            distance = hypot(px - t * self.vx, py - t * self.vy)
        # Linear interpolation pairs every point on the bounded curve
        # interval with a chord point and vice versa. The distance to either
        # set can differ from the other by at most this guarded deviation.
        if distance < radius - self.margin:
            return _HIT
        if distance > radius + self.margin:
            return _MISS
        return _UNCERTAIN


def _xy_extrema(curve, start, end, charge, poll):
    """Find the extrema over the true visual curve using its tangent angle."""
    rise = curve.r1 - curve.r0
    sweep = curve.sweep

    def tangent(t):
        radius = curve.r0 + rise * t
        return curve.angle + sweep * t + atan2(sweep * radius, rise)

    charge(2)
    points = [start, end]
    low, high = sorted((tangent(0.), tangent(1.)))
    quadrant = pi / 2
    # The atan2 term stays on one branch because radius is positive and
    # sweep has fixed sign. Its derivative has the same sign as sweep.
    for axis in range(ceil(low / quadrant), floor(high / quadrant) + 1):
        target = axis * quadrant
        left, right = 0., 1.
        for _ in range(53):
            charge(1)
            poll()
            middle = (left + right) / 2
            if (tangent(middle) < target) == (sweep > 0):
                left = middle
            else:
                right = middle
        charge(1)
        points.append(curve.at((left + right) / 2))
    xs, ys, _ = zip(*points)
    return min(xs), max(xs), min(ys), max(ys)


class ArcSampler:
    """Stage each event's union in a reusable, grid-sized byte mask."""

    def __init__(self, xs, ys, dx, dy, radius, charge, poll):
        self.xs, self.ys = xs, ys
        self.radius = radius
        self.epsilon = min(.002, dx / 32, dy / 32, radius / 32)
        self.charge, self.poll = charge, poll
        self.intervals = 0
        self.mask = bytearray(len(xs) * len(ys))
        self.left = [len(xs)] * len(ys)
        self.right = [0] * len(ys)
        self.touched = []

    def extent(self, curve, start, end, stock):
        x_min, x_max, y_min, y_max = _xy_extrema(curve, start, end, self.charge, self.poll)
        side = min(x_min - stock.lo[0], stock.hi[0] - x_max,
                   y_min - stock.lo[1], stock.hi[1] - y_max) - self.radius
        return start[2] - stock.lo[2], side

    def _classify(self, chord, curve, deviation, guard, x, y, depth=0):
        status = chord.classify(x, y, self.radius)
        if status != _UNCERTAIN or depth == _MAX_REFINEMENT:
            return status
        self.charge(1)
        self.poll()
        split = (chord.left + chord.right) / 2
        middle = curve.at(split)
        first = _Chord(chord.start, middle, chord.left, split, deviation, guard)
        status = self._classify(first, curve, deviation, guard, x, y, depth + 1)
        if status == _HIT:
            return _HIT
        self.charge(1)
        self.poll()
        second = _Chord(middle, chord.end, split, chord.right, deviation, guard)
        return max(status, self._classify(second, curve, deviation, guard, x, y, depth + 1))

    def _spans(self, chord, guard):
        """Clip the inflated finite chord, including both endcaps, to the grid."""
        self.charge(1)
        ax, ay, _ = chord.start
        bx, by, _ = chord.end
        # Use additional slack in the clipping arithmetic. Classification
        # still uses the original radius, with its guarded distance bounds.
        pad = self.radius + chord.margin + guard
        if max(ax, bx) + pad < self.xs[0] or min(ax, bx) - pad > self.xs[-1]:
            return
        first = bisect_left(self.ys, min(ay, by) - pad)
        stop = bisect_right(self.ys, max(ay, by) + pad)
        for row in range(first, stop):
            self.charge(1)
            self.poll()
            py = self.ys[row] - ay
            if chord.vy:
                p, q = (py - pad) / chord.vy, (py + pad) / chord.vy
                t0, t1 = max(0., min(p, q)), min(1., max(p, q))
                if t1 < t0:
                    continue
                xa, xb = ax + t0 * chord.vx, ax + t1 * chord.vx
            else:
                xa, xb = ax, bx
            left = bisect_left(self.xs, min(xa, xb) - pad)
            right = bisect_right(self.xs, max(xa, xb) + pad)
            self.charge(right - left)
            if left < right:
                yield row, left, right

    def lowerings(self, curve, start, end, cells, height):
        """Yield strictly increasing IDs for proven hits that lower a center."""
        count = curve.intervals(self.epsilon)
        self.intervals += count
        if count > _ARC_INTERVAL_LIMIT or self.intervals > _STUDY_INTERVAL_LIMIT:
            raise ValueError("XY arc subdivision limit exceeded. Choose a coarser interval or a smaller study.")
        deviation = (max(curve.r0, curve.r1) * curve.sweep**2
                     + 2 * abs((curve.r1 - curve.r0) * curve.sweep)) / 8
        # Allow rounding in Curve.at, stored versus evaluated endpoints,
        # grid-center coordinates, projection and distance at coordinate scale.
        # The absolute allowance also bounds loss from subtracting near a center.
        scale = max(1., abs(curve.u), abs(curve.v), curve.r0, curve.r1, self.radius,
                    abs(self.xs[0]), abs(self.xs[-1]), abs(self.ys[0]), abs(self.ys[-1]))
        guard = 64 * ulp(scale)
        columns = len(self.xs)
        unresolved = 0
        point, left = start, 0.
        for i in range(1, count + 1):
            self.charge(1)
            self.poll()
            right = i / count
            following = end if i == count else curve.at(right)
            chord = _Chord(point, following, left, right, deviation, guard)
            point, left = following, right
            for row, first, stop in self._spans(chord, guard):
                base = row * columns
                y = self.ys[row]
                for column in range(first, stop):
                    if (column - first) % 128 == 0:
                        self.poll()
                    index = base + column
                    old = self.mask[index]
                    if old == _HIT or cells[index] <= height:
                        continue
                    status = self._classify(chord, curve, deviation, guard, self.xs[column], y)
                    if status <= old:
                        continue
                    if not old:
                        if not self.right[row]:
                            self.touched.append(row)
                        self.left[row] = min(self.left[row], column)
                        self.right[row] = max(self.right[row], column + 1)
                    self.mask[index] = status
                    unresolved += (status == _UNCERTAIN) - (old == _UNCERTAIN)
        # An unresolved chord is only decisive after checking the entire
        # union. Another interval can prove that the same center is hit.
        if unresolved:
            raise ValueError("An XY arc sample is unresolved at the cutter boundary.")
        self.charge(len(self.touched))
        for row in sorted(self.touched):
            first, stop = self.left[row], self.right[row]
            self.charge(stop - first)
            self.poll()
            base = row * columns
            for column in range(first, stop):
                if (column - first) % 128 == 0:
                    self.poll()
                index = base + column
                if self.mask[index] == _HIT:
                    self.mask[index] = _MISS
                    yield index
            self.left[row], self.right[row] = columns, 0
        self.touched.clear()
