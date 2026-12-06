from datetime import date
import unittest

from scripts.ndvi_outlook import collect, estimates, interval_radius, month_index, month_label


class OutlookTests(unittest.TestCase):
    def test_months_roll_over_calendar_year(self):
        self.assertEqual(month_label(month_index("2026-12") + 1), "2027-01")

    def test_forecast_requires_three_same_month_observations(self):
        target = month_index("2026-01")
        history = {
            month_index(f"{year}-01"): (0.2, date(year, 1, 30), 0.8)
            for year in (2024, 2025)
        }
        self.assertIsNone(estimates(history, target, target - 1, date(2026, 1, 1)))

    def test_future_composite_cannot_influence_baseline(self):
        target = month_index("2026-01")
        history = {
            month_index(f"{year}-01"): (value, date(year, 1, 30), 0.8)
            for year, value in [(2022, 0.2), (2023, 0.3), (2024, 0.4), (2026, 0.99)]
        }
        history[month_index("2025-01")] = (0.95, date(2026, 1, 2), 0.8)
        result = estimates(history, target, target - 1, date(2026, 1, 1))
        self.assertEqual(result["seasonal_median"], 0.3)

    def test_coverage_and_error_band_fail_closed(self):
        monthly = [{"month": "2026-11", "endDate": "2026-11-16", "coverage": 0.7,
                    "meanNdvi": 0.25, "regions": [{"code": "UZ-SA", "name": "Samarqand",
                    "coverage": 0.2, "meanNdvi": 0.9}]}]
        _, series = collect(monthly)
        self.assertIn(month_index("2026-11"), series["UZ"])
        self.assertFalse(series["UZ-SA"])
        self.assertIsNone(interval_radius([], "seasonal_median"))
