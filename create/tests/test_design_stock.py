"""Exercise the manual-design stock bridge without a UI or machine program."""

from copy import deepcopy
from hashlib import sha256
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import design_plan
import project
from studio import design_build, design_stock, drawing_stock, stockmesh


PAD = dict(op="pad", shape="rectangle", x=0, y=0, width=100, height=60, radius=6, angle=0, z=0, depth=8)
HOLES = dict(
    op="through",
    shape="circle",
    x=-40,
    y=-20,
    diameter=6,
    pattern=dict(kind="grid", rows=2, columns=2, dx=80, dy=40),
)
SLOT = dict(op="through", shape="slot", x=0, y=0, length=44, width=10, angle=0)


def design(*features):
    return design_plan.validate(dict(format="qcam.design/1", units="mm", features=list(features)))


def cap_contains(mesh, z, point):
    x, y = point
    for face in mesh:
        if any(vertex[2] != z for vertex in face):
            continue
        signs = []
        for a, b in zip(face, face[1:] + face[:1]):
            signs.append((b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0]))
        if min(signs) >= 0 or max(signs) <= 0:
            return True
    return False


def stock_volume(mesh):
    def six_tetrahedron(a, b, c):
        bx, by, bz = b
        cx, cy, cz = c
        cross = by * cz - bz * cy, bz * cx - bx * cz, bx * cy - by * cx
        return math.fsum(x * y for x, y in zip(a, cross))

    return math.fsum(six_tetrahedron(*face) for face in mesh) / 6


class ProjectionTests(unittest.TestCase):
    def test_grid_and_independent_holes_share_the_canonical_outline(self):
        grid = design(PAD, HOLES, SLOT)
        exploded = design(PAD, SLOT, *design_plan.instances(HOLES)[::-1])
        self.assertEqual(design_stock.project(grid), design_stock.project(exploded))
        self.assertEqual(
            design_stock.project(grid),
            dict(
                kind="plate",
                length=100,
                width=60,
                thickness=8,
                corner_radius=6,
                hole_diameter=6,
                inset_x=10,
                inset_y=10,
                slot_length=44,
                slot_width=10,
            ),
        )

    def test_cardinal_rotation_and_radial_pattern(self):
        pad = dict(PAD, width=60, height=100, angle=270)
        pattern = dict(kind="radial", count=4)
        holes = dict(HOLES, x=20, y=20, pattern=pattern)
        part = design_stock.project(design(pad, holes))
        self.assertEqual((part["length"], part["width"]), (100, 60))
        self.assertEqual((part["inset_x"], part["inset_y"]), (30, 10))

    def test_refuses_valid_manual_histories_outside_the_stock_domain(self):
        poly = {key: PAD[key] for key in ("op", "z", "depth")}
        poly.update(shape="polygon", points=[[-50, -30], [50, -30], [50, 30], [-50, 30]])
        distinct = design_plan.instances(HOLES)
        for label, features in {
            "arbitrary outline": (poly, SLOT),
            "rotated pad": (dict(PAD, angle=45), SLOT),
            "translated pad": (dict(PAD, x=1), HOLES),
            "added boss": (PAD, dict(PAD, z=8, width=30, height=20), HOLES),
            "blind slot": (PAD, dict(SLOT, op="pocket", z=8, depth=3)),
            "off-axis slot": (PAD, dict(SLOT, angle=90)),
            "shifted slot": (PAD, dict(SLOT, y=1)),
            "too-small slot": (PAD, dict(SLOT, width=0.5)),
            "edge-touching slot": (PAD, dict(SLOT, length=100)),
            "missing hole": (PAD, *distinct[:3]),
            "repeated hole": (PAD, *distinct[:3], distinct[0]),
            "shifted hole": (PAD, *distinct[:3], dict(distinct[3], x=39)),
            "mixed diameters": (PAD, *distinct[:3], dict(distinct[3], diameter=5)),
            "plain blank": (PAD,),
        }.items():
            with self.subTest(label=label):
                plan = design(*features)
                with self.assertRaises(ValueError):
                    design_stock.project(plan)


@unittest.skipUnless(project.has_step(), "The pinned optional STEP kernel is unavailable")
class VerifiedDesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = TemporaryDirectory(prefix="qcam-design-stock-test-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.base = Path(cls.temporary.name)
        cls.plan = design(PAD, HOLES, SLOT)
        cls.revised = design(PAD, dict(HOLES, x=-38, pattern=dict(HOLES["pattern"], dx=76)), SLOT)
        cls.receipt, cls.step, cls.mesh, cls.model = cls.build(cls.plan, "first")
        cls.new_receipt, cls.new_step, cls.new_mesh, _ = cls.build(cls.revised, "second")
        cls.source = design_stock.bind(cls.plan, cls.receipt, step=cls.step, mesh=cls.mesh)

    @classmethod
    def build(cls, plan, name):
        folder = cls.base / name
        folder.mkdir()
        wire = json.dumps(design_build.build(plan, folder), allow_nan=False).encode()
        receipt = design_build.verify(wire, plan, folder)
        return receipt, (folder / "model.step").read_bytes(), (folder / "part.mesh").read_bytes(), folder

    def test_final_exact_material_equals_canonical_plate(self):
        import design_solid
        import exact

        target = exact._plate(self.source.spec)
        _, reference = design_solid._measure(target)
        reopened, seen = design_solid._readback(target, self.model / "model.step", reference)
        self.assertAlmostEqual(seen["volume_mm3"], self.source.drawing()["finished_mm3"], places=6)
        self.assertEqual(exact._verify(reopened, self.source.spec)["solids"], 1)

    def test_blank_partial_and_finished_material_in_real_stock_mesh(self):
        plan = self.source.drawing()
        self.assertEqual([row["bit"] for row in plan["steps"]], [0, 1, 2, 3, 4])
        blank, half, finished = [drawing_stock.frame(plan, progress) for progress in (0, 0.5, 5)]
        meshes = [
            stockmesh.triangles(self.source.spec, state["mask"], state["active_bit"], state["fraction"])
            for state in (blank, half, finished)
        ]
        self.assertTrue(cap_contains(meshes[0], 8, (0, 0)))
        self.assertTrue(cap_contains(meshes[1], 4, (0, 0)))
        self.assertTrue(cap_contains(meshes[1], 0, (0, 0)))
        self.assertFalse(cap_contains(meshes[1], 8, (0, 0)))
        self.assertTrue(cap_contains(meshes[1], 8, (-40, -20)))
        for point in ((0, 0), (-40, -20), (-40, 20), (40, -20), (40, 20)):
            self.assertFalse(cap_contains(meshes[2], 0, point))
            self.assertFalse(cap_contains(meshes[2], 8, point))
        expected_slot = 8 * (340 + math.pi * 25)
        measured = [stock_volume(model) for model in meshes]
        self.assertAlmostEqual(blank["removed_mm3"], 0)
        self.assertAlmostEqual(half["removed_mm3"], expected_slot / 2)
        self.assertAlmostEqual(finished["removed_mm3"], expected_slot + 4 * math.pi * 9 * 8)
        partial_budget = 0.025 * math.pi * 10 * 4
        full_budget = 0.025 * math.pi * (10 + 4 * 6) * 8
        self.assertAlmostEqual(measured[0] - measured[1], expected_slot / 2, delta=partial_budget)
        self.assertAlmostEqual(measured[0] - measured[2], finished["removed_mm3"], delta=full_budget)
        self.assertEqual(finished["remaining_stock_mm3"], plan["finished_mm3"])

    def test_same_bounds_and_volume_from_different_opening_centers_are_stale(self):
        self.assertEqual(self.receipt["geometry"]["bounds_mm"], self.new_receipt["geometry"]["bounds_mm"])
        self.assertAlmostEqual(
            self.receipt["geometry"]["volume_mm3"], self.new_receipt["geometry"]["volume_mm3"]
        )
        self.assertTrue(self.source.current(self.plan, self.receipt, step=self.step, mesh=self.mesh))
        for plan, receipt, step, mesh in (
            (self.plan, self.receipt, self.new_step, self.mesh),
            (self.plan, self.receipt, self.step, self.new_mesh),
            (self.revised, self.receipt, self.step, self.mesh),
            (self.revised, self.new_receipt, self.new_step, self.new_mesh),
        ):
            with self.subTest(plan=sha256(design_plan.dumps(plan)).hexdigest()):
                self.assertFalse(self.source.current(plan, receipt, step=step, mesh=mesh))

    def test_maximum_blank_allows_kernel_roundoff(self):
        plan = design(dict(PAD, width=500, height=500, depth=500, radius=0), SLOT)
        receipt, step, mesh, _ = self.build(plan, "largest")
        source = design_stock.bind(plan, receipt, step=step, mesh=mesh)
        self.assertEqual(source.drawing()["blank_mm3"], 500**3)

    def test_disagreed_and_malformed_stages_are_refused(self):
        for value in (math.nan, math.inf, False, self.receipt["stages"][1]["volume_mm3"] - 0.001):
            with self.subTest(value=value):
                changed = deepcopy(self.receipt)
                changed["stages"][1]["volume_mm3"] = value
                self.assertFalse(self.source.current(self.plan, changed, step=self.step, mesh=self.mesh))
        changed = deepcopy(self.receipt)
        changed["geometry"]["bounds_mm"][2] = -0.01
        self.assertFalse(self.source.current(self.plan, changed, step=self.step, mesh=self.mesh))
        with self.assertRaises(ValueError):
            self.source.coverage({}, library_sha256="0" * 64)


if __name__ == "__main__":
    unittest.main()
