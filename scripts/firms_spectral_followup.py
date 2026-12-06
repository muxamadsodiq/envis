"""Five frozen FIRMS cases: local dated Sentinel-2 pairs and preselected controls."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import hashlib
import json
import math
from pathlib import Path
import re

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_geom
from scipy.ndimage import binary_erosion
from shapely.geometry import shape,mapping
from shapely.strtree import STRtree
from scripts import monitor

CRS='EPSG:32642'

def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def timestamp(value):return datetime.fromisoformat(value.replace('Z','+00:00'))

def spectral_values(red,nir,swir,scl):
 valid=binary_erosion(np.isin(scl,[4,5]),iterations=1,border_value=0)
 valid&=np.isfinite(red)&np.isfinite(nir)&np.isfinite(swir)&(red>=0)&(nir>=0)&(swir>=0)&(red<=1)&(nir<=1)&(swir<=1)&(nir+swir>.01)&(nir+red>.01)
 nbr=np.full(red.shape,np.nan,dtype='float32');ndvi=nbr.copy();nbr[valid]=(nir[valid]-swir[valid])/(nir[valid]+swir[valid]);ndvi[valid]=(nir[valid]-red[valid])/(nir[valid]+red[valid])
 return nbr,ndvi,valid


def pair_metrics(pre,post,prevalid,postvalid,target,control):
 joint=prevalid&postvalid&np.isfinite(pre)&np.isfinite(post);t=joint&target;c=joint&control;nt=int(t.sum());nc=int(c.sum());fraction=nt/int(target.sum()) if target.any() else 0
 enough=nt>=10 and fraction>=.7 and nc>=50
 td=(pre-post)[t];cd=(pre-post)[c]
 return {'status':'supported_spectral_pair' if enough else 'insufficient_support','candidateValidCentres':nt,'candidateGridCentres':int(target.sum()),'candidateCoverageFraction':fraction,'matchedControlValidCentres':nc,
 'targetMedianPreNbr':float(np.median(pre[t])) if nt else None,'targetMedianPostNbr':float(np.median(post[t])) if nt else None,
 'controlMedianPreNbr':float(np.median(pre[c])) if nc else None,'controlMedianPostNbr':float(np.median(post[c])) if nc else None,
 'targetMedianDnbr':float(np.median(td)) if nt else None,'controlMedianDnbr':float(np.median(cd)) if nc else None,
 'medianControlAdjustedDnbr':float(np.median(td)-np.median(cd)) if enough else None,
 'targetDnbrQuartiles':np.quantile(td,[.25,.5,.75]).tolist() if nt else None,'controlDnbrQuartiles':np.quantile(cd,[.25,.5,.75]).tolist() if nc else None,
 'cause':'unknown','accuracyPercent':None}


def select_items(target,items):
 geometry=shape(target['candidate']['geometry']);event=timestamp(target['match']['observedAt']);groups=defaultdict(list)
 for item in items:
  prop=item['properties'];orbit=re.search(r'_R(\d+)_',prop.get('s2:product_uri',''));key=(prop.get('grid:code'),orbit.group(1) if orbit else None)
  if None in key:continue
  fraction=shape(item['geometry']).intersection(geometry).area/geometry.area
  if fraction<.999:continue
  groups[key].append(item)
 choices=[]
 for key,group in groups.items():
  pre=sorted([f for f in group if timestamp(f['properties']['datetime'])<event],key=lambda f:(-timestamp(f['properties']['datetime']).timestamp(),f['id']))
  post=sorted([f for f in group if timestamp(f['properties']['datetime'])>event],key=lambda f:(timestamp(f['properties']['datetime']).timestamp(),f['id']))
  def unique(items):
   seen=set();out=[]
   for f in items:
    day=f['properties']['datetime'][:10]
    if day not in seen:out.append(f);seen.add(day)
   return out[:2]
  pre,post=unique(pre),unique(post)
  if pre and post:choices.append(((timestamp(post[0]['properties']['datetime'])-timestamp(pre[0]['properties']['datetime'])).total_seconds(),key,pre,post))
 if not choices:return {'status':'no_same_orbit_bracket','pre':[],'post':[]}
 _,key,pre,post=min(choices,key=lambda x:(x[0],x[1]));return {'status':'selected','gridCode':key[0],'relativeOrbit':key[1],'pre':pre,'post':post}


def save_tif(path,cube,grid,names):
 cube=np.asarray(cube,dtype='float32')
 with rasterio.open(path,'w',driver='GTiff',height=cube.shape[1],width=cube.shape[2],count=cube.shape[0],dtype='float32',crs=CRS,transform=grid,compress='deflate',nodata=np.nan) as dst:
  dst.write(cube)
  for i,name in enumerate(names,1):dst.set_band_description(i,name)


def read_scene(item,grid,height,width,folder):
 path=folder/(item['id']+'.tif');meta={'id':item['id'],'datetime':item['properties']['datetime'],'platform':item['properties']['platform'],'sceneCloudMetadataPercent':item['properties'].get('eo:cloud_cover'),'sunElevation':item['properties'].get('view:sun_elevation'),'sunAzimuth':item['properties'].get('view:sun_azimuth'),
 'assets':{b:{'href':item['assets'][b]['href'],'rasterBands':item['assets'][b].get('raster:bands'),'eoBands':item['assets'][b].get('eo:bands')} for b in ('red','nir08','swir22','scl')}}
 try:
  native=[item['assets'][b]['proj:transform'] for b in ('nir08','swir22','scl')]
  if not all(t==native[0] for t in native) or native[0][0]!=20 or native[0][4]!=-20 or abs((grid.c-native[0][2])%20)>1e-7 or abs((grid.f-native[0][5])%20)>1e-7:raise ValueError('NBR grid phase mismatch')
  meta['nativeNbrGridVerified']=True;meta['sourceNative20mTransform']=native[0]
  if path.exists():
   with rasterio.open(path) as src:array=src.read()
  else:
   for b in ('red','nir08','swir22'):
    band=item['assets'][b]['raster:bands'][0]
    if not all(k in band for k in ('scale','offset')):raise ValueError('Missing explicit calibration')
   if item['assets']['nir08']['eo:bands'][0]['name']!='B8A' or item['assets']['swir22']['eo:bands'][0]['name']!='B12':raise ValueError('Unexpected NBR bands')
   with ThreadPoolExecutor(max_workers=4) as pool:bands=list(pool.map(lambda b:monitor.window(item['assets'][b],CRS,grid,height,width,b),('red','nir08','swir22','scl')))
   nbr,ndvi,valid=spectral_values(*bands);array=np.stack([*bands,nbr,ndvi,valid.astype('float32')]);save_tif(path,array,grid,['red_reflectance','B8A_reflectance','B12_reflectance','SCL','NBR','NDVI_B8A_red','valid'])
  meta.update(status='read',path=path.name,sha256=digest(path));return array,meta
 except Exception as error:meta.update(status='unavailable',errorType=type(error).__name__);return None,meta


def run(args):
 selection=json.loads((args.work/'selection.json').read_text());monitor.RASTER_CACHE=args.work/'range-cache'
 plans={}
 for target in selection['targets']:
  catalog=json.loads((args.work/f'{target["id"]}-catalog.json').read_text());plans[target['id']]=select_items(target,catalog['features'])
 plan={'lockedAt':datetime.now(timezone.utc).isoformat(),'selectionSha256':digest(args.work/'selection.json'),'selectionRule':'Full candidate coverage >=99.9%; common MGRS tile and relative orbit, shortest nearest pre/post time span then tile/orbit lexicographic tie-break; closest two unique dates on each side; all selected before imagery reads','targets':plans}
 planpath=args.work/'scene-plan.json'
 if planpath.exists():
  saved=json.loads(planpath.read_text())
  if saved['targets']!=plans or saved['selectionSha256']!=plan['selectionSha256']:raise ValueError('Frozen scene plan differs')
 else:planpath.write_text(json.dumps(plan,indent=2))
 candidates=json.loads(args.candidates.read_text());assert digest(args.candidates)==selection['candidateSha256']
 polygons=[shape(transform_geom('EPSG:4326',CRS,f['geometry'])) for f in candidates['features']];tree=STRtree(polygons)
 hotspots=json.loads(args.hotspots.read_text())['features'];results=[]
 terrain_hash=digest(args.terrain)
 for target in selection['targets']:
  identity=target['id'];folder=args.work/identity;folder.mkdir(exist_ok=True);geometry=shape(transform_geom('EPSG:4326',CRS,target['candidate']['geometry']));region=geometry.buffer(1550);left,bottom,right,top=region.bounds;left=math.floor(left/20)*20;top=math.ceil(top/20)*20;width=math.ceil((right-left)/20);height=math.ceil((top-bottom)/20);grid=from_origin(left,top,20,20)
  mask=lambda g:geometry_mask([mapping(g)],(height,width),grid,invert=True)
  inside=mask(geometry);record={'id':identity,'candidateYear':target['match']['candidateYear'],'hotspotId':target['match']['hotspotId'],'hotspotUtc':target['match']['observedAt'],'windowStart':target['windowStart'],'windowEnd':target['windowEnd'],'candidateGridCentres':int(inside.sum()),'grid':{'crs':CRS,'transform':list(grid)[:6],'height':height,'width':width},'scenes':[],'pairs':[],'cause':'unknown'}
  if inside.sum()<10:record.update(status='insufficient_native_candidate_centres',reason='Fixed 10-centre minimum fails before optical reads');results.append(record);print(identity,record['status'],int(inside.sum()),flush=True);continue
  if plans[identity]['status']!='selected':record.update(status='no_same_orbit_bracket');results.append(record);continue
  control_base=mask(geometry.buffer(1500))&~mask(geometry.buffer(500))
  nearby=[mapping(polygons[int(i)].buffer(40)) for i in tree.query(region,predicate='intersects')]
  if nearby:control_base&=~geometry_mask(nearby,(height,width),grid,invert=True)
  for h in hotspots:
   hp=h['properties']
   if hp['accepted'] and target['windowStart']<=hp['date']<=target['windowEnd']:
    point=shape(transform_geom('EPSG:4326',CRS,h['geometry']));buffer=point.buffer(hp['screenRadiusM']+100)
    if buffer.intersects(region):control_base&=~mask(buffer)
  with rasterio.open(args.terrain) as terrain:
   with WarpedVRT(terrain,crs=CRS,transform=grid,width=width,height=height,resampling=Resampling.nearest,nodata=np.nan,dtype='float32') as vrt:terrain_data=vrt.read(masked=True).filled(np.nan)
  elev,slope,aspect=terrain_data;med_elev=float(np.nanmedian(elev[inside]));med_slope=float(np.nanmedian(slope[inside]));angles=np.deg2rad(aspect[inside]);med_aspect=float(np.rad2deg(np.arctan2(np.nanmean(np.sin(angles)),np.nanmean(np.cos(angles))))%360)
  control_base&=np.isfinite(elev)&np.isfinite(slope)&(np.abs(elev-med_elev)<=50)&(np.abs(slope-med_slope)<=5)
  if med_slope>=5:control_base&=np.isfinite(aspect)&(np.abs((aspect-med_aspect+180)%360-180)<=45)
  record['terrainMatch']={'nativeResolutionM':30,'nearestResampledGridM':20,'medianCandidateElevationM':med_elev,'medianCandidateSlopeDeg':med_slope,'meanCircularAspectDeg':med_aspect,'aspectUsed':med_slope>=5,'terrainMatchedControlCentres':int(control_base.sum()),'terrainSourceSha256':terrain_hash}
  save_tif(folder/'terrain-and-masks.tif',[elev,slope,aspect,inside,control_base],grid,['elevation','slope','aspect','candidate','terrain_control_pool'])
  before=[]
  # All control masks use PRE values only and are persisted before any POST image is read.
  for item in plans[identity]['pre']:
   array,meta=read_scene(item,grid,height,width,folder);record['scenes'].append(meta)
   if array is not None:meta['candidateSclCounts']={str(int(k)):int(v) for k,v in zip(*np.unique(array[3][inside & np.isfinite(array[3])],return_counts=True))};meta['candidateValidCentres']=int((inside&array[6].astype(bool)).sum())
   if array is None:continue
   valid=array[6].astype(bool);good=inside&valid;controls=np.zeros_like(inside)
   if good.any():
    pre_nbr=float(np.median(array[4][good]));pre_ndvi=float(np.median(array[5][good]));controls=control_base&valid&(np.abs(array[4]-pre_nbr)<=.10)&(np.abs(array[5]-pre_ndvi)<=.15)
    meta.update(candidatePreMedianNbr=pre_nbr,candidatePreMedianNdvi=pre_ndvi)
   meta['preselectedControlCentres']=int(controls.sum());cp=folder/(item['id']+'-controls.tif');save_tif(cp,[controls],grid,['control_selected_without_post_values']);meta['controlMask']=cp.name;meta['controlMaskSha256']=digest(cp);before.append((item,array,controls))
  after=[]
  for item in plans[identity]['post']:
   array,meta=read_scene(item,grid,height,width,folder);record['scenes'].append(meta)
   if array is not None:meta['candidateSclCounts']={str(int(k)):int(v) for k,v in zip(*np.unique(array[3][inside & np.isfinite(array[3])],return_counts=True))};meta['candidateValidCentres']=int((inside&array[6].astype(bool)).sum())
   if array is not None:after.append((item,array))
  for pre,pa,controls in before:
   for post,po in after:
    assert timestamp(pre['properties']['datetime'])<timestamp(record['hotspotUtc'])<timestamp(post['properties']['datetime'])
    metrics=pair_metrics(pa[4],po[4],pa[6].astype(bool),po[6].astype(bool),inside,controls)
    metrics.update(preScene=pre['id'],postScene=post['id'],preUtc=pre['properties']['datetime'],postUtc=post['properties']['datetime'],bracketDays=(timestamp(post['properties']['datetime'])-timestamp(pre['properties']['datetime'])).total_seconds()/86400)
    joint=pa[6].astype(bool)&po[6].astype(bool);target_joint=joint&inside;control_joint=joint&controls
    for label,which in [('target',target_joint),('control',control_joint)]:
     metrics[label+'MedianPreNdvi']=float(np.median(pa[5][which])) if which.any() else None
     metrics[label+'MedianPostNdvi']=float(np.median(po[5][which])) if which.any() else None
     metrics[label+'MedianElevationM']=float(np.nanmedian(elev[which])) if which.any() else None
     metrics[label+'MedianSlopeDeg']=float(np.nanmedian(slope[which])) if which.any() else None
    record['pairs'].append(metrics)
  supported=[p for p in record['pairs'] if p['status']=='supported_spectral_pair'];record['selectedPair']=min(supported,key=lambda p:(p['bracketDays'],p['preUtc'],p['postUtc'])) if supported else None
  record['status']='spectral_pairs_available_cause_unknown' if supported else 'insufficient_matched_pair_support';record['artifacts']=[{'file':f'{identity}/{p.name}','sha256':digest(p)} for p in sorted(folder.glob('*.tif'))];results.append(record);print(identity,record['status'],[(r['candidateValidCentres'],r['matchedControlValidCentres'],r['medianControlAdjustedDnbr']) for r in record['pairs']],flush=True)
 summary={'schemaVersion':1,'checkedAt':datetime.now(timezone.utc).isoformat(),'districtGeneration':selection['districtGeneration'],'candidateSha256':selection['candidateSha256'],'selectionSha256':digest(args.work/'selection.json'),'scenePlanSha256':digest(planpath),'rules':selection['rules'],'targets':results,'source':'Sentinel-2 Collection 1 L2A, Element84 Earth Search, per-asset scale/offset calibration','sourceCatalog':'https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a','terrainSource':'https://registry.opendata.aws/copernicus-dem/','causesAssigned':0,'accuracyPercent':None,
 'limitations':['This is event-season follow-up, not the original July–August endpoint comparison. No individual spectral pair proves forest loss or identifies a cause.','B8A and B12 are native 20 m; red is bilinearly resampled from 10 m. Terrain matching uses native 30 m DEM-derived attributes resampled nearest to the 20 m grid.','Controls exclude model candidates and known FIRMS proximity screens but can still contain unobserved disturbance; they are observational matches, not randomized controls.','SCL/cloud dilation does not remove all haze, shadow, BRDF, phenology, harvest, moisture or mixed-pixel effects.','Control-adjusted dNBR is target median difference minus matched control median difference. Pixels are spatially correlated; no confidence interval or accuracy claim is made.','All frozen targets and failures are retained. No windows or thresholds are relaxed after pixel outcomes.']}
 (args.work/'summary.json').write_text(json.dumps(summary,indent=2));print('Finished',args.work,flush=True)

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--work',type=Path,required=True);p.add_argument('--candidates',type=Path,required=True);p.add_argument('--hotspots',type=Path,required=True);p.add_argument('--terrain',type=Path,required=True);run(p.parse_args())
