import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import torch
from affine import Affine

from ml.data import impact_transition, read_composite, spatial_partition, temporal_features
from ml.infer import predict_scores
from ml.train import build_model, export_model


class PipelineTests(unittest.TestCase):
    def test_composite_rejects_unobserved_and_nodata_pixels(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'tile.npz'
            bands = np.full((6, 1, 4), 2000, dtype=np.int16)
            bands[2, 0, 3] = -32768
            np.savez(path, bands=bands, counts=[[2, 1, 3, 2]], inside=[[1, 1, 0, 1]],
                     transform=[10, 0, 0, 0, -10, 2000], sources='[]')
            composite = read_composite(path)
            np.testing.assert_array_equal(composite.valid, [[True, False, False, False]])
            self.assertAlmostEqual(composite.bands[0, 0, 0], .2)

    def test_spatial_split_uses_projected_grid_and_excludes_boundaries(self):
        whole = spatial_partition((1, 400), Affine(10, 0, 0, 0, -10, 1000))
        right = spatial_partition((1, 200), Affine(10, 0, 2000, 0, -10, 1000))
        np.testing.assert_array_equal(whole[:, 200:], right)
        np.testing.assert_array_equal(whole[0, 190:210], -1)
        self.assertTrue(np.equal(whole[0, 10:190], whole[0, 10]).all())
        self.assertTrue(np.equal(whole[0, 210:390], whole[0, 210]).all())

    def test_temporal_features_use_after_minus_before(self):
        before = np.array([[.1, .6, .2, .2, .3, .1]], dtype=np.float32)
        after = np.array([[.2, .3, .4, .4, .3, .1]], dtype=np.float32)
        features = temporal_features(before, after)
        self.assertEqual(features.shape, (1, 27))
        self.assertAlmostEqual(features[0, 19], -.3)
        self.assertAlmostEqual(features[0, 24], .2 - .5 / .7, places=6)

    def test_change_labels_exclude_cloud_while_keeping_stable_trees(self):
        before = np.array([2, 2, 2, 5, 2, 2], dtype=np.uint8)
        after = np.array([2, 11, 10, 8, 0, 7], dtype=np.uint8)
        stable, change = impact_transition(before, after)
        np.testing.assert_array_equal(stable, [True, False, False, False, False, False])
        np.testing.assert_array_equal(change, [False, True, False, False, False, True])

    def test_portable_weights_match_torch(self):
        model = build_model(9).eval()
        inputs = np.arange(36, dtype=np.float32).reshape(4, 9) / 100
        center = torch.linspace(.1, .2, 9)
        scale = torch.linspace(.1, .3, 9)
        with TemporaryDirectory() as directory, torch.inference_mode():
            path = Path(directory) / 'model.json'
            export_model(path, 'cover', model, center, scale, .5)
            expected = model((torch.from_numpy(inputs) - center) / scale).sigmoid().numpy()
            np.testing.assert_allclose(predict_scores(path, inputs), expected, rtol=1e-6)


if __name__ == '__main__':
    unittest.main()
