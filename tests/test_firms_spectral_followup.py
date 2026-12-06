import unittest
import numpy as np
from scripts.firms_spectral_followup import pair_metrics, spectral_values

class FirmsSpectralFollowupTests(unittest.TestCase):
 def test_nbr_sign_and_cloud_exclusion(self):
  red=np.full((7,7),.2);nir=np.full((7,7),.6);swir=np.full((7,7),.3);scl=np.full((7,7),4);scl[3,3]=9
  nbr,ndvi,valid=spectral_values(red,nir,swir,scl)
  self.assertAlmostEqual(nbr[1,1],1/3);self.assertAlmostEqual(ndvi[1,1],.5);self.assertFalse(valid[3,3]);self.assertFalse(valid[2,3])
 def test_matched_control_residual_and_minimums(self):
  target=np.zeros((10,10),bool);target[:2]=True;controls=~target;pre=np.full((10,10),.6);post=np.full((10,10),.5);post[target]=.3;valid=np.ones((10,10),bool)
  m=pair_metrics(pre,post,valid,valid,target,controls)
  self.assertEqual(m['status'],'supported_spectral_pair');self.assertAlmostEqual(m['targetMedianDnbr'],.3);self.assertAlmostEqual(m['controlMedianDnbr'],.1);self.assertAlmostEqual(m['medianControlAdjustedDnbr'],.2)
  self.assertEqual(m['cause'],'unknown')
  small=np.zeros_like(target);small[0,:2]=True
  self.assertEqual(pair_metrics(pre,post,valid,valid,small,controls)['status'],'insufficient_support')
 def test_missing_or_no_controls_not_zero_change(self):
  a=np.full((10,10),.5);valid=np.ones((10,10),bool);target=valid.copy()
  m=pair_metrics(a,a,valid,np.zeros_like(valid),target,np.zeros_like(valid))
  self.assertEqual(m['status'],'insufficient_support');self.assertIsNone(m['medianControlAdjustedDnbr'])
if __name__=='__main__':unittest.main()
