import unittest

import numpy as np

from ml.audit_holdout import agreement_by_group, bootstrap_intervals, summarize_subset


class HoldoutAuditTests(unittest.TestCase):
    def test_counts_keep_repeated_years_in_one_spatial_group(self):
        labels = np.array([1, 1, 0, 0, 0, 1], dtype=np.uint8)
        predictions = np.array([1, 0, 1, 0, 0, 1], dtype=bool)
        groups = np.array([[1, 2], [1, 2], [4, 2], [4, 2], [2, 6], [2, 6]])
        actual = agreement_by_group(labels, predictions, groups)
        np.testing.assert_array_equal(actual, [[0, 0, 1, 1], [1, 0, 0, 1], [1, 1, 0, 0]])

    def test_identical_blocks_have_degenerate_intervals(self):
        counts = np.array([[7, 2, 3, 8], [7, 2, 3, 8], [7, 2, 3, 8]])
        result = bootstrap_intervals(counts, draws=100, seed=42)
        self.assertEqual(result["precision"], {"interval": [0.8, 0.8], "defined_replicates": 100})
        self.assertEqual(result["recall"]["interval"], [0.727273, 0.727273])
        self.assertEqual(result["f1"]["interval"], [0.761905, 0.761905])

    def test_empty_positive_subgroup_stays_undefined(self):
        labels = np.array([0, 0], dtype=np.uint8)
        scores = np.array([0.7, 0.1], dtype=np.float32)
        result = summarize_subset(labels, scores, np.array([[1, 2], [4, 2]]), .5)
        self.assertIsNone(result["recall"])
        self.assertIsNone(result["average_precision"])
        self.assertIsNone(result["largest_positive_block_share"])
        self.assertEqual(result["positive_blocks"], 0)
        self.assertEqual(result["always_negative_accuracy"], 1.0)


if __name__ == "__main__":
    unittest.main()
