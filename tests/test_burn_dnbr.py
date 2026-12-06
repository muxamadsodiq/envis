import unittest
import numpy as np
from scripts.burn_dnbr import paired_dnbr

class DnbrTests(unittest.TestCase):
    def test_dnbr_uses_nir_swir2_and_joint_clear_mask(self):
        before=np.full((6,1,4),1000,dtype='int16'); after=before.copy()
        before[1]=8000; before[3]=2000; after[1]=4000; after[3]=6000
        counts=np.array([[2,1,2,2]])
        before[3,0,2]=-32768
        after[1,0,3]=0; after[3,0,3]=0
        result=paired_dnbr(before,after,counts,np.full((1,4),2))
        self.assertAlmostEqual(result[0,0],.8,places=6)
        self.assertTrue(np.isnan(result[0,1:]).all())

    def test_unbracketed_burn_keeps_endpoint_metric_but_cause_unknown(self):
        import tempfile,json,hashlib
        from pathlib import Path
        from types import SimpleNamespace
        from rasterio.transform import from_origin
        from rasterio.warp import transform_geom
        from shapely.geometry import box,mapping
        from scripts.burn_dnbr import run
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); grid=from_origin(500000,4600000,10,10)
            geometry=transform_geom('EPSG:32642','EPSG:4326',mapping(box(500000,4599960,500040,4600000)))
            for year,nir,swir,day in [(2018,8000,2000,'2018-08-01'),(2025,4000,6000,'2025-07-01')]:
                bands=np.full((6,4,4),1000,dtype='int16');bands[1]=nir;bands[3]=swir
                np.savez(root/f'block-{year}.npz',bands=bands,counts=np.full((4,4),2),inside=np.ones((4,4),bool),
                    transform=np.array(grid)[:6],sources=json.dumps([{'date':day,'id':str(year),'boa_calibration':'asset-scale-offset'}]))
            candidate={'features':[{'geometry':geometry,'properties':{'id':'test'}}]}
            raw=json.dumps(candidate).encode();(root/'candidate.json').write_bytes(raw)
            evidence={'candidateSha256':hashlib.sha256(raw).hexdigest(),'limitations':[],
                'candidates':{'test':{'burnIds':['fire'],'state':'overlap_only','presumedCause':'unknown'}}}
            cells={'features':[{'geometry':geometry,'properties':{'id':'fire','date':'2025-07-02','uncertaintyDays':4}}]}
            (root/'evidence.json').write_text(json.dumps(evidence));(root/'cells.json').write_text(json.dumps(cells))
            run(SimpleNamespace(evidence=root/'evidence.json',candidates=root/'candidate.json',cells=root/'cells.json',cache=root,output=root/'out.json'))
            result=json.loads((root/'out.json').read_text())['candidates']['test']
            self.assertAlmostEqual(result['dnbr']['endpointMedianDnbr'],.8,places=6)
            self.assertEqual(result['dnbr']['endpointValidPixels'],16)
            self.assertFalse(result['dnbr']['compatible'])
            self.assertEqual(result['presumedCause'],'unknown')
