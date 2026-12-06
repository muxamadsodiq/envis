import unittest
from datetime import date

import numpy as np
from sklearn.ensemble import RandomForestClassifier

from ml.cause_features import event_features
from ml.score_district_causes import annual_pair, dated_break, path_contributions
from ml.train_causes import evidence_prediction, metrics


class CauseClassificationTest(unittest.TestCase):
    def test_duplicate_and_cloudy_views_do_not_count_as_clear_days(self):
        reflectance = [0.1, 0.4, 0.2, 0.15]
        before = date(2020, 7, 1)
        observations = [(before, 4, reflectance)] * 2 + [
            (date(2020, 7, 2), 9, reflectance),
            (date(2022, 7, 1), 4, reflectance),
            (date(2022, 7, 2), 4, reflectance),
        ]
        self.assertIsNone(event_features(observations, 2021))
        observations.append((date(2020, 7, 3), 4, reflectance))
        features, dates = event_features(observations, 2021)
        self.assertEqual(dates[0], ["2020-07-01", "2020-07-03"])
        self.assertAlmostEqual(features["drop_nbr"], 0.0)

    def test_positive_only_local_cases_do_not_report_precision_or_f1(self):
        result = metrics(["fire", "fire"], ["fire", "logging"], require_negatives=True)
        self.assertEqual(result["fire"]["recall"], 0.5)
        self.assertIsNone(result["fire"]["precision"])
        self.assertIsNone(result["fire"]["f1"])
        self.assertIsNone(result["logging"]["recall"])

    def test_near_event_sections_require_dates_on_both_sides(self):
        before, after = [0.08, 0.42, 0.14, 0.1], [0.1, 0.22, 0.17, 0.25]
        observations = [(date(2025, 7, day), 4, before) for day in (18, 20, 21)]
        observations += [(date(2025, 7, day), 4, after) for day in (22, 23)]
        result, dates = event_features(observations, 2025, event_day=date(2025, 7, 21))
        self.assertEqual(dates[0], ["2025-07-18", "2025-07-20"])
        self.assertGreater(result["drop_nbr"], 0.18)
        self.assertEqual(evidence_prediction(result, {"date": "2025-07-21"}, "logging"), "fire")
        self.assertEqual(evidence_prediction(result, None, "logging"), "logging")

    def test_district_dated_break_uses_one_orbit_and_real_scene_dates(self):
        high, low = [0.08, 0.42, 0.14, 0.10], [0.10, 0.22, 0.17, 0.25]
        observations = [(date(2025, 7, day), 4, values, f"s2-{day}")
                        for day, values in [(5, high), (12, high), (22, low), (29, low)]]
        features, record = dated_break({("42TWM", "134"): observations}, 2025)
        self.assertGreater(features["drop_nbr"], 0.18)
        self.assertEqual((record["before"], record["after"]), ("2025-07-12", "2025-07-22"))
        self.assertIsNone(dated_break({("42TWM", "134"): observations[:2],
                                       ("42TWM", "091"): observations[2:]}, 2025))

    def test_seasonal_fallback_records_real_years_across_missing_data(self):
        values = {"2018": [0.08, 0.42, 0.14, 0.10], "2025": [0.10, 0.22, 0.17, 0.25]}
        features, dates = annual_pair(values, 2023)
        self.assertEqual(dates, (2018, 2025))
        self.assertGreater(features["drop_nbr"], 0.18)

    def test_explanation_decomposes_the_selected_class_probability(self):
        inputs = np.array([[0., 0.], [.1, 1.], [.2, 0.], [.7, 1.], [.8, 0.], [.9, 1.]])
        model = RandomForestClassifier(n_estimators=5, max_depth=2, random_state=2)
        model.fit(inputs, ["logging"] * 3 + ["fire"] * 3)
        scores = model.predict_proba(inputs)
        chosen = scores.argmax(axis=1)
        baseline, contributions = path_contributions(model, inputs, chosen)
        np.testing.assert_allclose(baseline + contributions.sum(axis=1), scores[np.arange(len(inputs)), chosen])
        self.assertGreater(np.abs(contributions[:, 0]).sum(), 0)
