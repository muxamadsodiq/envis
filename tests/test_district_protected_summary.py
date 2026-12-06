from unittest import TestCase

from shapely.geometry import box

from scripts.district_protected_summary import zone_totals


class ProtectedSummaryTest(TestCase):
    def test_overlap_names_are_retained_and_union_is_counted_once(self):
        patches = [(2022, box(0, 0, 100, 100)), (2023, box(40, 0, 90, 100))]
        zones = [("reserve", box(0, 0, 60, 100)), ("park", box(40, 0, 80, 100))]
        result = zone_totals(patches, zones, [2022, 2023, 2024])

        self.assertEqual(result["reserve"][2022], {"patches": 1, "areaHa": .6})
        self.assertEqual(result["park"][2022], {"patches": 1, "areaHa": .4})
        self.assertEqual(result["any-protected"][2022], {"patches": 1, "areaHa": .8})
        self.assertEqual(result["outside-protected"][2022], {"patches": 1, "areaHa": .2})
        self.assertEqual(result["outside-protected"][2023], {"patches": 1, "areaHa": .1})
        self.assertEqual(result["any-protected"][2024], {"patches": 0, "areaHa": 0})
