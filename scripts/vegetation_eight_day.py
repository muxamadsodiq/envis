"""Build selected 8-day Terra MODIS NDVI from red and NIR surface reflectance."""
import argparse
from calendar import monthrange
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
from pathlib import Path
from urllib.parse import urlencode

import numpy as np
import rasterio
from rasterio.io import MemoryFile

from vegetation_timeline import Grid, NODATA, STAC, TOKEN, fetch, read_window, write_json


COLLECTION = 'modis-09A1-061'
BANDS = ('sur_refl_b01','sur_refl_b02','sur_refl_qc_500m','sur_refl_state_500m')
YEARS = [2018,2022,2025,2019,2020,2021,2023,2024]


def inventory(year, month, grid):
    last_day = monthrange(year, month)[1]
    args = urlencode({'collections':COLLECTION,'bbox':','.join(map(str,grid.bbox)),
                      'datetime':f'{year}-{month:02}-01T00:00:00Z/{year}-{month:02}-{last_day:02}T23:59:59Z','limit':100})
    groups=defaultdict(dict)
    for row in json.loads(fetch(f'{STAC}/search?{args}'))['features']:
        if not row['id'].startswith('MOD09A1.'):
            continue
        p=row['properties']
        start,end=(date.fromisoformat(p[key][:10]) for key in ('start_datetime','end_datetime'))
        if start.month!=month:
            continue
        tile=(p['modis:horizontal-tile'],p['modis:vertical-tile'])
        if tile in grid.tile_ids:
            existing = groups[start,end].get(tile)
            if existing is None or existing['id'] < row['id']:
                groups[start,end][tile]=row
    return [(key,tiles) for key,tiles in sorted(groups.items()) if set(tiles)==grid.tile_ids]


def read(grid,row,token):
    window,target=grid.window(row)
    bands=[]
    try:
        for key in BANDS:
            url=row['assets'][key]['href']+'?'+token
            try:
                with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR',GDAL_HTTP_TIMEOUT='24',
                                  GDAL_HTTP_MAX_RETRY='1',CPL_VSIL_CURL_USE_HEAD='NO'), rasterio.open(url) as source:
                    tile=read_window(source,row,window)
            except rasterio.errors.RasterioIOError:
                with MemoryFile(fetch(url)) as memory, memory.open() as source:
                    tile=read_window(source,row,window)
            bands.append(tile)
    except (rasterio.errors.RasterioError,KeyError,ValueError,RuntimeError) as error:
        print(row['id'],type(error).__name__,flush=True)
        return target,None
    red,nir,quality,state=bands
    clear=(state & ((1<<15)|(1<<13)|(1<<12)|(1<<10)|(3<<8)|(1<<2)|3))==0
    radiometric=(quality & 1023)==0
    denominator=red.astype('float32')+nir
    valid=clear & radiometric & (red>=0) & (nir>=0) & (denominator>100)
    ndvi=np.full(red.shape,NODATA,dtype='int16')
    ndvi[valid]=np.rint(10000*(nir[valid].astype('float32')-red[valid])/denominator[valid]).astype('int16')
    return target,ndvi


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--years', type=int, nargs='+', default=YEARS)
    parser.add_argument('--months', type=int, nargs='+', choices=range(1, 13), default=[6])
    parser.add_argument('--output', type=Path, default=Path('web/data'))
    args = parser.parse_args()
    output=args.output
    directory=output/'eight-day'
    directory.mkdir(parents=True,exist_ok=True)
    grid=Grid(output)
    token=json.loads(fetch(TOKEN))['token']
    manifest=output/'vegetation-eight.json'
    rows=json.loads(manifest.read_text())['periods'] if manifest.exists() else []
    previous={row['id']:row for row in rows}
    source={'name':'NASA Terra MOD09A1.061 surface reflectance','catalog':'https://developers.google.com/earth-engine/datasets/catalog/MODIS_061_MOD09A1',
            'method':'NDVI from 8-day Terra red and near-infrared surface reflectance on the native MODIS grid, screened for MODLAND quality, cloud, shadow, cirrus and snow.'}
    with ThreadPoolExecutor(max_workers=12) as pool:
        periods = ((year, month) for year in args.years for month in args.months)
        for year, month in periods:
            for (start,end),tiles in inventory(year,month,grid):
                if end > date.today():
                    continue
                output_image=directory/f'{start}.webp'
                cached=previous.get(str(start))
                if cached and output_image.exists() and (cached.get('validTiles')==len(grid.tile_ids) or cached['coverage']>=0.72):
                    continue
                layer=np.full(grid.shape,NODATA,dtype='int16')
                valid_tiles=0
                for window,values in pool.map(lambda item:read(grid,item,token),tiles.values()):
                    if values is not None:
                        layer[window]=values
                        valid_tiles+=1
                layer[~grid.country]=NODATA
                try:
                    stats=grid.analyze(layer)
                except ValueError:
                    continue
                if stats['coverage']<0.1:
                    continue
                if cached and cached['coverage']>=stats['coverage']:
                    continue
                grid.render(output_image,layer)
                previous[str(start)]={'id':str(start),'date':str(start),'endDate':str(end),'overlay':f'data/eight-day/{output_image.name}',
                                      'items':[item['id']for item in tiles.values()],'validTiles':valid_tiles,**stats}
                document={'source':source,'bounds':grid.map_bounds,'periods':sorted(previous.values(),key=lambda value:value['date'])}
                write_json(manifest,document)
                print(start,end,round(stats['coverage']*100,2),flush=True)


if __name__=='__main__':
    main()
