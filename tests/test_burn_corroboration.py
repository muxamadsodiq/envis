import unittest
import numpy as np
from scripts.burn_corroboration import accepted_burns, classify_evidence, overlap_candidates
from shapely.geometry import box, mapping

class BurnEvidenceTests(unittest.TestCase):
    def test_quality_and_calendar_days_are_required(self):
        burn=np.array([1,366,100,100,100,100,100,0,-1])
        qa=np.array([3,3,1,2,7,11,255,3,3], dtype='uint8')
        np.testing.assert_array_equal(accepted_burns(burn,qa,2025),
            [True,False,False,False,False,True,False,False,False])
        self.assertTrue(accepted_burns(np.array([366]),np.array([3]),2024)[0])

    def test_overlap_alone_and_unverified_dnbr_never_claim_fire(self):
        self.assertEqual(classify_evidence(True,None),('overlap_only','unknown'))
        self.assertEqual(classify_evidence(False,{'medianDnbr':.5}),('unknown','unknown'))
        self.assertEqual(classify_evidence(True,{'medianDnbr':.5}),('overlap_only','unknown'))
        verified={'medianDnbr':.2,'compatible':True,'validPixels':10,'coverageFraction':1.0}
        self.assertEqual(classify_evidence(True,verified),('corroborated','possible fire'))
        verified['medianDnbr']=.17
        self.assertEqual(classify_evidence(True,verified),('overlap_only','unknown'))

    def test_spatial_overlap_must_have_positive_area_and_same_year(self):
        cells=[{'type':'Feature','geometry':mapping(box(0,0,1,1)),
            'properties':{'date':'2022-06-01','id':'burn-1'}}]
        candidates={'features':[{'geometry':mapping(box(1,0,2,1)),
            'properties':{'id':'edge','year':2022}},
            {'geometry':mapping(box(.5,.5,1.5,1.5)), 'properties':{'id':'yes','year':2022}},
            {'geometry':mapping(box(.5,.5,1.5,1.5)), 'properties':{'id':'wrong-year','year':2023}}]}
        result=overlap_candidates(candidates,cells)
        self.assertEqual(result['yes']['burnIds'],['burn-1'])
        self.assertEqual(result['edge']['burnIds'],[])
        self.assertEqual(result['wrong-year']['burnIds'],[])
