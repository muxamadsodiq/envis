"""Watch the pilot for persistent vegetation declines using public Sentinel-2 L2A."""
import argparse
import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import warnings
import time
from uuid import uuid4
from zoneinfo import ZoneInfo

import numpy as np
import rasterio
from rasterio.transform import from_bounds, xy
from rasterio.vrt import WarpedVRT
from rasterio.warp import Resampling, transform, transform_bounds, transform_geom
import requests
from scipy.ndimage import find_objects, label
from shapely.geometry import mapping, shape, box
from shapely.ops import unary_union


STAC = 'https://earth-search.aws.element84.com/v1/search'
BOX = (69.94, 41.5, 70.06, 41.550705)
CRS = 'EPSG:32642'
TARGET_BOX = (70.0, 41.52, 70.012, 41.529)
RASTER_CACHE = None


def catalogue(start, end, bounds=BOX, cloud_max=65, limit=100, paginate=True):
    params={'collections':'sentinel-2-c1-l2a','bbox':','.join(map(str,bounds)),
            'datetime':f'{start}T00:00:00Z/{end}T23:59:59Z','limit':limit,
            'sortby':'-properties.datetime'}
    url=STAC; items=[]
    for page in range(4):
        response=requests.get(url,params=params,timeout=25)
        response.raise_for_status(); payload=response.json(); items.extend(payload['features'])
        following=next((link for link in payload.get('links',[]) if link['rel']=='next'),None)
        if not following or not paginate:
            matched=payload.get('numberMatched',payload.get('context',{}).get('matched'))
            if paginate and matched is not None and int(matched)>len(items):
                raise ValueError('Catalog omitted matching scenes; result is incomplete')
            return [item for item in items if cloud_max is None or item['properties'].get('eo:cloud_cover',100)<=cloud_max]
        if following.get('method','GET')!='GET' or not following['href'].startswith(STAC):
            raise ValueError('Unsupported catalog pagination; result is incomplete')
        url=following['href'];params=None
    raise ValueError('Catalog pagination limit reached; result is incomplete')


def guarded_scope(operation, scope):
    checked=datetime.now(timezone.utc).isoformat()
    try:
        return operation()
    except (requests.RequestException, OSError, ValueError, KeyError, TypeError, rasterio.errors.RasterioError) as error:
        response=getattr(error,'response',None)
        rate_limited=response is not None and response.status_code==429
        retry=3600
        if rate_limited:
            try:retry=max(60,min(86400,int(response.headers.get('Retry-After',3600))))
            except ValueError:pass
        return {'scope':scope,'checkedAt':checked,'status':'rate_limited' if rate_limited else 'unavailable',
                'errorType':type(error).__name__,'retryAfterSeconds':retry,
                'interpretation':'Evidence unavailable; current change remains unknown. This is not a no-loss result.'}


def district_availability(today, manifest_path):
    manifest=json.loads(manifest_path.read_text()); geometry=shape(manifest['aoi'])
    checked=datetime.now(timezone.utc).isoformat();start=today-timedelta(days=30)
    items=catalogue(start,today,bounds=geometry.bounds,cloud_max=None)
    district=shape(transform_geom('EPSG:4326',CRS,mapping(geometry)))
    footprints=[];scenes=[];by_date={}
    for item in items:
        clipped=shape(transform_geom('EPSG:4326',CRS,item['geometry'])).intersection(district)
        if clipped.is_empty or clipped.area<=0:continue
        footprints.append(clipped);by_date.setdefault(day(item),[]).append(clipped)
        scenes.append({'id':item['id'],'observedAt':item['properties']['datetime'],
                       'sceneCloudPercent':item['properties'].get('eo:cloud_cover'),
                       'districtFootprintCoveragePercent':round(100*clipped.area/district.area,3),
                       'footprint':transform_geom(CRS,'EPSG:4326',mapping(clipped))})
    latest=sorted(scenes,key=lambda scene:scene['observedAt'],reverse=True)[:1]
    if not latest:
        fallback=catalogue(date(2018,1,1),today,bounds=geometry.bounds,cloud_max=None,limit=12,paginate=False)
        latest=[{'id':item['id'],'observedAt':item['properties']['datetime'],
                 'sceneCloudPercent':item['properties'].get('eo:cloud_cover')}
                for item in fallback if shape(item['geometry']).intersects(geometry)][:1]
    return {'scope':'Bo‘stonliq district','checkedAt':checked,'queryStartDate':start.isoformat(),
            'queryEndDate':today.isoformat(),'districtGeneration':manifest.get('generated_at'),
            'sourceCatalogue':STAC,'sourceCollection':'sentinel-2-c1-l2a',
            'status':'catalogue_available' if scenes else 'no_recent_catalog_items',
            'evidenceType':'acquisition_metadata_only','sceneCount':len(scenes),
            'observationDates':sorted(by_date),'latestCataloguedObservation':latest[0] if latest else None,
            'footprintCoveragePercent':round(100*unary_union(footprints).area/district.area,3) if footprints else 0,
            'clearPixelCoveragePercent':None,'scenes':scenes,
            'dailyFootprintCoveragePercent':{day:round(100*unary_union(polygons).area/district.area,3) for day,polygons in sorted(by_date.items())},
            'interpretation':'Catalog footprints and whole-scene cloud metadata only. No district pixels were analysed; this does not measure clear coverage or forest loss.'}


def day(item):
    return item['properties']['datetime'][:10]


def group_days(items, limit):
    periods = {}
    for item in items:
        periods.setdefault(day(item), []).append(item)
    groups = sorted(periods.values(), key=lambda group: day(group[0]), reverse=True)[:limit]
    return [sorted(group,key=lambda item:item['properties'].get('eo:cloud_cover',100)) for group in groups]


def window(asset, crs, grid, height, width, kind, *, overview_level=None):
    cached=None
    if RASTER_CACHE is not None:
        RASTER_CACHE.mkdir(parents=True,exist_ok=True)
        identity = [asset, str(crs), list(grid), height, width, kind]
        if overview_level is not None:
            identity.append(overview_level)
        key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
        cached=RASTER_CACHE/f'{key}.npy'
        if cached.is_file() and time.time()-cached.stat().st_mtime<7*86400:
            try:
                saved=np.load(cached,allow_pickle=False)
                if saved.shape==(height,width):return saved
            except (OSError,ValueError):pass
    href = asset.get('alternate', {}).get('s3', {}).get('href', asset['href'])
    open_options = {} if overview_level is None else {'overview_level': overview_level}
    with rasterio.Env(AWS_NO_SIGN_REQUEST='YES',GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR',
                      GDAL_HTTP_TIMEOUT='24',GDAL_HTTP_MAX_RETRY='1'), rasterio.open(href, **open_options) as raster:
        mode = Resampling.nearest if kind == 'scl' else Resampling.bilinear
        with WarpedVRT(raster,crs=crs,transform=grid,width=width,height=height,
                       resampling=mode,dtype='float32',nodata=np.nan) as tile:
            data = tile.read(1,masked=True).filled(np.nan)
    if kind != 'scl':
        band = asset.get('raster:bands',[{}])[0]
        scale, offset = band.get('scale',0.0001), band.get('offset',0)
        data = data * scale + offset
    if cached is not None:
        temporary=cached.with_suffix(f'.{uuid4().hex}.tmp')
        with temporary.open('wb') as stream:np.save(stream,data,allow_pickle=False)
        temporary.replace(cached)
    return data


def daily(groups, grid, height, width):
    layers, identifiers = [], []
    for group in groups:
        mosaic = np.full((height,width),np.nan,dtype='float32')
        used = []
        for item in group:
            assets = item['assets']
            try:
                scl = window(assets['scl'],CRS,grid,height,width,'scl')
                clear = np.isin(scl,[4,5,6,7]) & ~np.isfinite(mosaic)
                if not clear.any():
                    continue
                red = window(assets['red'],CRS,grid,height,width,'red')
                nir = window(assets['nir'],CRS,grid,height,width,'nir')
            except (rasterio.errors.RasterioError,KeyError) as error:
                print(f"{item['id']}: {type(error).__name__}",flush=True)
                continue
            valid = clear & (red >= 0) & (nir > 0) & (nir + red > 0.01)
            if not valid.any():
                continue
            mosaic[valid] = (nir[valid] - red[valid]) / (nir[valid] + red[valid])
            used.append(item['id'])
        if used:
            layers.append(mosaic)
            identifiers.append({'date':day(group[0]),'scene_ids':used})
    return layers, identifiers


def limited_target(today):
    """One fixed approximately 1 km² target, latest day only; not a loss detector."""
    result={'scope':'Fixed Chimgan–Chorvoq evidence target','bbox':TARGET_BOX,
            'sourceCatalogue':STAC,'sourceCollection':'sentinel-2-c1-l2a',
            'checkedAt':datetime.now(timezone.utc).isoformat(),'queryEndDate':today.isoformat(),
            'queryStartDate':(today-timedelta(days=30)).isoformat(),
            'status':'no_recent_catalog_items','observationDate':None,'sceneIds':[],
            'clearPixelCoveragePercent':None,'ndviMedian':None,'gridMetres':20,
            'interpretation':'Single-date quality-masked NDVI in this fixed small target only; no district-wide change or forest-loss conclusion.'}
    items=catalogue(today-timedelta(days=30),today,bounds=TARGET_BOX,cloud_max=None)
    groups=group_days(items,1)
    if not groups:return result
    group=groups[0][:2]
    west,south,east,north=transform_bounds('EPSG:4326',CRS,*TARGET_BOX)
    width,height=int(np.ceil((east-west)/20)),int(np.ceil((north-south)/20))
    grid=from_bounds(west,south,east,north,width,height)
    values=np.full((height,width),np.nan,dtype='float32')
    result.update(observationDate=day(group[0]),observationAgeDays=(today-date.fromisoformat(day(group[0]))).days,
                  sceneIds=[item['id'] for item in group],
                  sceneCloudPercent=[item['properties'].get('eo:cloud_cover') for item in group],
                  totalPixels=height*width,clearSclClasses=[4,5,6])
    for item in group:
        assets=item['assets'];scl=window(assets['scl'],CRS,grid,height,width,'scl')
        clear=np.isin(scl,[4,5,6])&~np.isfinite(values)
        if not clear.any():continue
        red=window(assets['red'],CRS,grid,height,width,'red')
        nir=window(assets['nir'],CRS,grid,height,width,'nir')
        valid=clear&np.isfinite(red)&np.isfinite(nir)&(red>=0)&(nir>0)&(red+nir>.01)
        values[valid]=(nir[valid]-red[valid])/(nir[valid]+red[valid])
    valid=np.isfinite(values)
    result.update(status='observation_measured' if valid.any() else 'insufficient_clear_observation',
                  validPixels=int(valid.sum()),clearPixelCoveragePercent=round(100*float(valid.mean()),3),
                  ndviMedian=float(np.median(values[valid])) if valid.any() else None,
                  boundsAreaKm2=round((east-west)*(north-south)/1e6,4))
    return result


def run(today, forest):
    west,south,east,north = transform_bounds('EPSG:4326',CRS,*BOX)
    w,h = int(np.ceil((east-west)/10)),int(np.ceil((north-south)/10))
    grid = from_bounds(west,south,east,north,w,h)
    recent_groups = group_days(catalogue(today-timedelta(days=14),today),4)
    result = {'scope':'Chimgan–Chorvoq pilot','checkedAt':datetime.now(timezone.utc).isoformat(),
              'queryEndDate':today.isoformat(),'queryStartDate':(today-timedelta(days=14)).isoformat(),
              'bbox':BOX,'gridMetres':10,'status':'insufficient_recent_observations',
              'clearForestCoverage':None,'recent':[],'reference':[],'events':[],
              'interpretation':'Pilot-only candidate screening; insufficient observations or unobserved pixels remain unknown.'}
    result['catalogObservationDates']=sorted({day(group[0]) for group in recent_groups})
    if len(recent_groups)<2:
        return result
    baseline_groups = []
    for years in (1,2):
        prior = today.replace(year=today.year-years,day=min(today.day,28)) if today.month==2 else today.replace(year=today.year-years)
        baseline_groups.extend(group_days(catalogue(prior-timedelta(days=15),prior+timedelta(days=7)),3))
    with ThreadPoolExecutor(max_workers=2) as executor:
        one = executor.submit(daily,recent_groups,grid,h,w)
        two = executor.submit(daily,baseline_groups,grid,h,w)
        recent, recent_ids = one.result()
        baseline, baseline_ids = two.result()
    result['recent'],result['reference']=recent_ids,baseline_ids
    if len(recent)<2 or len(baseline)<3:
        result['status']='insufficient_clear_observations'
        return result
    with rasterio.open(forest) as raster:
        with WarpedVRT(raster,crs=CRS,transform=grid,width=w,height=h,resampling=Resampling.nearest) as area:
            forested=area.read(1)==1
    if not forested.any():
        result['status']='forest_mask_unavailable'
        return result
    past=np.array(baseline)
    current=np.array(recent)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore',RuntimeWarning)
        before=np.nanmedian(past,axis=0)
    usable=(np.count_nonzero(np.isfinite(past),axis=0)>=3)&(np.count_nonzero(np.isfinite(current),axis=0)>=2)&forested
    result.update(forestPixels=int(forested.sum()),usableForestPixels=int(usable.sum()),
                  clearForestCoverage=float(usable.sum()/forested.sum()))
    if not usable.any():
        result['status']='insufficient_joint_clear_coverage'
        return result
    drop=before[None,:,:]-current
    highest_current=np.max(np.where(np.isfinite(current),current,-np.inf),axis=0)
    candidate=usable&(np.count_nonzero(drop>=0.18,axis=0)>=2)&(before-highest_current>=0.18)
    linked,_=label(candidate)
    areas=np.bincount(linked.ravel())
    date_seen=max(entry['date']for entry in recent_ids)
    pixel_ha=(east-west)*(north-south)/w/h/10000
    for candidate_id, (row_window,column_window) in enumerate(find_objects(linked),1):
        area=areas[candidate_id]*pixel_ha
        if area<0.1:
            continue
        rows,cols=np.nonzero(linked[row_window,column_window]==candidate_id)
        east_m,north_m=xy(grid,float(np.mean(rows))+row_window.start,float(np.mean(cols))+column_window.start)
        longitude,latitude=transform(CRS,'EPSG:4326',[east_m],[north_m])
        stable_key=f'BOS-{round(east_m/60)}-{round(north_m/60)}-{today.year}'
        result['events'].append({'id':stable_key,'status':'candidate','observed_at':date_seen,
            'area_ha':round(float(area),3),
            'clear_coverage':round(float(usable.sum()/forested.sum()),5),
            'coordinates':[longitude[0],latitude[0]],
            'scene_ids':sorted({scene for entry in recent_ids for scene in entry['scene_ids']})})
    result.update(status='checked',clearForestCoverage=float(usable.sum()/forested.sum()),
                  thresholds={'ndviDecline':0.18,'recentClearDates':2,'baselineClearDates':3,'minimumAreaHectares':0.1})
    result['interpretation']='Persistent decline candidates in jointly clear pilot forest pixels only; unobserved pixels and causes remain unknown.'
    return result


def write_result(path, result):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix(f'.{uuid4().hex}.tmp')
    temporary.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    temporary.replace(path)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--day',type=date.fromisoformat,default=datetime.now(ZoneInfo('Asia/Tashkent')).date())
    parser.add_argument('--forest',type=Path,default=Path('web/data/forest/pilot/forest-2018.tif'))
    parser.add_argument('--output',type=Path,default=Path('run/monitor.json'))
    parser.add_argument('--district-manifest',type=Path,default=Path('web/data/forest/district/manifest.json'))
    parser.add_argument('--district-output',type=Path,default=Path('run/district-acquisitions.json'))
    parser.add_argument('--target-output',type=Path,default=Path('run/latest-target-evidence.json'))
    parser.add_argument('--raster-cache',type=Path,default=Path('run/monitor-raster-cache'))
    parser.add_argument('--catalog-only',action='store_true',help='Skip both pilot and small-target raster reads.')
    parser.add_argument('--pilot-every-hours',type=float,default=24,
                        help='Reuse a previous pilot analysis until this interval elapses; preserve its original checkedAt.')
    args=parser.parse_args()
    if args.day>datetime.now(ZoneInfo('Asia/Tashkent')).date():
        parser.error('A future day cannot be presented as observed data.')
    RASTER_CACHE=args.raster_cache
    if RASTER_CACHE.exists():
        for cached in RASTER_CACHE.glob('*.npy'):
            if time.time()-cached.stat().st_mtime>=7*86400:cached.unlink(missing_ok=True)
    district=guarded_scope(lambda:district_availability(args.day,args.district_manifest),'Bo‘stonliq district')
    write_result(args.district_output,district)
    result=None
    if not args.catalog_only and args.output.is_file():
        try:
            previous=json.loads(args.output.read_text())
            elapsed=(datetime.now(timezone.utc)-datetime.fromisoformat(previous['checkedAt'])).total_seconds()
            if (previous.get('status') not in {'unavailable','rate_limited'}
                    and previous.get('queryEndDate')==args.day.isoformat() and 0<=elapsed<args.pilot_every_hours*3600):
                result=previous
                result.pop('retryAfterSeconds',None)
                result['reusedAt']=datetime.now(timezone.utc).isoformat()
        except (OSError,ValueError,KeyError,TypeError):pass
    if result is None:
        if args.catalog_only:
            result={'scope':'Chimgan–Chorvoq pilot','status':'not_checked_catalog_only',
                    'checkedAt':None,'events':[],'recent':[],'reference':[]}
        elif district['status']=='rate_limited':
            result={**district,'scope':'Chimgan–Chorvoq pilot'}
        else:
            result=guarded_scope(lambda:run(args.day,args.forest),'Chimgan–Chorvoq pilot')
    result.setdefault('events',[]);result.setdefault('recent',[]);result.setdefault('reference',[])
    target=({'status':'not_checked_catalog_only','checkedAt':None,'scope':'Fixed Chimgan–Chorvoq evidence target'}
            if args.catalog_only else {**district,'scope':'Fixed Chimgan–Chorvoq evidence target'}
            if district['status']=='rate_limited' else guarded_scope(lambda:limited_target(args.day),'Fixed Chimgan–Chorvoq evidence target'))
    write_result(args.target_output,target)
    district_summary = {key: value for key, value in district.items() if key != 'scenes'}
    result.update(monitorCheckedAt=datetime.now(timezone.utc).isoformat(),districtAvailability=district_summary,
                  latestTargetEvidence=target,
                  scheduling={'pilotMinimumIntervalHours':args.pilot_every_hours,'timezone':'Asia/Tashkent',
                              'rasterCacheMaxAgeDays':7},
                  retryAfterSeconds=max(scope.get('retryAfterSeconds',0) for scope in (result,district,target)))
    write_result(args.output,result)
    print(result['status'],len(result['recent']),len(result['reference']),len(result['events']),
          'district:',district['status'],'target:',target['status'],flush=True)
