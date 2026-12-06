"""Cross-check forest-loss candidates against public MCD64A1 burned-area observations."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
import rasterio
from rasterio.warp import transform_bounds
from rasterio.windows import Window, from_bounds
import requests
from shapely.geometry import box, shape
from shapely.strtree import STRtree


STAC = 'https://planetarycomputer.microsoft.com/api/stac/v1'
TOKENS = 'https://planetarycomputer.microsoft.com/api/sas/v1/token'
EXTENT = (69.53,41.19,71.27,42.30)
SOURCE = 'https://doi.org/10.5067/MODIS/MCD64A1.061'


def query(year):
    response = requests.get(STAC+'/search',params={'collections':'modis-64A1-061',
        'bbox':','.join(map(str,EXTENT)),'datetime':f'{year}-04-01T00:00:00Z/{year}-09-30T23:59:59Z','limit':100},timeout=22)
    response.raise_for_status()
    return response.json()['features']


def container(asset):
    url=urlsplit(asset['href'])
    return url.hostname.split('.')[0],url.path.split('/')[1]


def token_cache(items):
    containers={container(item['assets'][key]) for item in items for key in ('Burn_Date','QA')}
    tokens={}
    for account,name in sorted(containers):
        response=requests.get(f'{TOKENS}/{account}/{name}',timeout=16)
        response.raise_for_status()
        tokens[account,name]=response.json()['token']
    return tokens


def read(item, tokens):
    properties=item['properties']
    period=(properties.get('start_datetime') or properties.get('datetime',''))[:10]
    year=int(period[:4])
    assets=item['assets']
    try:
        burn_uri, qa_uri = [assets[key]['href']+'?'+tokens[container(assets[key])] for key in ('Burn_Date','QA')]
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', GDAL_HTTP_TIMEOUT='20',
                          GDAL_HTTP_MAX_RETRY='1', CPL_VSIL_CURL_USE_HEAD='NO'), rasterio.open(burn_uri) as product:
            limits=transform_bounds('EPSG:4326',product.crs,*EXTENT)
            win=from_bounds(*limits,product.transform).round_offsets().round_lengths()
            win=win.intersection(Window(0,0,product.width,product.height))
            burn=product.read(1,window=win,masked=True).filled(0)
            grid=product.window_transform(win)
            crs=product.crs
            if not (burn>0).any():
                return period, []
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', GDAL_HTTP_TIMEOUT='20',
                          GDAL_HTTP_MAX_RETRY='1', CPL_VSIL_CURL_USE_HEAD='NO'), rasterio.open(qa_uri) as quality:
            qa=quality.read(1,window=win,masked=True).filled(0)
        result=[]
        for row,column in zip(*np.nonzero((burn>0)&(burn<=366)&((qa&3)==3))):
            x0,y0 = grid*(column,row)
            x1,y1 = grid*(column+1,row+1)
            bbox = transform_bounds(crs,'EPSG:4326',min(x0,x1),min(y0,y1),max(x0,x1),max(y0,y1))
            observed=date(year,1,1)+timedelta(days=int(burn[row,column])-1)
            result.append((bbox, str(observed), item['id']))
        return period,result
    except (requests.RequestException,rasterio.errors.RasterioError,rasterio.errors.WindowError,KeyError) as error:
        print(f"{item['id']} {type(error).__name__}",flush=True)
        return None,[]


def run():
    with ThreadPoolExecutor(max_workers=6) as pool:
        entries=[item for collection in pool.map(query,range(2019,2026)) for item in collection]
        tokens=token_cache(entries)
        results=list(pool.map(lambda item: read(item,tokens),entries))
    coverage=sorted({period[:7] for period, cells in results if period})
    by_year=defaultdict(list)
    for _, cells in results:
        for cell in cells:
            by_year[int(cell[1][:4])].append(cell)
    root=Path('web/data/forest')
    summary={'source':'NASA MCD64A1.061 · 500 m burned area','sourceUrl':SOURCE,'observedMonths':coverage,
             'sceneCount':len(entries),'burnedCells':sum(map(len,by_year.values())),'scopes':{}}
    indexed={year:(STRtree([box(*cell[0]) for cell in cells]),cells) for year,cells in by_year.items() if cells}
    for name in ('pilot','district'):
        data=json.loads((root/name/'loss.geojson').read_text())
        found={}
        for feature in data['features']:
            p=feature['properties']
            if p.get('dnbr_drop',0)<0.1 or p.get('year') not in indexed:
                continue
            tree,cells=indexed[p['year']]
            indices=tree.query(shape(feature['geometry']),predicate='intersects')
            if len(indices):
                found[p['id']]={'dates':sorted({cells[int(i)][1] for i in indices}),
                                'items':sorted({cells[int(i)][2] for i in indices})}
        summary['scopes'][name]=found
    (root/'burn-evidence.json').write_text(json.dumps(summary,indent=2)+'\n')
    print('Valid source months:',len(coverage),'burned cells:',summary['burnedCells'],
          'candidate overlaps:',{k:len(v) for k,v in summary['scopes'].items()},flush=True)


if __name__=='__main__':
    run()
