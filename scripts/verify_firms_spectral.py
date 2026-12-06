"""Independently recalculate frozen FIRMS spectral artifacts before copying a report."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.transform import Affine
from rasterio.warp import transform_geom
from scipy.ndimage import binary_erosion


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def verify(work):
 summary=json.loads((work/'summary.json').read_text());selection=json.loads((work/'selection.json').read_text());plan=json.loads((work/'scene-plan.json').read_text())
 assert digest(work/'selection.json')==summary['selectionSha256']==plan['selectionSha256']
 assert digest(work/'scene-plan.json')==summary['scenePlanSha256'];assert len(summary['targets'])==len(selection['targets'])==5
 scenes_checked=pairs_checked=controls_checked=0
 for target,chosen in zip(summary['targets'],selection['targets']):
  assert target['id']==chosen['id'] and target['cause']=='unknown';folder=work/target['id']
  if target['candidateGridCentres']<10:
   assert target['status']=='insufficient_native_candidate_centres' and not target['pairs'];continue
  with rasterio.open(folder/'terrain-and-masks.tif') as src:
   terrain=src.read();grid=src.transform;dims=src.shape
   inside=geometry_mask([transform_geom('EPSG:4326','EPSG:32642',chosen['candidate']['geometry'])],dims,grid,invert=True)
   assert np.array_equal(inside,terrain[3].astype(bool));pool=terrain[4].astype(bool)
  arrays={}
  for scene in target['scenes']:
   assert scene['status']=='read' and scene['nativeNbrGridVerified'] and digest(folder/scene['path'])==scene['sha256']
   with rasterio.open(folder/scene['path']) as src:data=src.read();assert src.transform==grid and src.shape==dims
   red,nir,swir,scl,nbr,ndvi,valid=data
   good=binary_erosion(np.isin(scl,[4,5]),iterations=1,border_value=0)&np.isfinite(red)&np.isfinite(nir)&np.isfinite(swir)&(red>=0)&(nir>=0)&(swir>=0)&(red<=1)&(nir<=1)&(swir<=1)&(nir+swir>.01)&(nir+red>.01)
   assert np.array_equal(good,valid.astype(bool))
   assert np.allclose(nbr[good],(nir[good]-swir[good])/(nir[good]+swir[good]))
   assert np.allclose(ndvi[good],(nir[good]-red[good])/(nir[good]+red[good]));arrays[scene['id']]=data;scenes_checked+=1
   if 'controlMask' in scene:
    assert digest(folder/scene['controlMask'])==scene['controlMaskSha256']
    with rasterio.open(folder/scene['controlMask']) as src:controls=src.read(1).astype(bool)
    target_good=inside&good;expected=np.zeros_like(inside)
    if target_good.any():expected=pool&good&(np.abs(nbr-np.median(nbr[target_good]))<=.10)&(np.abs(ndvi-np.median(ndvi[target_good]))<=.15)
    assert np.array_equal(controls,expected);controls_checked+=1
  for pair in target['pairs']:
   pre=arrays[pair['preScene']];post=arrays[pair['postScene']];scene=next(s for s in target['scenes'] if s['id']==pair['preScene'])
   with rasterio.open(folder/scene['controlMask']) as src:controls=src.read(1).astype(bool)
   joint=pre[6].astype(bool)&post[6].astype(bool);ta=joint&inside;co=joint&controls;delta=pre[4]-post[4]
   assert ta.sum()==pair['candidateValidCentres'] and co.sum()==pair['matchedControlValidCentres']
   sufficient=ta.sum()>=10 and ta.sum()/inside.sum()>=.7 and co.sum()>=50
   assert sufficient==(pair['status']=='supported_spectral_pair')
   if sufficient:assert abs(float(np.median(delta[ta])-np.median(delta[co]))-pair['medianControlAdjustedDnbr'])<1e-7
   else:assert pair['medianControlAdjustedDnbr'] is None
   for prefix,mask in [('target',ta),('control',co)]:
    if mask.any():
     for key,value in [('MedianPreNbr',np.median(pre[4][mask])),('MedianPostNbr',np.median(post[4][mask])),('MedianDnbr',np.median(delta[mask])),('MedianPreNdvi',np.median(pre[5][mask])),('MedianPostNdvi',np.median(post[5][mask]))]:assert abs(float(value)-pair[prefix+key])<1e-7
   parse=lambda x:datetime.fromisoformat(x.replace('Z','+00:00'))
   assert parse(pair['preUtc'])<parse(target['hotspotUtc'])<parse(pair['postUtc'])
   assert chosen['windowStart']<=pair['preUtc'][:10]<=chosen['windowEnd'] and chosen['windowStart']<=pair['postUtc'][:10]<=chosen['windowEnd'];assert pair['cause']=='unknown';pairs_checked+=1
  for artifact in target['artifacts']:assert digest(work/artifact['file'])==artifact['sha256']
 direct=json.loads((work/'direct-source-check.json').read_text());assert len(direct)==4
 items={f['id']:f for f in plan['targets']['BOS-00714']['pre']+plan['targets']['BOS-00714']['post']}
 for check in direct:
  asset=items[check['scene']]['assets'][check['band']];row,col=check['sourcePixel'];xy=Affine(*asset['proj:transform'])*(col+.5,row+.5)
  with rasterio.open(work/'BOS-00714'/f'{check["scene"]}.tif') as src:
   rr,cc=src.index(*xy);actual=float(src.read(2 if check['band']=='nir08' else 3)[rr,cc])
  calibration=asset['raster:bands'][0];expected=check['sourceRawDn']*calibration['scale']+calibration['offset'];assert abs(actual-expected)<1e-6 and abs(actual-check['savedValue'])<1e-6
 report={'frozenTargetsVerified':5,'calibratedSceneChipsVerified':scenes_checked,'preOnlyControlMasksRecomputed':controls_checked,'exactDatedPairMetricsRecomputed':pairs_checked,'directOriginalCogPixelChecksVerified':len(direct),'causesAssigned':0,'selectionSha256':digest(work/'selection.json'),'scenePlanSha256':digest(work/'scene-plan.json'),'summarySha256':digest(work/'summary.json')}
 (work/'verification.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2));return report

if __name__=='__main__':
 parser=argparse.ArgumentParser();parser.add_argument('--work',type=Path,required=True);verify(parser.parse_args().work)
