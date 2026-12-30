"""Run standalone on macOS with Metal and Swift.

python3 -IB tests/stock_metal.py
"""

import argparse
from dataclasses import dataclass, replace
import json
from math import cos, sin, tau
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

from schema import validate
from studio.camera import Camera


RING = validate(
    dict(
        kind="flange",
        diameter=100,
        thickness=4,
        bore_diameter=18,
        bolt_circle=80,
        bolt_count=16,
        hole_diameter=5,
    )
)
FLANGE = validate(
    dict(
        kind="flange",
        diameter=104,
        thickness=6,
        bore_diameter=44,
        bolt_circle=80,
        bolt_count=5,
        hole_diameter=6,
    )
)
PLATE = validate(
    dict(
        kind="plate",
        length=100,
        width=60,
        thickness=8,
        corner_radius=6,
        hole_diameter=5,
        inset_x=10,
        inset_y=10,
    )
)
SLOT = validate(dict(PLATE, slot_length=36, slot_width=10))
SLOT_ONLY = validate(
    dict(kind="plate", length=120, width=72, thickness=8, corner_radius=6, slot_length=52, slot_width=14)
)
ANGLE = validate(dict(kind="angle", length=80, width=40, height=50, thickness=6, hole_diameter=6, inset_x=12))
DEEP = validate(dict(kind="flange", diameter=55, thickness=180, bore_diameter=2))
DEEP_SLOT = validate(dict(kind="plate", length=60, width=40, thickness=180, slot_length=20, slot_width=2))


class MetalUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Frame:
    camera: Camera
    lens: list

    @classmethod
    def make(cls, spec, view="Top", stock=None):
        camera = Camera()
        camera.reset("Top" if view == "Below" else view, spec["kind"])
        if view == "Below":
            camera.el = -90
        lens = camera.lens(spec, 320, 256, quality=False, grid=False, stock=stock)
        assert len(lens) == 40
        return cls(camera, lens)

    @property
    def size(self):
        width, height = self.lens[:2]
        return width * height * 4

    def pixel(self, image, point):
        width, height = self.lens[:2]
        eye = self.lens[4:7]
        scale = width / self.lens[7]
        delta = tuple(value - origin for value, origin in zip(point, eye))
        right, up, _ = self.camera.axes()
        x = round(width / 2 + scale * sum(v * d for v, d in zip(right, delta)) - 0.5)
        y = round(height / 2 - scale * sum(v * d for v, d in zip(up, delta)) - 0.5)
        assert 0 <= x < width and 0 <= y < height, (point, x, y)
        offset = 4 * (width * y + x)
        return tuple(image[offset : offset + 4])


def build(work, environment):
    binary = work / "Display"
    subprocess.run(
        [
            "/usr/bin/nice",
            "-n",
            "10",
            "/usr/bin/swiftc",
            "-module-cache-path",
            str(work / "ModuleCache"),
            str(ROOT / "studio/Display.swift"),
            "-o",
            str(binary),
        ],
        cwd=work,
        env=environment,
        timeout=120,
        check=True,
    )
    return binary


def render(binary, shader, frames, environment):
    payload = b"".join(json.dumps(frame.lens).encode("ascii") + b"\n" for frame in frames.values())
    result = subprocess.run(
        [str(binary), str(shader)],
        input=payload,
        capture_output=True,
        cwd=binary.parent,
        env=environment,
        timeout=30,
    )
    if result.returncode:
        if result.stderr.strip().splitlines()[-1:] == [b"device"]:
            raise MetalUnavailable
        raise RuntimeError(
            f"Display failed for {shader.name}. {result.stderr.decode(errors='replace').strip()}"
        )
    assert len(result.stdout) == sum(frame.size for frame in frames.values()), "Incomplete Display frames"
    start = 0
    images = {}
    for key, frame in frames.items():
        images[key] = result.stdout[start : start + frame.size]
        start += frame.size
    return images


def check_shaded(binary, shader, environment):
    frames = {
        "design": Frame.make(FLANGE, "Iso"),
        "unresolved": Frame.make(FLANGE, "Iso", (0b111110, None, 0)),
        "partial": Frame.make(FLANGE, "Iso", (0b111110, 0, 0.62)),
        "complete": Frame.make(FLANGE, "Iso", (0b111111, None, 0)),
        "slot": Frame.make(SLOT, "Iso"),
        "slot_blank": Frame.make(SLOT, "Iso", (0, None, 0)),
        "slot_partial": Frame.make(SLOT, "Iso", (0, 0, 0.5)),
        "slot_through": Frame.make(SLOT, "Iso", (1, None, 0)),
        "slot_complete": Frame.make(SLOT, "Iso", (0b11111, None, 0)),
        "angle": Frame.make(ANGLE, "Iso"),
        "angle_stock": Frame.make(ANGLE, "Iso", (0, 0, 0.5)),
    }
    # Feed stale payloads with mode disabled to exercise the shader's design branch.
    payload = frames["partial"].lens.copy()
    payload[3] = 0
    frames["design_stale"] = replace(frames["partial"], lens=payload)
    slot_payload = frames["slot_partial"].lens.copy()
    slot_payload[3] = 0
    frames["slot_stale"] = replace(frames["slot_partial"], lens=slot_payload)
    images = render(binary, shader, frames, environment)
    assert images["design"] == images["design_stale"], "Stock fields changed the disabled branch"
    assert images["slot"] == images["slot_stale"], "Stock fields changed the slotted design branch"
    assert images["angle"] == images["angle_stock"], "Stock mode changed an angle bracket"
    assert len({images[key] for key in ("unresolved", "partial", "complete")}) == 3
    assert len({images[key] for key in ("slot_blank", "slot_partial", "slot_through", "slot_complete")}) == 4
    assert images["slot_blank"] != images["slot"] and images["slot_partial"] != images["slot"]
    print("PASS shaded design, unresolved center, partial, slotted and complete states")


def depth_shader(shader, work):
    # Keep the production camera, rays and geometry, and expose the hit height
    # instead of its color. This avoids lighting-dependent pixel thresholds.
    source = shader.read_text(encoding="utf-8")
    anchor = "return grade(lit*s.lights.z);"
    if source.count(anchor) != 1:
        raise RuntimeError("Update the hit-height probe to match the shader's final shading return.")
    marker = "return float3(saturate(p.z/s.plate.z),32.f/255.f,79.f/255.f);"
    probe = work / "hit-height.metal"
    probe.write_text(source.replace(anchor, marker), encoding="utf-8")
    return probe


def check_depths(binary, shader, environment):
    sparse = (1 << 1) | (1 << 6) | (1 << 12) | (1 << 16)
    mounts = (1 << 1) | (1 << 3)
    frames = {
        "ring_design": Frame.make(RING),
        "ring_blank": Frame.make(RING, stock=(0, None, 0)),
        "ring_sparse": Frame.make(RING, stock=(sparse, None, 0)),
        "ring_active": Frame.make(RING, stock=(1 << 2, 4, 0.25)),
        "center_zero": Frame.make(RING, stock=(sparse, 0, 0)),
        "center_partial": Frame.make(RING, stock=(sparse, 0, 0.37)),
        "center_full": Frame.make(RING, stock=(sparse, 0, 1)),
        "center_complete": Frame.make(RING, stock=(sparse | 1, None, 0)),
        "center_below": Frame.make(RING, "Below", (sparse, 0, 0.37)),
        "plate": Frame.make(PLATE, stock=(mounts, 2, 0.51)),
        "plate_below": Frame.make(PLATE, "Below", (mounts, 2, 0.51)),
        "plate_blank": Frame.make(PLATE, stock=(0, None, 0)),
        "plate_unused": Frame.make(PLATE, stock=(1 | (1 << 16), 0, 0.8)),
        "flange_unresolved": Frame.make(FLANGE, stock=(0b111110, None, 0)),
        "flange_partial": Frame.make(FLANGE, "Iso", (0b111110, 0, 0.62)),
        "flange_complete": Frame.make(FLANGE, "Iso", (0b111111, None, 0)),
        "deep_floor": Frame.make(DEEP, stock=(0, 0, 0.94)),
        "deep_through": Frame.make(DEEP, stock=(1, None, 0)),
        "slot_only_design": Frame.make(SLOT_ONLY),
        "slot_only_blank": Frame.make(SLOT_ONLY, stock=(0, None, 0)),
        "slot_only_unused": Frame.make(SLOT_ONLY, stock=(0b11110 | (1 << 16), 1, 0.6)),
        "slot_only_zero": Frame.make(SLOT_ONLY, stock=(0, 0, 0)),
        "slot_only_partial": Frame.make(SLOT_ONLY, stock=(0, 0, 0.37)),
        "slot_only_below": Frame.make(SLOT_ONLY, "Below", (0, 0, 0.37)),
        "slot_only_full": Frame.make(SLOT_ONLY, stock=(0, 0, 1)),
        "slot_only_complete": Frame.make(SLOT_ONLY, stock=(1, None, 0)),
        "slot_only_complete_below": Frame.make(SLOT_ONLY, "Below", (1, None, 0)),
        "slot_only_iso_partial": Frame.make(SLOT_ONLY, "Iso", (0, 0, 0.38)),
        "slot_only_iso_complete": Frame.make(SLOT_ONLY, "Iso", (1, None, 0)),
        "slot_plate_partial": Frame.make(SLOT, stock=(mounts, 0, 0.51)),
        "slot_plate_below": Frame.make(SLOT, "Below", (mounts, 0, 0.51)),
        "slot_plate_hole": Frame.make(SLOT, stock=(1 | (1 << 1), 2, 0.25)),
        "deep_slot_floor": Frame.make(DEEP_SLOT, stock=(0, 0, 0.94)),
        "deep_slot_through": Frame.make(DEEP_SLOT, stock=(1, None, 0)),
    }
    images = render(binary, shader, frames, environment)

    def expect(key, point, fraction):
        red, green, blue, alpha = frames[key].pixel(images[key], point)
        assert alpha == 255, (key, point)
        height = red / 255 if (green, blue) == (32, 79) else None
        if fraction is None:
            assert height is None, (key, point, "Expected clear ray", height)
        else:
            assert height is not None and abs(height - fraction) <= 1.6 / 255, (key, point, fraction, height)

    for index in range(16):
        angle = tau * index / 16
        point = (40 * cos(angle), 40 * sin(angle), 4)
        expect("ring_design", point, None)
        expect("ring_blank", point, 1)
        expect("ring_sparse", point, None if sparse & (1 << (index + 1)) else 1)
        expect("ring_active", point, None if index == 1 else 0.75 if index == 3 else 1)

    expect("ring_design", (0, 0, 4), None)
    expect("ring_sparse", (0, 0, 4), 1)
    expect("center_partial", (0, 0, 4), 0.63)
    expect("center_below", (0, 0, 0), 0)
    expect("center_complete", (0, 0, 4), None)
    assert images["center_zero"] == images["ring_sparse"], "Zero-depth cut changed the stock"
    assert images["center_full"] == images["center_complete"], "Full-depth cut left a bottom"

    for bit, (x, y) in enumerate(((-40, -20), (-40, 20), (40, -20), (40, 20)), 1):
        if mounts & (1 << bit):
            expect("plate", (x, y, 8), None)
            expect("plate_below", (x, y, 0), None)
        else:
            expect("plate", (x, y, 8), 0.49 if bit == 2 else 1)
            expect("plate_below", (x, y, 0), 0)
    assert images["plate_blank"] == images["plate_unused"], "Invalid plate bore bits changed the stock"

    expect("flange_unresolved", (0, 0, 6), 1)
    expect("flange_partial", (0, 0, 6 * 0.38), 0.38)
    expect("flange_complete", (0, 0, 6 * 0.38), None)
    expect("deep_floor", (0, 0, 180), 0.06)
    expect("deep_through", (0, 0, 180), None)

    assert images["slot_only_blank"] == images["slot_only_unused"], "Unused bits changed slot-only stock"
    assert images["slot_only_zero"] == images["slot_only_blank"], "Zero-depth slot changed blank stock"
    assert images["slot_only_full"] == images["slot_only_complete"], "Full-depth slot left a floor"
    for point in ((0, 0, 8), (-18, 4, 8), (18, -4, 8), (-23, 0, 8), (23, 0, 8)):
        expect("slot_only_design", point, None)
        expect("slot_only_blank", point, 1)
        expect("slot_only_partial", point, 0.63)
        expect("slot_only_complete", point, None)
    # Points inside the 52x14 bounding box but outside the R7 end half-circles must stay solid.
    for corner in ((-25, 6, 8), (25, -6, 8)):
        expect("slot_only_design", corner, 1)
        expect("slot_only_partial", corner, 1)
        expect("slot_only_complete", corner, 1)
    for point in ((0, 0, 0), (-23, 0, 0), (23, 0, 0)):
        expect("slot_only_below", point, 0)
        expect("slot_only_complete_below", point, None)
    expect("slot_only_iso_partial", (0, -1.0, 8 * 0.62), 0.62)
    expect("slot_only_iso_complete", (0, -1.0, 8 * 0.62), None)

    for point in ((0, 0, 8), (-16, 0, 8), (16, 0, 8)):
        expect("slot_plate_partial", point, 0.49)
        expect("slot_plate_hole", point, None)
    for corner in ((-17.5, 4.5, 8), (17.5, -4.5, 8)):
        expect("slot_plate_partial", corner, 1)
        expect("slot_plate_hole", corner, 1)
    expect("slot_plate_below", (0, 0, 0), 0)
    for bit, (x, y) in enumerate(((-40, -20), (-40, 20), (40, -20), (40, 20)), 1):
        if mounts & (1 << bit):
            expect("slot_plate_partial", (x, y, 8), None)
            expect("slot_plate_below", (x, y, 0), None)
        else:
            expect("slot_plate_partial", (x, y, 8), 1)
            expect("slot_plate_below", (x, y, 0), 0)
        expect("slot_plate_hole", (x, y, 8), None if bit == 1 else 0.75 if bit == 2 else 1)

    for point in ((0, 0, 180), (-9, 0, 180), (9, 0, 180)):
        expect("deep_slot_floor", point, 0.06)
        expect("deep_slot_through", point, None)
    print("PASS flange, plate and slot bit order, obround ends, underside, floors and deep narrow slot")


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    if sys.platform != "darwin":
        print("SKIP stock Metal integration requires macOS.")
        return 0
    if not __debug__:
        raise RuntimeError("Run this check with assertions enabled.")
    shader = ROOT / "studio/Viewport.metal"
    with TemporaryDirectory(prefix="qcam-stock-metal-") as directory:
        work = Path(directory)
        home, temp = work / "home", work / "tmp"
        home.mkdir(mode=0o700)
        temp.mkdir(mode=0o700)
        environment = dict(
            HOME=str(home), TMPDIR=str(temp), PATH="/usr/bin:/bin:/usr/sbin:/sbin", LANG="en_US.UTF-8"
        )
        binary = build(work, environment)
        try:
            check_shaded(binary, shader, environment)
            check_depths(binary, depth_shader(shader, work), environment)
        except MetalUnavailable:
            print("SKIP no Metal device is available.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
