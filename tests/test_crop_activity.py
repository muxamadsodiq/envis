import unittest

import numpy as np

from scripts.crop_activity import ACTIVE, INSUFFICIENT, NO_SIGNAL, OUTSIDE, classify, season_year


class CropActivityTests(unittest.TestCase):
    def test_seasonal_signal_and_missing_periods_remain_distinct(self):
        cropland = np.array([[True, True, True, False, True]])
        phases = np.array([[[.26, .52, .25, .25, .24]],
                           [[.61, .57, np.nan, .65, .34]],
                           [[.32, .56, .28, .30, .32]]])
        np.testing.assert_array_equal(classify(cropland, phases),
                                      [[ACTIVE, NO_SIGNAL, INSUFFICIENT, OUTSIDE, NO_SIGNAL]])

    def test_latest_complete_season_uses_an_ingestion_buffer(self):
        from datetime import date

        self.assertEqual(season_year(date(2026, 10, 6)), 2025)
        self.assertEqual(season_year(date(2026, 10, 7)), 2026)


if __name__ == '__main__':
    unittest.main()
