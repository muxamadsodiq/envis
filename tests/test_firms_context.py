import unittest
import tempfile
from pathlib import Path
from scripts.firms_context import parse_detection, temporal_relation, acquire, map_index

class FirmsContextTests(unittest.TestCase):
 def row(self,**kw):
  r=dict(latitude='41',longitude='70',acq_date='2020-02-29',acq_time='0035',instrument='VIIRS',satellite='N',confidence='n',version='2',type='0',scan='.4',track='.4',frp='2',daynight='N');r.update(kw);return r
 def test_utc_leading_zero_and_pixel_radius(self):
  d=parse_detection(self.row(),'viirs-snpp',2020,2)
  self.assertEqual(d['observedAt'],'2020-02-29T00:35:00Z');self.assertTrue(d['accepted']);self.assertAlmostEqual(d['screenRadiusM'],282.842712474619)
 def test_low_static_missing_and_nrt_not_accepted(self):
  for values in ({'confidence':'l'},{'type':'2'},{'type':''},{'version':'2.0NRT'}):
   self.assertFalse(parse_detection(self.row(**values),'viirs-snpp',2020,2)['accepted'])
 def test_modis_high_screen_is_explicit(self):
  self.assertTrue(parse_detection(self.row(instrument='MODIS',confidence='80',version='61.03'),'modis',2020,2)['accepted'])
  self.assertFalse(parse_detection(self.row(instrument='MODIS',confidence='79',version='61.03'),'modis',2020,2)['accepted'])
 def test_invalid_time_wrong_year_rejected(self):
  with self.assertRaises(ValueError):parse_detection(self.row(acq_time='2461'),'viirs-snpp',2020,2)
  with self.assertRaises(ValueError):parse_detection(self.row(),'viirs-snpp',2021,2)
 def test_absent_or_wrong_size_files_stay_unavailable(self):
  with tempfile.TemporaryDirectory() as folder:
   p=Path(folder);(p/'yearly_summary_files.txt').write_text('filename,size,updated\nmodis_2018_Uzbekistan.csv,10,2026-01-01\n');(p/'modis_2018_Uzbekistan.csv').write_text('bad')
   results=acquire(p)
   self.assertEqual(len(results),24);self.assertTrue(all(r['state']=='unavailable' for r in results))
 def test_season_boundaries_no_false_chronology(self):
  self.assertEqual(temporal_relation('2024-09-01',2025),'between_summer_windows')
  self.assertEqual(temporal_relation('2025-07-01',2025),'during_candidate_summer')
  self.assertEqual(temporal_relation('2025-08-31',2025),'during_candidate_summer')
  self.assertEqual(temporal_relation('2025-09-01',2025),'after_candidate_summer_same_year')
  self.assertEqual(temporal_relation('2024-08-31',2025),'outside_comparison_interval')
 def test_map_index_rejects_hotspots_after_candidate_summer(self):
  base={'candidateId':'BOS-1','hotspotId':'A','observedAt':'2025-07-10T11:00:00Z','distanceToCandidateM':24,
        'spatialRelation':'pixel_extent_proximity_only','temporalRelation':'during_candidate_summer'}
  later={**base,'observedAt':'2025-09-10T11:00:00Z','distanceToCandidateM':0,'spatialRelation':'centroid_inside_candidate',
         'temporalRelation':'after_candidate_summer_same_year'}
  nearer={**base,'observedAt':'2025-08-10T11:00:00Z','distanceToCandidateM':12}
  result=map_index({'matches':[base,later,nearer],'districtGeneration':'G','candidateSha256':'A','counts':{}},'report.html')
  self.assertEqual(result['candidates']['BOS-1'],{'observedAt':nearer['observedAt'],'distanceM':12,'inside':False})
if __name__=='__main__':unittest.main()
