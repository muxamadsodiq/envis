"""Build transparent elevation bands for Uzbekistan from public Copernicus DEM COGs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from math import floor, ceil
import json
from pathlib import Path

import numpy as np
from PIL import Image
import rasterio
from rasterio.features import geometry_mask
from rasterio.transform import array_bounds, from_bounds
from rasterio.warp import reproject, transform_bounds, Resampling
from shapely.geometry import box, shape
from shapely.ops import unary_union


COLORS = [(205,178,125), (152,175,104), (88,112,119)]
BASE = 'https://copernicus-dem-90m.s3.eu-central-1.amazonaws.com'


def source_tile(latitude, longitude):
    name = f'Copernicus_DSM_COG_30_N{latitude:02}_00_E{longitude:03}_00_DEM'
    return f'{BASE}/{name}/{name}.tif'


def overview(tile):
    lat, lon = tile
    try:
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', GDAL_HTTP_TIMEOUT='22',
                          GDAL_HTTP_MAX_RETRY='1', CPL_VSIL_CURL_USE_HEAD='NO'), rasterio.open(source_tile(lat,lon)) as dataset:
            n = 140
            value = dataset.read(1, out_shape=(n,n), resampling=Resampling.average, masked=True)
            return tile, value.astype('float32').filled(-9999), from_bounds(*dataset.bounds,n,n), dataset.crs
    except rasterio.errors.RasterioError:
        print(f'Unreturned DEM tile {lat},{lon}', flush=True)
        return tile, None, None, None


def run(boundary, output):
    features = json.loads(boundary.read_text())['features']
    country = unary_union([shape(feature['geometry']) for feature in features])
    left,south,right,north = country.bounds
    tiles = [(lat,lon) for lat in range(floor(south),ceil(north)) for lon in range(floor(left),ceil(right))
             if country.intersects(box(lon,lat,lon+1,lat+1))]
    mercator = transform_bounds('EPSG:4326','EPSG:3857',left,south,right,north)
    width, height = 1600, 1120
    grid = from_bounds(*mercator,width,height)
    height_m = np.full((height,width), -9999, dtype='float32')
    found = 0
    with ThreadPoolExecutor(max_workers=10) as executor:
        for _, values, transform, crs in executor.map(overview,tiles):
            if values is None:
                continue
            reproject(values,height_m,src_transform=transform,src_crs=crs,src_nodata=-9999,
                      dst_transform=grid,dst_crs='EPSG:3857',dst_nodata=-9999,
                      init_dest_nodata=False,resampling=Resampling.bilinear,num_threads=1)
            found += 1
    from rasterio.warp import transform_geom
    inside = geometry_mask([transform_geom('EPSG:4326','EPSG:3857',country.__geo_interface__)],
                           out_shape=height_m.shape,transform=grid,invert=True)
    valid = (height_m > -9990) & inside
    if not valid.any():
        raise SystemExit('No elevation data available')
    codes = np.digitize(height_m,[500,1500])
    rgba = np.zeros((height,width,4),dtype='uint8')
    for band,color in enumerate(COLORS):
        rgba[valid & (codes == band)] = [*color,220]
    output.mkdir(parents=True,exist_ok=True)
    Image.fromarray(rgba).save(output/'terrain.webp',lossless=True,method=6)
    height_m[~valid] = -9999
    with rasterio.open(output/'elevation.tif','w',driver='GTiff',width=width,height=height,count=1,dtype='float32',
                       crs='EPSG:3857',transform=grid,nodata=-9999,compress='deflate') as dst:
        dst.write(height_m,1)
    bounds = transform_bounds('EPSG:3857','EPSG:4326',*array_bounds(height,width,grid))
    metadata = {'bounds':bounds,'overlay':'data/terrain/terrain.webp','raster':'data/terrain/elevation.tif',
                'tilesRead':found,'tilesRequired':len(tiles),'coverage':float(valid.sum()/inside.sum()),
                'classes':[{'name':label,'color':'#'+''.join(f'{value:02x}'for value in color)} for label,color in zip(
                    ['Low elevations · below 500 m','Mid elevations · 500–1,500 m','High elevations · above 1,500 m'],COLORS)],
                'source':'Copernicus DEM GLO-90 Public','sourceUrl':'https://registry.opendata.aws/copernicus-dem/',
                'attribution':'© DLR 2010–2014 and © Airbus Defence and Space 2014–2018, provided by the European Union and ESA.'}
    (output.parent/'terrain.json').write_text(json.dumps(metadata,indent=2)+'\n')
    print(f"{found}/{len(tiles)} tiles, {metadata['coverage']:.1%} map coverage",flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--boundary',type=Path,default=Path('web/data/country.geojson'))
    parser.add_argument('--output',type=Path,default=Path('web/data/terrain'))
    args=parser.parse_args()
    run(args.boundary,args.output)
