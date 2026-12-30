"""Independent geometric checks for a station on a verified STEP section."""

from copy import deepcopy
import math
from random import Random
import unittest

from studio import seat_probe


MIN_GUARD = 2e-6
MAX_GUARD = 1e-3


def section(bands):
    return dict(
        format="qcam.design.section/1",
        plan="a" * 64,
        step="b" * 64,
        center_xy_mm=[19.0, -7.0],
        unit_xy=[1.0, 0.0],
        bands=bands,
        area_mm2=math.fsum(
            (upper - lower) * (right - left)
            for lower, upper, ends in bands
            for left, right in zip(ends[::2], ends[1::2])
        ),
    )


def lattice_boundaries(occupied):
    """Cancel the shared edges of adjacent occupied lattice cells."""
    boundaries = set()
    for cell in occupied:
        boundaries.symmetric_difference_update((cell, cell + 1))
    return sorted(boundaries)


class SeatProbeTests(unittest.TestCase):
    def test_carrier_equal_total_hides_one_mm_removed_and_added(self):
        pilot = [-38, -20, 20, 38]
        pocket = [-38, -25, 25, 38]
        before = section([[0, 17, pilot], [17, 22, pocket], [22, 23, pilot]])
        after = section([[0, 18, pilot], [18, 23, pocket]])

        for u in (22.5, -22.5):
            with self.subTest(station=u):
                a = seat_probe.sample(before, u, MIN_GUARD)
                b = seat_probe.sample(after, u, MIN_GUARD)
                self.assertEqual(a, seat_probe.Sample("material", ((0, 17), (22, 23))))
                self.assertEqual(b, seat_probe.Sample("material", ((0, 18),)))
                self.assertIsInstance(a, tuple)
                self.assertEqual(a._fields, ("status", "spans"))
                self.assertEqual(sum(hi - lo for lo, hi in a.spans), 18)
                self.assertEqual(sum(hi - lo for lo, hi in b.spans), 18)
                self.assertEqual(seat_probe.changes(a, b), (1, 1))

        for u in (0, 50, -50, -1500, 1500):
            with self.subTest(air=u):
                self.assertEqual(seat_probe.sample(before, u, MIN_GUARD), seat_probe.Sample("clear", ()))
        self.assertEqual(seat_probe.sample(before, 30, MIN_GUARD), seat_probe.Sample("material", ((0, 23),)))

    def test_signed_station_respects_each_band_and_keeps_tiny_z_gaps(self):
        gap = 2.0**-23
        cut = section([[-4, -1, [-8, -3]], [-1, 1, [-9, -4]], [1 + gap, 3, [-7, -4]], [4, 7, [4, 8]]])
        unchanged = deepcopy(cut)
        left = seat_probe.Sample("material", ((-4, 1), (1 + gap, 3)))
        self.assertEqual(seat_probe.sample(cut, -6, MAX_GUARD), left)
        self.assertEqual(seat_probe.sample(cut, 6, MAX_GUARD), seat_probe.Sample("material", ((4, 7),)))
        self.assertEqual(seat_probe.sample(cut, 0, MAX_GUARD), seat_probe.Sample("clear", ()))
        self.assertEqual(seat_probe.sample(cut, -6, MAX_GUARD), left)
        self.assertEqual(cut, unchanged)

    def test_guard_includes_endpoint_and_roundoff_on_both_sides(self):
        edge = seat_probe.Sample("edge", ())
        for start in (-281.625, 327.125):
            cut = section([[-2, 5, [start, start + 2]]])
            for guard in (MIN_GUARD, MAX_GUARD):
                # Farther than arithmetic roundoff but still close to the guard.
                margin = guard / 10000
                for wall, inward in ((start, 1), (start + 2, -1)):
                    with self.subTest(wall=wall, guard=guard):
                        for d in (0, guard - margin, guard):
                            self.assertEqual(seat_probe.sample(cut, wall + d, guard), edge)
                            self.assertEqual(seat_probe.sample(cut, wall - d, guard), edge)
                        within = wall + inward * (guard + margin)
                        outside = wall - inward * (guard + margin)
                        self.assertEqual(
                            seat_probe.sample(cut, within, guard), seat_probe.Sample("material", ((-2, 5),))
                        )
                        self.assertEqual(
                            seat_probe.sample(cut, outside, guard), seat_probe.Sample("clear", ())
                        )

    def test_any_edge_withholds_the_entire_side_including_other_solid_bands(self):
        cut = section([[0, 4, [-5, 5]], [5, 9, [-4, -2, -1, 1]], [9, 11, [-5, 5]]])
        # A void boundary in the middle band withholds the other two legal spans.
        self.assertEqual(seat_probe.sample(cut, -2, MIN_GUARD), seat_probe.Sample("edge", ()))
        material = seat_probe.Sample("material", ((0, 4), (9, 11)))
        self.assertEqual(seat_probe.sample(cut, -1.5, MIN_GUARD), material)
        narrow = section([[0, 2, [0.0, 0.0015]]])
        self.assertEqual(seat_probe.sample(narrow, 0.00075, MAX_GUARD), seat_probe.Sample("edge", ()))

    def test_rejects_invalid_station_and_guard_even_without_a_section(self):
        good = section([[0, 2, [-3, 3]]])
        invalid_u = (
            True,
            False,
            "1",
            None,
            (),
            1j,
            math.nan,
            math.inf,
            -math.inf,
            math.nextafter(1500, math.inf),
            math.nextafter(-1500, -math.inf),
            10**400,
        )
        invalid_guard = (
            True,
            False,
            "0.000001",
            [],
            1j,
            math.nan,
            math.inf,
            -math.inf,
            -1e-4,
            math.nextafter(MIN_GUARD, 0),
            math.nextafter(MAX_GUARD, math.inf),
            10**400,
        )
        for cut in (good, None):
            for u in invalid_u:
                with self.subTest(available=cut is not None, station=u), self.assertRaises(ValueError):
                    seat_probe.sample(cut, u, MIN_GUARD)
            for guard in invalid_guard:
                with self.subTest(available=cut is not None, guard=guard), self.assertRaises(ValueError):
                    seat_probe.sample(cut, 1, guard)

    def test_absent_evidence_and_edges_never_become_zero_or_full_removal(self):
        cut = section([[2, 5, [-3, 3]]])
        absent = seat_probe.Sample("unavailable", ())
        self.assertEqual(seat_probe.sample(None, 0, MIN_GUARD), absent)
        self.assertEqual(seat_probe.sample(cut, 0, None), absent)
        self.assertEqual(seat_probe.sample(None, 0, None), absent)
        edge = seat_probe.sample(cut, 3, MIN_GUARD)
        solid = seat_probe.sample(cut, 0, MIN_GUARD)
        clear = seat_probe.sample(cut, 4, MIN_GUARD)
        for withheld in (absent, edge):
            for other in (clear, solid, absent, edge):
                self.assertIsNone(seat_probe.changes(withheld, other))
                self.assertIsNone(seat_probe.changes(other, withheld))
        self.assertEqual(seat_probe.changes(solid, clear), (3, 0))
        self.assertEqual(seat_probe.changes(clear, solid), (0, 3))
        self.assertEqual(seat_probe.changes(clear, clear), (0, 0))

    def test_changes_handles_split_nested_coincident_and_disjoint_spans(self):
        a = seat_probe.Sample("material", ((0, 10), (12, 15), (18, 21)))
        b = seat_probe.Sample("material", ((-2, -1), (2, 4), (6, 8), (9, 13), (14, 16), (18, 21), (22, 23)))
        self.assertEqual(seat_probe.changes(a, b), (6, 5))
        self.assertEqual(seat_probe.changes(b, a), (5, 6))
        self.assertEqual(seat_probe.changes(a, a), (0, 0))

    def test_changes_measures_tiny_moves_despite_large_shared_length(self):
        step = math.ulp(1.0)
        before = section([[-500, -0.5, [-4, 4]], [0, 1, [-4, 4]]])
        after = section([[-500, -0.5, [-4, 4]], [step, 1 + step, [-4, 4]]])
        a = seat_probe.sample(before, 0, MAX_GUARD)
        b = seat_probe.sample(after, 0, MAX_GUARD)
        self.assertEqual(seat_probe.changes(a, b), (step, step))

    def test_seeded_stations_against_independent_discrete_occupancy(self):
        rng = Random(271046)
        pitch, count_x, count_z = 0.25, 24, 22

        def generate(x0, z0):
            tiles = tuple(
                set()
                if row and rng.randrange(5) == 0
                else {col for col in range(count_x) if rng.getrandbits(1)}
                for row in range(count_z)
            )
            tiles[0].add(0)
            bands = [
                [z0 + row * pitch, z0 + (row + 1) * pitch, [x0 + k * pitch for k in lattice_boundaries(full)]]
                for row, full in enumerate(tiles)
                if full
            ]
            return section(bands), tiles

        def expected(tiles, z0, col, boundary):
            if boundary and any((col - 1 in row) != (col in row) for row in tiles):
                return seat_probe.Sample("edge", ()), None
            occupied = {index for index, row in enumerate(tiles) if col in row}
            ends = [z0 + k * pitch for k in lattice_boundaries(occupied)]
            return seat_probe.Sample(
                "material" if occupied else "clear", tuple(zip(ends[::2], ends[1::2]))
            ), occupied

        for trial in range(72):
            x0 = rng.randrange(-32, 20) + 0.125
            z0 = rng.randrange(-20, 20) + 0.5
            a, left = generate(x0, z0)
            b, right = generate(x0, z0)
            stations = (
                (rng.randrange(count_x), False),
                (rng.randrange(count_x + 1), True),
                (-2, False),
                (count_x, True),
                (rng.randrange(count_x), False),
            )
            for col, boundary in stations:
                u = x0 + (col if boundary else col + 0.5) * pitch
                guard = rng.choice((MIN_GUARD, 5e-5, MAX_GUARD))
                with self.subTest(trial=trial, station=u, boundary=boundary):
                    want_a, cells_a = expected(left, z0, col, boundary)
                    want_b, cells_b = expected(right, z0, col, boundary)
                    read_a = seat_probe.sample(a, u, guard)
                    read_b = seat_probe.sample(b, u, guard)
                    self.assertEqual(read_a, want_a)
                    self.assertEqual(read_b, want_b)
                    change = None
                    if cells_a is not None and cells_b is not None:
                        change = (len(cells_a - cells_b) * pitch, len(cells_b - cells_a) * pitch)
                    self.assertEqual(seat_probe.changes(read_a, read_b), change)


if __name__ == "__main__":
    unittest.main()
