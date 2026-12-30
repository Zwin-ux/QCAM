"""Shared camera and feature coordinates for the interactive view."""

from dataclasses import dataclass
import math

from studio import projection

ANGLES = {"Iso": (-55.0, 33.0), "Top": (-90.0, 90.0), "Front": (-90.0, 0.0), "Right": (0.0, 0.0)}


@dataclass
class Camera:
    az: float = -55.0
    el: float = 33.0
    zoom: float = 1.0
    pan: tuple = (0.0, 0.0)

    def reset(self, preset="Iso", kind=None):
        self.az, self.el = ANGLES[preset]
        if preset == "Iso" and kind == "angle":
            self.az = 127.0
        self.zoom, self.pan = 1.0, (0.0, 0.0)

    def orbit(self, x, y):
        self.az = (self.az + x + 180) % 360 - 180
        self.el = min(90.0, max(-90.0, self.el + y))

    def slide(self, dx, dy, width, height):
        self.pan = (
            min(0.48 * width, max(-0.48 * width, self.pan[0] + dx)),
            min(0.48 * height, max(-0.48 * height, self.pan[1] + dy)),
        )

    def magnify(self, mult):
        self.zoom = min(6, max(0.28, mult * self.zoom))

    def axes(self):
        theta, phi = math.radians(self.az), math.radians(self.el)
        a, b, c, d = math.cos(theta), math.sin(theta), math.cos(phi), math.sin(phi)
        return (-b, a, 0.0), (-a * d, -b * d, c), (a * c, b * c, d)

    def span(self, model, w, h):
        return projection.frame(model, w, h, self.az, self.el, self.zoom, self.pan)

    def lens(self, model, w, h, quality=True, grid=True, cobalt=False, ratio=1.0, *, stock=None):
        target, span = self.span(model, w, h)
        right, _, toward = self.axes()
        length = model.get("length", model.get("diameter"))
        scale = math.sqrt(
            length * length + model.get("width", length) ** 2 + model.get("height", model["thickness"]) ** 2
        )
        eye = [pos + vec * (2 * scale + 10) for pos, vec in zip(target, toward)]
        family = {"plate": 0, "flange": 1, "angle": 2}[model["kind"]]
        values = [
            model.get(k, 0)
            for k in (
                "width",
                "thickness",
                "corner_radius",
                "hole_diameter",
                "inset_x",
                "inset_y",
                "height",
                "slot_length",
                "slot_width",
                "bore_diameter",
                "bolt_circle",
                "bolt_count",
            )
        ]
        factor = min(max(1.0, ratio) if quality else 0.82, 2500 / max(w, h))
        width, height = max(1, round(factor * w)), max(1, round(factor * h))
        # The display protocol has 40 finite floats. These four slots are zero in design mode.
        mask, active, fraction = (0, None, 0.0) if stock is None else stock
        return [
            width,
            height,
            6 if quality else 1,
            int(stock is not None),
            *eye,
            span,
            *target,
            fraction,
            0,
            0,
            0 if active is None else active + 1,
            mask,
            family,
            int(cobalt),
            1,
            -max(0.55, scale * 0.011),
            int(quality),
            int(grid),
            *right[:2],
            length,
            *values,
            -0.54,
            1.11,
            1,
        ]
