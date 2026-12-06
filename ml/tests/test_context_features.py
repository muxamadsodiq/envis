import unittest

import numpy as np

from ml.context_features import neighborhood_features


class ContextFeaturesTests(unittest.TestCase):
    def test_neighborhood_omits_invalid_values_and_handles_grid_edges(self):
        bands = np.full((6, 2, 2), .2, dtype=np.float32)
        bands[1] = [[.6, .4], [3, .2]]
        valid = np.array([[True, True], [False, True]])
        result = neighborhood_features(bands, valid, np.array([0]), np.array([0]))
        ndvi = np.array([.5, 1 / 3, 0])
        np.testing.assert_allclose(result[0, :2], [ndvi.mean(), ndvi.std()], atol=1e-7)
        self.assertEqual(result.shape, (1, 6))


if __name__ == "__main__":
    unittest.main()
