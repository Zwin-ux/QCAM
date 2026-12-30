"""Project framing and group picking in the Metal coordinate system."""

from itertools import product
import math

from studio.camera import Camera


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


class ProjectCamera(Camera):
    def __init__(self, manifest):
        super().__init__(*manifest["view"])
        self.manifest = manifest
        self.selected = 0
        self.isolated = 0
        self.focus_part = False
        self.peer = 0
        self.witness = False
        self.comparison = ()
        self.region = ()
        self.spread = 0.0
        self.grid = True
        self.sources = []
        for i, body in enumerate(manifest["bodies"], 1):
            box = body["box"]
            corners = tuple(product(*zip(box[:3], box[3:])))
            self.sources.append((i, body["group"] + 1, body["explode"], corners))

    @property
    def component(self):
        return self.manifest["editable"]["id"] + 1

    def home(self):
        self.az, self.el = self.manifest["view"]
        self.fit()

    def fit(self):
        self.region = ()
        self.pan = (0.0, 0.0)
        self.zoom = 1.0

    def frame_region(self, boxes):
        """Fit the change in the image plane. Keep full assembly depth for clipping."""
        points = []
        for box in boxes:
            if box is None:
                continue
            if (
                len(box) != 6
                or not all(type(n) in (int, float) and math.isfinite(n) for n in box)
                or any(a >= b for a, b in zip(box, box[3:]))
            ):
                raise ValueError("Invalid region bounds.")
            points.extend(product(*zip(box[:3], box[3:])))
        self.fit()
        self.region = tuple(points)

    def pick(self, number):
        if type(number) is not int or not 0 <= number <= len(self.manifest["groups"]):
            raise ValueError("Choose a project group.")
        self.peer, self.witness = 0, False
        self.selected = number
        if self.focus_part or self.isolated:
            self.isolated = 0
            self.focus_part = False
            self.fit()

    def solo(self, on):
        self.peer, self.witness = 0, False
        self.focus_part = False
        self.isolated = self.selected if on else 0
        self.fit()

    def detail(self):
        self.peer, self.witness = 0, False
        self.focus_part = True
        self.isolated = 0
        self.selected = self.manifest["bodies"][self.component - 1]["group"] + 1
        self.fit()

    def compare(self, box=None):
        # Use the same framing on both sides of a revision toggle.
        self.comparison = tuple(product(*zip(box[:3], box[3:]))) if box else ()

    def study(self, peer, witness=False):
        if type(peer) is not int or not 0 < peer <= len(self.sources) or peer == self.component:
            raise ValueError("Choose another body in this assembly.")
        if self.peer != peer:
            self.home()
        self.selected = self.isolated = 0
        self.focus_part = True
        self.spread = 0
        self.peer = peer
        self.witness = witness

    def corners(self):
        for i, group, (dx, dy, dz), corners in self.sources:
            if self.peer:
                if i not in (self.component, self.peer):
                    continue
            elif (self.isolated and self.isolated != group) or (self.focus_part and i != self.component):
                continue
            if i == self.component:
                corners += self.comparison
            for x, y, z in corners:
                yield x + dx * self.spread, y + dy * self.spread, z + dz * self.spread

    def pack(self, w, h, dpr=1.0, quality=True):
        if w < 1 or h < 1:
            raise ValueError("Empty project view")
        x, y, z = self.axes()
        points = list(self.corners())
        bounds = []
        for axis in (x, y, z):
            values = [dot(p, axis) for p in points]
            bounds.append((min(values), max(values)))
        (left, right), (b, t), (near, far) = bounds
        if self.region:
            # Use both directional envelopes so switching sides cannot move a feature.
            xs = [dot(p, x) for p in self.region]
            ys = [dot(p, y) for p in self.region]
            left, right, b, t = min(xs), max(xs), min(ys), max(ys)
        span = max(right - left, (t - b) * w / h, 0.1 if self.region else 0.0) / (0.87 * self.zoom)
        cx = (right + left) * 0.5 - self.pan[0] * span / w
        cy = (t + b) * 0.5 + self.pan[1] * span / w
        cz = (far + near) * 0.5
        focus = tuple(cx * u + cy * v + cz * a for u, v, a in zip(x, y, z))
        radius = (
            math.sqrt(max((a - cx) ** 2 + (d - cy) ** 2 + (c - cz) ** 2 for a, d, c in product(*bounds)))
            * 1.06
        )
        density = min(
            max(dpr * 1.24, 1.42) if quality else 0.86, 2650 / max(w, h), math.sqrt(4950000 / (w * h))
        )
        return [
            max(1, round(w * density)),
            max(1, round(h * density)),
            span,
            self.spread,
            *focus,
            radius,
            *x,
            self.selected,
            *y,
            -(self.component if self.witness else self.peer) if self.peer else self.isolated,
            *z,
            self.component if self.focus_part else 0,
            int(quality),
            int(self.grid),
            min(p[2] for p in points),
            0,
        ]
