import unittest

import numpy as np
from rasterio.transform import from_origin
from shapely.geometry import box, mapping

from scripts import water_crosscheck

both_months = water_crosscheck.both_months
measure_candidates = water_crosscheck.measure_candidates


class WaterCrosscheckTests(unittest.TestCase):
    def test_requires_a_valid_water_observation_in_both_months(self):
        july = np.array([[2, 2, 0, 1, 1, 2]], dtype="uint8")
        august = np.array([[2, 1, 2, 2, 1, 0]], dtype="uint8")
        np.testing.assert_array_equal(both_months(july, august), [[2, 1, 0, 1, 1, 0]])
        with self.assertRaisesRegex(ValueError, "Unexpected MonthlyHistory class"):
            both_months(july, np.full_like(august, 255))

    def test_screen_uses_entire_patch_and_includes_exact_ninety_percent(self):
        water = np.array([[2] * 9 + [0], [2] * 8 + [0, 0], [1] * 10], dtype="uint8")
        features = [
            {"geometry": mapping(box(0, row * 10, 100, (row + 1) * 10)),
             "properties": {"id": f"{row}", "year": 2025, "area": 0.1}}
            for row in range(3)
        ]
        totals, years, patches = measure_candidates(water, from_origin(0, 30, 10, 10),
                                                   "EPSG:32642", features, "EPSG:32642")
        self.assertEqual(set(patches), {"1", "2"})
        self.assertEqual(patches["2"]["both_months_water_fraction_of_candidate"], 0.9)
        self.assertEqual(patches["1"]["both_months_water_fraction_of_observed"], 1.0)
        self.assertEqual(totals["candidate_count"], 3)
        self.assertEqual(totals["intersecting_candidate_count"], 2)
        self.assertEqual(totals["screened_candidate_count"], 1)
        self.assertEqual(totals["screened_candidate_area_ha"], 0.1)
        self.assertEqual(totals["screened_overlap_ha"], 0.09)
        self.assertEqual(totals["both_months_water_ha"], 0.17)
        self.assertEqual(totals["unknown_pixels"], 3)
        self.assertEqual(years["2025"], totals)

    def test_baseline_changes_only_tree_cells_with_water_in_both_months(self):
        self.assertTrue(hasattr(water_crosscheck, "screen_baseline"))
        baseline = np.array([[1, 1, 1, 0, 255]], dtype="uint8")
        water = np.array([[2, 1, 0, 2, 2]], dtype="uint8")
        screened = water_crosscheck.screen_baseline(baseline, water)
        np.testing.assert_array_equal(screened, [[0, 1, 1, 0, 255]])
        np.testing.assert_array_equal(baseline, [[1, 1, 1, 0, 255]])


if __name__ == "__main__":
    unittest.main()
