"""Publish the exact ESA WorldCover classes used by the Bo‘stonliq site inspector."""

import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image
from rasterio.features import geometry_mask
from rasterio.transform import array_bounds, from_origin
from rasterio.warp import Resampling, calculate_default_transform, reproject, transform_bounds, transform_geom
from shapely.geometry import mapping, shape

from scripts import monitor
from scripts.crop_activity import DATA, PIXEL_M, REFERENCE


def main():
    monitor.RASTER_CACHE = Path('run/crop-activity/cache')
    district = shape(json.loads((DATA / 'forest/bostanliq.geojson').read_text())['geometry'])
    projected = shape(transform_geom('EPSG:4326', monitor.CRS, mapping(district)))
    left, bottom, right, top = projected.bounds
    transform = from_origin(left, top, PIXEL_M, PIXEL_M)
    width = int(np.ceil((right - left) / PIXEL_M))
    height = int(np.ceil((top - bottom) / PIXEL_M))
    inside = geometry_mask([mapping(projected)], (height, width), transform, invert=True)
    codes = np.zeros(inside.shape, dtype='uint8')
    west, south, east, north = district.bounds
    sources = []
    for lat in range(3 * int(south // 3), 3 * int(np.ceil(north / 3)), 3):
        for lon in range(3 * int(west // 3), 3 * int(np.ceil(east / 3)), 3):
            url = REFERENCE.format(f'N{lat:02d}E{lon:03d}')
            values = monitor.window({'href': url}, monitor.CRS, transform, height, width, 'scl')
            valid = inside & np.isin(values, [10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 100])
            codes[valid] = values[valid]
            sources.append(url)

    mercator, out_width, out_height = calculate_default_transform(
        monitor.CRS, 'EPSG:3857', width, height, *array_bounds(height, width, transform))
    preview = np.zeros((out_height, out_width), dtype='uint8')
    reproject(codes, preview, src_crs=monitor.CRS, src_transform=transform, dst_crs='EPSG:3857',
              dst_transform=mercator, src_nodata=0, dst_nodata=0, resampling=Resampling.nearest)
    if not np.any(preview):
        raise RuntimeError('No classified WorldCover cells inside Bo‘stonliq')

    output = DATA / 'forest/context'
    fingerprint = hashlib.sha256(preview.tobytes() + repr(mercator).encode()).hexdigest()[:12]
    name = f'land-classes-2021-{fingerprint}.png'
    temporary = output / (name + '.tmp')
    Image.fromarray(preview).save(temporary, format='PNG', optimize=True)
    temporary.replace(output / name)
    manifest = {
        'source': 'ESA WorldCover 2021 v200', 'year': 2021, 'gridMeters': PIXEL_M,
        'sourceUrl': 'https://esa-worldcover.org/en/data-access', 'sourceScenes': sources,
        'raster': f'data/forest/context/{name}',
        'bounds': transform_bounds('EPSG:3857', 'EPSG:4326', *array_bounds(out_height, out_width, mercator)),
    }
    temporary = output / 'land-classes.tmp'
    temporary.write_text(json.dumps(manifest, indent=2) + '\n')
    temporary.replace(output / 'land-classes.json')
    print(name, 'codes:', np.unique(preview).tolist(), flush=True)


if __name__ == '__main__':
    main()
