import json
import unittest
from scripts.temporal_publish_copy import public_evidence

class TemporalPublicCopyTests(unittest.TestCase):
    def fixtures(self):
        summary={'selection':{'districtGeneration':'generation','candidateSha256':'abc','manifestSha256':'def','lockedAt':'time','rule':'fixed','privatePath':'/home/ubuntu/private'},
          'targets':[{'id':'BOS-00001','privatePath':'/home/ubuntu/private','seasons':[{'year':2018,'scenes':[{'id':'S2A-public','date':'2018-07-01','token':'SECRET','email':'private@example.test'}]}]}]}
        original={'targets':{'BOS-00001':{'seasons':{'2018':[{'sha256':'public-hash','block':'private-block.npz','sources':[{'id':'S2A-original','date':'2018-07-01','path':'/home/ubuntu/private'}]}]}}}}
        water={'generated_from':'generation','loss_geojson_sha256':'abc','patches':{'BOS-00001':{'candidate_area_ha':106.55,'both_months_water_ha':106.53}}}
        return summary,{'targets':{}},original,water

    def test_public_copy_keeps_source_ids_but_drops_private_nested_fields(self):
        result=public_evidence(*self.fixtures())
        encoded=json.dumps(result)
        for private in ['/home/ubuntu','SECRET','private@example.test','private-block.npz']:
            self.assertNotIn(private,encoded)
        self.assertIn('S2A-public',encoded)
        self.assertIn('S2A-original',encoded)
        self.assertIn('public-hash',encoded)

    def test_water_evidence_must_match_original_generation_and_candidates(self):
        data=list(self.fixtures());data[3]['generated_from']='different-generation'
        with self.assertRaisesRegex(ValueError,'generation'):
            public_evidence(*data)
