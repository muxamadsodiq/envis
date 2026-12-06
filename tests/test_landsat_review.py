import unittest
import numpy as np
from scripts.landsat_review import quality_mask, select_scenes, quality_ready

class LandsatReviewTests(unittest.TestCase):
    def test_clear_qa_zero_saturation_is_valid_and_water_not_erased(self):
        q=np.array([[64,192,64|8,64|16,64|32,64|2,64|4,1]],dtype='uint16')
        self.assertEqual(quality_mask(q,np.zeros_like(q),np.zeros_like(q)).tolist(),[[True,True,False,False,False,False,False,False]])
    def test_confidence_aerosol_saturation_terrain(self):
        q=np.array([[64,64|(2<<8),64,64,64]],dtype='uint16')
        sat=np.array([[0,0,1,1<<11,0]],dtype='uint16')
        aero=np.array([[0,0,0,0,3<<6]],dtype='uint16')
        self.assertEqual(quality_mask(q,sat,aero).tolist(),[[True,False,False,False,False]])
    def test_selection_one_date_each_month_coverage_not_predictions(self):
        def scene(id,date,cloud):return {'id':id,'properties':{'datetime':date,'eo:cloud_cover':cloud,'landsat:collection_category':'T1'},'geometry':{'type':'Polygon','coordinates':[[[0,0],[2,0],[2,2],[0,2],[0,0]]]}}
        fs=[scene('b','2018-07-21T00:00:00Z',2),scene('a','2018-07-05T00:00:00Z',1),scene('c','2018-08-01T00:00:00Z',3)]
        result=select_scenes({'longitude':'1','latitude':'1'},fs,2018)
        self.assertEqual([s['id'] for s in result],['a','c'])
        self.assertEqual(select_scenes({'longitude':'3','latitude':'3'},fs,2018),[])
    def test_unavailable_never_ready(self):
        good={'status':'available','centralNineClear':True,'chipClearPercent':90}
        self.assertTrue(quality_ready([dict(good,year=y,month=m) for y in [2018,2025] for m in [7,8]]))
        self.assertFalse(quality_ready([dict(good,year=2018,month=7)]))
        self.assertFalse(quality_ready([{'status':'unavailable','year':y,'month':m} for y in [2018,2025] for m in [7,8]]))
if __name__=='__main__':unittest.main()
