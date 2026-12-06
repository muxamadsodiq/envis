import unittest
import numpy as np
from scripts.temporal_corroboration import temporal_metrics, reflectance_composite


class TemporalCorroborationTests(unittest.TestCase):
    def test_temporal_comparison_uses_only_same_supported_pixels(self):
        values={2018:np.full((2,2),.8),2025:np.full((2,2),.5),2026:np.array([[.7,.4],[.5,.1]])}
        counts={year:np.full((2,2),2) for year in values};counts[2026][1,1]=1
        result=temporal_metrics(values,counts,np.ones((2,2),dtype=bool))
        self.assertEqual(result['threeSeasonPixels'],3)
        self.assertEqual(result['rescreened2025DeclinePixels'],3)
        self.assertEqual(result['retainedDeclinePixels2026'],2)
        self.assertAlmostEqual(result['retainedDeclinePercent'],200/3,places=3)
        self.assertEqual(result['threeSeasonCoveragePercent'],75)
        self.assertIsNone(result['accuracyPercent'])

    def test_single_clear_date_is_not_a_composite_measurement(self):
        cube=np.array([[[[.2,.2]],[[.8,.8]]],[[[.4,np.nan]],[[.6,np.nan]]]],dtype='float32')
        values,counts=reflectance_composite(cube)
        self.assertAlmostEqual(values[0,0],.4,places=6)
        self.assertTrue(np.isnan(values[0,1]))
        np.testing.assert_array_equal(counts,[[2,1]])
