import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from scripts.refresh_cached_burn_context import refresh,geometry_key

POLYGON={'type':'Polygon','coordinates':[[[0,0],[1,0],[1,1],[0,1],[0,0]]]}

class CachedBurnRefreshTests(unittest.TestCase):
 def test_geometry_match_normalizes_order_but_not_changes(self):
  reversed_ring={'type':'Polygon','coordinates':[list(reversed(POLYGON['coordinates'][0]))]}
  changed={'type':'Polygon','coordinates':[[[0,0],[1.01,0],[1,1],[0,1],[0,0]]]}
  self.assertEqual(geometry_key(POLYGON),geometry_key(reversed_ring));self.assertNotEqual(geometry_key(POLYGON),geometry_key(changed))
 def test_missing_cache_does_not_fall_back_to_network(self):
  with tempfile.TemporaryDirectory() as folder:
   p=Path(folder)
   contents={'old-summary.json':{'districtGeneration':'old','products':[{'id':'missing','state':'read'}]},'old-manifest.json':{'aoi':POLYGON},'manifest.json':{'generated_at':'new','aoi':POLYGON},'candidates.json':{'features':[]}}
   for name,data in contents.items():(p/name).write_text(json.dumps(data))
   args=SimpleNamespace(prior_summary=p/'old-summary.json',prior_manifest=p/'old-manifest.json',manifest=p/'manifest.json',candidates=p/'candidates.json',cache=p/'cache')
   with patch('scripts.refresh_cached_burn_context.read_item') as read:
    with self.assertRaisesRegex(ValueError,'network fallback is forbidden'):refresh(args)
    read.assert_not_called()
if __name__=='__main__':unittest.main()
