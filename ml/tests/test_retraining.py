import unittest

import numpy as np

from ml.retrain import paired_f1_change, split_validation


class RetrainingTests(unittest.TestCase):
    def test_calibration_and_selection_never_split_one_spatial_group(self):
        groups = np.repeat([[5, 2], [8, 2], [8, 3], [8, 4], [8, 5]], 3, axis=0)
        calibration, selection = split_validation(groups)
        self.assertEqual((calibration.sum(), selection.sum()), (6, 9))
        self.assertTrue(np.all(calibration | selection))
        self.assertTrue(set(map(tuple, groups[calibration])).isdisjoint(map(tuple, groups[selection])))

    def test_equal_predictions_produce_zero_paired_difference(self):
        labels = np.array([1, 0, 1, 0, 1, 0])
        predictions = np.array([1, 0, 1, 0, 1, 0], dtype=bool)
        groups = np.repeat([[2, 3], [4, 3], [5, 3]], 2, axis=0)
        result = paired_f1_change(labels, predictions, predictions, groups, draws=50)
        self.assertEqual(result, {"spatial_blocks": 3, "defined_replicates": 50, "interval": [0.0, 0.0]})


if __name__ == "__main__":
    unittest.main()
