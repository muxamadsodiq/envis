"""Separate, version-linked MCD64A1 evidence; never edits district loss products."""
import argparse
import calendar
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.transform import Affine
from rasterio.warp import transform_bounds, transform_geom
from rasterio.windows import Window, from_bounds
import requests
from shapely.geometry import Polygon, mapping, shape
from shapely.strtree import STRtree

from scripts.burn_evidence import STAC, SOURCE, container, token_cache

GUIDE='https://lpdaac.usgs.gov/documents/1006/MCD64_User_Guide_V61.pdf'
ASSETS=('Burn_Date','QA','Burn_Date_Uncertainty')


def accepted_burns(burn, qa, year):
    # Conservative subset: valid land, full mapping period. Relabelled cells retained, flagged.
    return (burn>0)&(burn<=365+calendar.isleap(year))&((qa&7)==3)&((qa>>5)==0)


def classify_evidence(overlap, dnbr):
    if not overlap:
        return 'unknown','unknown'
    if (dnbr and dnbr.get('compatible') is True and dnbr.get('validPixels',0)>=10
            and dnbr.get('coverageFraction',0)>=.5 and np.isfinite(dnbr.get('medianDnbr',np.nan))
            and dnbr['medianDnbr']>=.18):
        return 'corroborated','possible fire'
    return 'overlap_only','unknown'


def overlap_candidates(candidates,cells):
    geometries=[shape(cell['geometry']) for cell in cells]
    tree=STRtree(geometries)
    result={}
    for feature in candidates['features']:
        p=feature['properties']; geometry=shape(feature['geometry'])
        matches=[int(i) for i in tree.query(geometry,predicate='intersects')
                 if int(cells[int(i)]['properties']['date'][:4])==int(p['year'])
                 and geometry.intersection(geometries[int(i)]).area>0]
        result[p['id']]={'year':int(p['year']), 'burnIds':[cells[i]['properties']['id'] for i in matches],
            'dates':sorted({cells[i]['properties']['date'] for i in matches}),
            'state':'overlap_only' if matches else 'unknown','presumedCause':'unknown',
            'dnbr':None, 'reason':'Compatible dNBR unavailable' if matches else 'No accepted same-year overlap in retrieved products; absence does not exclude fire'}
    return result


def query(year,bounds):
    response=requests.get(STAC+'/search',params={'collections':'modis-64A1-061',
        'bbox':','.join(map(str,bounds)), 'datetime':f'{year}-01-01T00:00:00Z/{year}-12-31T23:59:59Z',
        'limit':100},timeout=30)
    response.raise_for_status(); payload=response.json(); items=payload['features']
    # Small district/year queries fit one page; fail explicitly rather than silently truncate.
    if any(link['rel']=='next' for link in payload.get('links',[])):
        raise ValueError('Catalog query needs pagination; no incomplete result will be published')
    return items


def read_item(item,tokens,aoi,cache):
    identity=item['id']; period=item['properties']['start_datetime'][:10]; year=int(period[:4])
    cached=cache/f'{identity}.npz'
    try:
        if cached.is_file():
            with np.load(cached,allow_pickle=False) as saved:
                arrays={name:saved[name] for name in ASSETS}
                grid=Affine(*saved['transform']); crs=str(saved['crs'].item())
        else:
            arrays={}; grid=None
            for name in ASSETS:
                asset=item['assets'][name]
                uri=asset['href']+'?'+tokens[container(asset)]
                with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR',GDAL_HTTP_TIMEOUT='25',
                    GDAL_HTTP_MAX_RETRY='1',CPL_VSIL_CURL_USE_HEAD='NO'), rasterio.open(uri) as src:
                    if grid is None:
                        limits=transform_bounds('EPSG:4326',src.crs,*aoi.bounds)
                        requested=from_bounds(*limits,src.transform)
                        left,top=int(np.floor(requested.col_off)),int(np.floor(requested.row_off))
                        right,bottom=int(np.ceil(requested.col_off+requested.width)),int(np.ceil(requested.row_off+requested.height))
                        window=Window(left,top,right-left,bottom-top).intersection(Window(0,0,src.width,src.height))
                        grid=src.window_transform(window); crs=src.crs.to_wkt()
                    if src.window_transform(window)!=grid or src.crs!=crs:
                        raise ValueError('Unaligned MODIS QA or uncertainty grid')
                    arrays[name]=src.read(1,window=window,masked=True).astype('int16').filled(0 if name=='QA' else -1)
            np.savez_compressed(cached,**arrays,transform=np.array(grid)[:6],crs=crs)
        burn,qa,uncertainty=[arrays[name] for name in ASSETS]
        projected=transform_geom('EPSG:4326',crs,mapping(aoi))
        inside=geometry_mask([projected],burn.shape,grid,invert=True)
        valid_land=inside&((qa&3)==3)
        accepted=accepted_burns(burn,qa,year)
        cells=[]
        # Use the transformed native cell polygon, not its inflated geographic bounding box.
        for row,column in zip(*np.nonzero(accepted)):
            native=Polygon([grid*(column,row),grid*(column+1,row),grid*(column+1,row+1),grid*(column,row+1)])
            geometry=shape(transform_geom(crs,'EPSG:4326',mapping(native)))
            if not geometry.intersects(aoi) or geometry.intersection(aoi).area<=0:
                continue
            observed=date(year,1,1)+timedelta(days=int(burn[row,column])-1)
            cell_id=f'{identity}:{row}:{column}'
            cells.append({'type':'Feature','geometry':mapping(geometry.intersection(aoi)),
                'properties':{'id':cell_id,'item':identity,'productMonth':period[:7], 'date':observed.isoformat(),
                    'qa':int(qa[row,column]),'contextuallyRelabelled':bool(qa[row,column]&8),
                    'uncertaintyDays':int(uncertainty[row,column]) if uncertainty[row,column]>=0 else None,
                    'nativePixelAreaM2':abs(grid.a*grid.e)}})
        return {'id':identity,'month':period[:7],'state':'read','districtPixelCentres':int(inside.sum()),
                'validLandPixelCentres':int(valid_land.sum()),
                'fullPeriodValidLandPixelCentres':int((valid_land&((qa&4)==0)).sum()),
                'arraySha256':{name:hashlib.sha256(array.tobytes()).hexdigest() for name,array in arrays.items()}},cells
    except (OSError,ValueError,KeyError,rasterio.errors.RasterioError) as error:
        return {'id':identity,'month':period[:7],'state':'failed','errorType':type(error).__name__},[]


def run(args):
    manifest_bytes=args.manifest.read_bytes(); candidate_bytes=args.candidates.read_bytes()
    if args.manifest.read_bytes()!=manifest_bytes:
        raise ValueError('District manifest changed while reading candidates; retry against a stable release')
    manifest=json.loads(manifest_bytes); candidates=json.loads(candidate_bytes)
    aoi=shape(manifest['aoi'])
    aoi_key=hashlib.sha256(json.dumps(manifest['aoi'],sort_keys=True).encode()).hexdigest()[:16]
    args.cache=args.cache/aoi_key; args.cache.mkdir(parents=True,exist_ok=True)
    years=range(2019,2026)
    with ThreadPoolExecutor(max_workers=4) as pool:
        entries=[item for batch in pool.map(lambda year:query(year,aoi.bounds),years) for item in batch]
    entries=list({item['id']:item for item in entries}.values())
    tokens=token_cache(entries)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results=list(pool.map(lambda item:read_item(item,tokens,aoi,args.cache),entries))
    products=[result[0] for result in results]
    cells=[cell for _,result in results for cell in result]
    # A cell/date may be repeated in neighboring monthly products. Geometry/date deduplication preserves provenance IDs.
    unique={}
    for cell in cells:
        key=(json.dumps(cell['geometry'],sort_keys=True),cell['properties']['date'])
        unique.setdefault(key,cell)
    cells=list(unique.values()); overlaps=overlap_candidates(candidates,cells)
    expected={f'{y}-{m:02}' for y in years for m in range(1,13)}
    catalog_months={p['month'] for p in products}
    read_months={p['month'] for p in products if p['state']=='read'}
    result={'schemaVersion':1,'createdAt':datetime.now(timezone.utc).isoformat(),
        'source':'NASA MCD64A1.061 monthly burned area, nominal 500 m','sourceUrl':SOURCE,'qualityGuide':GUIDE,
        'districtGeneration':manifest.get('generated_at'),
        'candidateSha256':hashlib.sha256(candidate_bytes).hexdigest(),'manifestSha256':hashlib.sha256(manifest_bytes).hexdigest(),
        'requestedYears':list(years),'catalogAbsentMonths':sorted(expected-catalog_months),'readMonths':sorted(read_months),
        'failedProducts':[p['id'] for p in products if p['state']=='failed'], 'products':products,
        'acceptedDistrictCellDates':len(cells),'counts':dict(Counter(v['state'] for v in overlaps.values())),
        'candidates':overlaps, 'burnCellsUrl':'burn-cells.geojson',
        'limitations':['Overlap is contextual evidence, not event attribution or proof of cause.',
            'A native MODIS cell is about 463 m on its sinusoidal grid; it cannot resolve a 10 m forest patch.',
            'Only land, sufficient-data, full-period cells with a valid burn day are accepted. Contextual relabeling is retained and exposed.',
            'Read months do not imply every district pixel was observed. Coverage counts are native pixel centres, not hectares.',
            'Missing months, failed assets, QA filtering and small burns prevent interpreting absence as no fire.',
            'No compatible dNBR has been computed by this retrieval step; all causes remain unknown.']}
    args.output.mkdir(parents=True,exist_ok=True)
    (args.output/'burn-cells.geojson').write_text(json.dumps({'type':'FeatureCollection','features':cells},separators=(',',':'))+'\n')
    (args.output/'summary.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:result[k] for k in ['acceptedDistrictCellDates','counts','catalogAbsentMonths','failedProducts']},indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',type=Path,default=Path('web/data/forest/district/manifest.json'))
    parser.add_argument('--candidates',type=Path,default=Path('web/data/forest/district/loss.geojson'))
    parser.add_argument('--cache',type=Path,default=Path('run/burn-corroboration/cache'))
    parser.add_argument('--output',type=Path,default=Path('run/burn-corroboration/evidence'))
    parser.add_argument('--workers',type=int,default=4)
    run(parser.parse_args())
