"""Check revision outline geometry without importing Qt."""

import math
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import schema
from studio import marks
from studio.camera import Camera


PLATE = {
    "kind": "plate",
    "length": 100,
    "width": 60,
    "thickness": 8,
    "corner_radius": 6,
    "hole_diameter": 5,
    "inset_x": 10,
    "inset_y": 10,
    "slot_length": 36,
    "slot_width": 10,
}
FLANGE = {
    "kind": "flange",
    "diameter": 120,
    "thickness": 8,
    "bore_diameter": 48,
    "bolt_circle": 94,
    "bolt_count": 8,
    "hole_diameter": 6,
}
ANGLE = {
    "kind": "angle",
    "length": 80,
    "width": 40,
    "height": 50,
    "thickness": 6,
    "hole_diameter": 6,
    "inset_x": 12,
}


def _spec(data, **changes):
    return schema.validate(dict(data, **changes))


def _top(point):
    return point[0], point[1]


def _camera_project(preset):
    camera = Camera()
    camera.reset(preset)
    right, up, _ = camera.axes()

    def project(point):
        return (
            100 + 2 * sum(a * b for a, b in zip(point, right)),
            200 - 2 * sum(a * b for a, b in zip(point, up)),
        )

    return project


class MarksTests(unittest.TestCase):
    def test_same_volume_moved_plate_marks_old_and_new_actual_diameters(self):
        before, after = _spec(PLATE), _spec(PLATE, inset_x=13)
        outlines = marks.projected_marks(_top, before, after)
        self.assertEqual(len(outlines), 8)
        self.assertEqual([item.previous for item in outlines], [True] * 4 + [False] * 4)
        self.assertEqual([item.id for item in outlines[:4]], [item.id for item in outlines[4:]])
        self.assertEqual([item.center for item in outlines[:4]], [(-40, -20), (-40, 20), (40, -20), (40, 20)])
        self.assertEqual([item.center for item in outlines[4:]], [(-37, -20), (-37, 20), (37, -20), (37, 20)])
        for item in outlines:
            self.assertEqual(item.u, (2.5, 0))
            self.assertEqual(item.v, (0, 2.5))

    def test_flange_marks_only_changed_bore_then_new_and_removed_bolts(self):
        before, wider = _spec(FLANGE), _spec(FLANGE, bore_diameter=60)
        outlines = marks.projected_marks(_top, before, wider)
        self.assertEqual(
            outlines,
            [
                marks.Outline("center_bore", True, (0, 0), (24, 0), (0, 24)),
                marks.Outline("center_bore", False, (0, 0), (30, 0), (0, 30)),
            ],
        )
        new_pattern = _spec(wider, bolt_count=12)
        outlines = marks.projected_marks(_top, wider, new_pattern)
        self.assertEqual(sum(item.previous for item in outlines), 4)
        self.assertEqual(len(outlines), 12)
        unmarked = {"center_bore", "bolt_0_1", "bolt_1_4", "bolt_1_2", "bolt_3_4"}
        self.assertFalse(unmarked.intersection(item.id for item in outlines))
        for item in outlines:
            self.assertAlmostEqual(math.hypot(*item.center), 47)
            self.assertAlmostEqual(math.hypot(*item.u), 3)

    def test_angle_projects_actual_entry_faces_in_arbitrary_orientation(self):
        captured = []

        def project(point):
            captured.append(point)
            x, y, z = point
            return 100 + 2 * x + y - z / 2, 75 - y + 3 * z

        before, after = _spec(ANGLE), _spec(ANGLE, thickness=8)
        outlines = marks.projected_marks(project, before, after)
        self.assertEqual(len(outlines), 8)
        self.assertEqual(captured[:3], [(-28, 23, 6), (-25, 23, 6), (-28, 26, 6)])
        self.assertEqual(captured[6:9], [(-28, 0, 28), (-25, 0, 28), (-28, 0, 31)])
        self.assertEqual(captured[12:15], [(-28, 24, 8), (-25, 24, 8), (-28, 27, 8)])
        self.assertEqual(captured[18:21], [(-28, 0, 29), (-25, 0, 29), (-28, 0, 32)])
        for item in outlines:
            self.assertEqual(item.u, (6, 0))
            self.assertEqual(item.v, (3, -3) if item.id.startswith("base_") else (-1.5, 9))

    def test_front_culls_edge_on_plate_and_base_but_keeps_upright_circles(self):
        project = _camera_project("Front")
        self.assertEqual(marks.projected_marks(project, _spec(PLATE), _spec(PLATE, inset_x=13)), [])
        before, after = _spec(ANGLE), _spec(ANGLE, inset_x=14)
        outlines = marks.projected_marks(project, before, after)
        self.assertEqual([item.id for item in outlines], ["upright_neg_x", "upright_pos_x"] * 2)
        for item in outlines:
            self.assertAlmostEqual(math.hypot(*item.u), 6)
            self.assertAlmostEqual(math.hypot(*item.v), 6)
        top = marks.projected_marks(_camera_project("Top"), before, after)
        self.assertEqual([item.id for item in top], ["base_neg_x", "base_pos_x"] * 2)

    def test_near_parallel_radius_vectors_hide_a_subpixel_minor_diameter(self):
        before, after = _spec(FLANGE), _spec(FLANGE, bore_diameter=60)

        def shallow(point):
            return point[0] + point[1], point[1] * 1e-3

        def visible(point):
            return point[0] + point[1], point[1] * 0.05

        self.assertEqual(marks.projected_marks(shallow, before, after), [])
        self.assertEqual(len(marks.projected_marks(visible, before, after)), 2)

    def test_round_marks_ignore_slot_only_and_unchanged_revisions_need_no_projection(self):
        def unexpected(point):
            self.fail(f"Projected an unchanged opening at {point}")

        plate, shorter_slot = _spec(PLATE), _spec(PLATE, slot_length=34)
        self.assertEqual(marks.projected_marks(unexpected, plate, shorter_slot), [])
        self.assertEqual(marks.projected_marks(unexpected, plate, plate), [])
        self.assertEqual(marks.projected_marks(unexpected, None, plate), [])
        self.assertIsNone(marks.draw(None, unexpected, plate, plate))

    def test_slot_resize_projects_true_capsule_at_each_entry_height(self):
        before, after = _spec(PLATE), _spec(PLATE, slot_length=40, slot_width=12, thickness=10)

        def project(point):
            x, y, z = point
            return 2 * x + y - z, -x + 4 * y + z

        outlines = marks.projected_slots(project, before, after)
        self.assertEqual(marks.slot_change(before, after), "changed")
        self.assertEqual(
            outlines,
            [
                marks.SlotOutline("center_slot", True, (-8, 8), (10, -5), (5, 20), 3.6),
                marks.SlotOutline("center_slot", False, (-10, 10), (12, -6), (6, 24), 40 / 12),
            ],
        )

    def test_slot_presence_and_edge_on_projection(self):
        plate, blank = _spec(PLATE), _spec(PLATE, slot_length=0, slot_width=0)
        self.assertEqual(marks.slot_change(blank, plate), "added")
        self.assertEqual(marks.slot_change(plate, blank), "removed")
        self.assertEqual(marks.slot_change(plate, _spec(PLATE, thickness=10)), "changed")
        self.assertIsNone(marks.slot_change(plate, _spec(PLATE, inset_x=12)))
        self.assertIsNone(marks.slot_change(plate, _spec(FLANGE)))
        self.assertEqual([row.previous for row in marks.projected_slots(_top, blank, plate)], [False])
        self.assertEqual([row.previous for row in marks.projected_slots(_top, plate, blank)], [True])
        self.assertEqual(marks.projected_slots(_camera_project("Front"), blank, plate), [])

    def test_angle_only_changed_face_or_actual_entry_outline_is_marked(self):
        before, after = _spec(ANGLE), _spec(ANGLE, width=42)
        project = _camera_project("Front")
        self.assertEqual(marks.projected_marks(project, before, after), [])
        top = marks.projected_marks(_camera_project("Top"), before, after)
        self.assertEqual([row.id for row in top], ["base_neg_x", "base_pos_x"] * 2)
        compensated = _spec(ANGLE, width=38, height=48, thickness=8)
        self.assertEqual(marks.projected_marks(project, before, compensated), [])
        blank = _spec(ANGLE, hole_diameter=0, inset_x=0)
        addition = marks.projected_marks(project, blank, before)
        self.assertEqual([row.id for row in addition], ["upright_neg_x", "upright_pos_x"])
        self.assertFalse(any(row.previous for row in addition))

    def test_draw_slots_use_two_semicircular_arc_ends_in_the_same_camera_transform(self):
        core = SimpleNamespace(
            Qt=SimpleNamespace(NoBrush="no brush", DashLine="dash", SolidLine="solid"), QRectF=lambda *p: p
        )
        circle, prior, current = Mock(), Mock(), Mock()
        gui = SimpleNamespace(
            QPainterPath=Mock(side_effect=[circle, prior, current]),
            QColor=str,
            QPen=lambda *p: p,
            QTransform=Mock(),
        )
        gui.QTransform.side_effect = lambda *values: SimpleNamespace(map=lambda path: values)
        fake_qt = SimpleNamespace(QtCore=core, QtGui=gui)
        painter = Mock()

        def project(point):
            return SimpleNamespace(x=lambda: point[0], y=lambda: point[1])

        with patch.dict(sys.modules, {"PySide6": fake_qt}):
            marks.draw(painter, project, _spec(PLATE), _spec(PLATE, slot_length=40))
        self.assertEqual(gui.QPainterPath.call_count, 3)
        prior.addRoundedRect.assert_called_once_with((-3.6, -1, 7.2, 2), 1, 1)
        current.addRoundedRect.assert_called_once_with((-4, -1, 8, 2), 1, 1)
        self.assertEqual(gui.QTransform.call_args_list, [call(5, 0, 0, 5, 0, 0)] * 2)
        self.assertEqual(
            painter.method_calls[-5:-1],
            [
                call.setPen(("#b56715", 1.65, "dash")),
                call.drawPath((5, 0, 0, 5, 0, 0)),
                call.setPen(("#143ef2", 1.65, "solid")),
                call.drawPath((5, 0, 0, 5, 0, 0)),
            ],
        )

    def test_draw_commands_use_unfilled_amber_then_blue_and_restore_painter(self):
        def tuple_(*values):
            return values

        core = SimpleNamespace(
            Qt=SimpleNamespace(NoBrush="no brush", DashLine="dash", SolidLine="solid"), QRectF=tuple_
        )
        gui = SimpleNamespace(QPainterPath=Mock(), QColor=str, QPen=tuple_, QTransform=Mock())
        gui.QTransform.side_effect = lambda *values: SimpleNamespace(map=lambda circle: values)
        fake_qt = SimpleNamespace(QtCore=core, QtGui=gui)
        painter = Mock()

        def project(point):
            return SimpleNamespace(x=lambda: point[0] + 10, y=lambda: point[1] + 20)

        with patch.dict(sys.modules, {"PySide6": fake_qt}):
            marks.draw(painter, project, _spec(FLANGE), _spec(FLANGE, bore_diameter=60))
        self.assertEqual(painter.method_calls[0:2], [call.save(), call.setBrush("no brush")])
        self.assertEqual(
            painter.method_calls[-5:],
            [
                call.setPen(("#b56715", 1.65, "dash")),
                call.drawPath((24, 0, 0, 24, 10, 20)),
                call.setPen(("#143ef2", 1.65, "solid")),
                call.drawPath((30, 0, 0, 30, 10, 20)),
                call.restore(),
            ],
        )


if __name__ == "__main__":
    unittest.main()
