import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from datetime import date
import numpy as np
import requests
from scripts import monitor


class MonitorTests(unittest.TestCase):
    def test_rate_limit_is_not_reported_as_empty_catalogue(self):
        response=requests.Response();response.status_code=429;response.url=monitor.STAC
        response.headers['Retry-After']='7200'
        with patch.object(monitor.requests,'get',return_value=response):
            result=monitor.guarded_scope(lambda:monitor.catalogue(date(2026,12,1),date(2026,12,6)), 'catalogue')
        self.assertEqual(result['status'],'rate_limited')
        self.assertEqual(result['retryAfterSeconds'],7200)
        self.assertNotIn('events',result)

    def test_failed_catalogue_is_not_a_no_loss_claim(self):
        with patch.object(monitor.requests,'get',side_effect=requests.Timeout):
            result=monitor.guarded_scope(lambda:monitor.catalogue(date(2026,12,1),date(2026,12,6)), 'catalogue')
        self.assertEqual(result['status'],'unavailable')
        self.assertIn('unknown',result['interpretation'])

    def test_cloudy_scene_footprint_is_availability_not_clear_coverage(self):
        geometry={'type':'Polygon','coordinates':[[[69.9,41.5],[70,41.5],[70,41.6],[69.9,41.6],[69.9,41.5]]]}
        scene={'id':'example','geometry':geometry,'properties':{'datetime':'2026-12-04T06:00:00Z','eo:cloud_cover':99},'assets':{}}
        with tempfile.TemporaryDirectory() as folder:
            manifest=Path(folder)/'manifest.json';manifest.write_text(json.dumps({'aoi':geometry,'generated_at':'release'}))
            with patch.object(monitor,'catalogue',return_value=[scene]):
                result=monitor.district_availability(date(2026,12,6),manifest)
        self.assertEqual(result['status'],'catalogue_available')
        self.assertAlmostEqual(result['footprintCoveragePercent'],100,places=3)
        self.assertEqual(result['scenes'][0]['sceneCloudPercent'],99)
        self.assertIsNone(result['clearPixelCoveragePercent'])
        self.assertEqual(result['observationDates'],['2026-12-04'])

    def test_no_joint_clear_forest_support_is_insufficient_not_checked(self):
        from rasterio.transform import from_bounds
        import rasterio
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'forest.tif'
            with rasterio.open(path,'w',driver='GTiff',width=2,height=2,count=1,dtype='uint8',crs='EPSG:4326',transform=from_bounds(*monitor.BOX,2,2)) as out:
                out.write(np.ones((2,2),dtype='uint8'),1)
            items=[{'properties':{'datetime':f'2026-12-0{i}T00:00:00Z'},'assets':{},'id':str(i)} for i in (1,2,3)]
            def fake_daily(groups,grid,height,width):
                return [np.full((height,width),np.nan,dtype='float32') for _ in groups],[{'date':g[0]['properties']['datetime'][:10],'scene_ids':[g[0]['id']]} for g in groups]
            with patch.object(monitor,'catalogue',return_value=items),patch.object(monitor,'daily',side_effect=fake_daily):
                result=monitor.run(date(2026,12,6),path)
            self.assertEqual(result['status'],'insufficient_joint_clear_coverage')
            self.assertEqual(result['clearForestCoverage'],0)
            self.assertEqual(result['events'],[])

    def test_repeated_small_crop_uses_saved_values_without_remote_reread(self):
        import rasterio
        from rasterio.transform import from_origin
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);path=root/'source.tif';grid=from_origin(500000,4600000,10,10)
            with rasterio.open(path,'w',driver='GTiff',width=2,height=2,count=1,dtype='float32',crs=monitor.CRS,transform=grid) as out:
                out.write(np.full((2,2),.2,dtype='float32'),1)
            asset={'href':str(path),'raster:bands':[{'scale':1,'offset':0}]}
            with patch.object(monitor,'RASTER_CACHE',root/'cache',create=True):
                first=monitor.window(asset,monitor.CRS,grid,2,2,'red')
                with patch.object(monitor.rasterio,'open',side_effect=AssertionError('Unexpected repeated source read')):
                    second=monitor.window(asset,monitor.CRS,grid,2,2,'red')
            np.testing.assert_array_equal(first,second)

    def test_latest_cloud_only_target_is_not_a_successful_change_check(self):
        scene={'id':'cloudy-scene','properties':{'datetime':'2026-12-04T06:00:00Z','eo:cloud_cover':99},'assets':{'scl':{'href':'example'}}}
        with patch.object(monitor,'catalogue',return_value=[scene]),patch.object(monitor,'window',side_effect=lambda asset,crs,grid,height,width,kind:np.full((height,width),9)):
            result=monitor.limited_target(date(2026,12,6))
        self.assertEqual(result['status'],'insufficient_clear_observation')
        self.assertEqual(result['clearPixelCoveragePercent'],0)
        self.assertIsNone(result['ndviMedian'])
        self.assertEqual(result['observationDate'],'2026-12-04')
        self.assertNotIn('events',result)

    def test_catalogue_without_next_link_cannot_hide_missing_scenes(self):
        response=requests.Response();response.status_code=200
        response._content=json.dumps({'features':[],'numberMatched':10,'links':[]}).encode()
        with patch.object(monitor.requests,'get',return_value=response):
            with self.assertRaisesRegex(ValueError,'incomplete'):
                monitor.catalogue(date(2026,12,1),date(2026,12,6))
