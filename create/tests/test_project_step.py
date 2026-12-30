"""Small round-trip fixtures for the concept assembly STEP exporter."""

from hashlib import sha256
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import project
from tools import project_step


@unittest.skipUnless(project.has_step(), "The pinned STEP kernel is unavailable")
class ProjectStepTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="qcam-project-step-test-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def _scene(self):
        from studio.assemblies.scene import Scene

        scene = Scene()
        scene.add("Frame", "Repeated name", "silver", scene.box((20, 10, 4)), (2, 3, 10))
        scene.add("Panel", "Perforated plate", "orange", scene.cyl(8, 3, bore=4), (40, 0, 10), (90, 0, 0))
        intrinsic = scene.move(scene.box((9, 5, 3)), (2, -3, 1))
        scene.add("Frame", "Repeated name", "slate", intrinsic, (0, 25, 15), (0, 90, 0))
        scene.add("Panel", "Reused primitive", "blue", scene.box((20, 10, 4)), (40, 30, 12))
        return scene

    def test_real_xcaf_roundtrip_preserves_groups_labels_colors_and_located_solids(self):
        from OCP.BRepCheck import BRepCheck_Analyzer
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.STEPControl import STEPControl_Reader
        from OCP.TopAbs import TopAbs_SOLID
        from OCP.TopExp import TopExp_Explorer

        result = project_step.export_scene("robot", "Assembly test fixture", self._scene(), self.root)
        file = self.root / result["file"]
        self.assertEqual(result["groups"], ["Frame", "Panel"])
        self.assertEqual(result["solids"], 4)
        self.assertEqual(
            [row["step_label"] for row in result["components"]],
            ["001 Repeated name", "002 Perforated plate", "003 Repeated name", "004 Reused primitive"],
        )
        self.assertEqual(result["sha256"], sha256(file.read_bytes()).hexdigest())
        self.assertNotIn(str(self.root).encode(), file.read_bytes())
        self.assertAlmostEqual(result["total_component_volume_mm3"], 1600 + 144 * math.pi + 135)
        self.assertEqual(result["components"][1]["position_mm"], [40, 0, 10])
        for got, wanted in zip(result["components"][1]["step_bounds_mm"], [32, -1.5, 2, 48, 1.5, 18]):
            self.assertAlmostEqual(got, wanted, delta=1e-7)
        reader = STEPControl_Reader()
        self.assertEqual(reader.ReadFile(str(file)), IFSelect_RetDone)
        self.assertEqual(reader.TransferRoots(), 1)
        solids = TopExp_Explorer(reader.OneShape(), TopAbs_SOLID)
        count = 0
        while solids.More():
            self.assertTrue(BRepCheck_Analyzer(solids.Current()).IsValid())
            solids.Next()
            count += 1
        self.assertEqual(count, 4)

    def test_repeatable_readback_in_independent_directories_and_refuses_to_overwrite(self):
        left, right = self.root / "left", self.root / "right"
        left.mkdir()
        right.mkdir()
        first = project_step.export_scene("robot", "Fixture", self._scene(), left)
        second = project_step.export_scene("robot", "Fixture", self._scene(), right)
        self.assertEqual(sha256((left / "robot.step").read_bytes()).hexdigest(), first["sha256"])
        self.assertEqual(sha256((right / "robot.step").read_bytes()).hexdigest(), second["sha256"])
        # OCCT can reorder independent style records around the same CAD bodies.
        self.assertEqual(
            {key: value for key, value in first.items() if key != "sha256"},
            {key: value for key, value in second.items() if key != "sha256"},
        )
        with self.assertRaises(FileExistsError):
            project_step.export_scene("robot", "Other", self._scene(), left)
        with self.assertRaises(FileExistsError):
            project_step.export_projects(left)
        self.assertEqual(sha256((left / "robot.step").read_bytes()).hexdigest(), first["sha256"])

    def test_rejects_a_same_volume_body_with_the_wrong_position(self):
        from studio.assemblies.scene import Scene

        scene = self._scene()
        _, placed = project_step._assemble(scene, "Fixture")
        item = placed[0]
        shifted = Scene.move(item.solid, (0.2, 0, 0))
        with self.assertRaisesRegex(ValueError, "changed bounds, centroid or placement"):
            project_step._matching_solid(item, shifted, item.location)

    def test_failed_review_removes_only_reserved_output_directory(self):
        destination = self.root / "new"
        kept = self.root / "unrelated.step"
        kept.write_bytes(b"preserve this file")

        def build(name, stage):
            if name == "robot":
                (stage / "robot.step").write_bytes(b"partial fixture")
                return {"file": "robot.step"}
            raise ValueError("No valid readback")

        with patch.object(project_step, "_build_project", side_effect=build):
            with self.assertRaisesRegex(ValueError, "No valid readback"):
                project_step.export_projects(destination)
        self.assertFalse(destination.exists())
        self.assertEqual(kept.read_bytes(), b"preserve this file")


if __name__ == "__main__":
    unittest.main()
