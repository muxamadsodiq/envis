"""Matched-track Sentinel-1 RTC VV observations over the forest pilot."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import warnings

import numpy as np
from PIL import Image
import rasterio
from rasterio.transform import from_bounds
from rasterio.vrt import WarpedVRT
from rasterio.warp import Resampling, transform_bounds
import requests

BASE = 'https://planetarycomputer.microsoft.com/api'
STUDY = (69.94, 41.5, 70.06, 41.550705)
TRACK = 78
SIZE = (500, 320)


def scenes(year):
    response = requests.get(f'{BASE}/stac/v1/search', params={
        'collections': 'sentinel-1-rtc', 'bbox': ','.join(map(str, STUDY)),
        'datetime': f'{year}-07-01T00:00:00Z/{year}-08-31T23:59:59Z', 'limit': 100}, timeout=25)
    response.raise_for_status()
    selected = [item for item in response.json()['features']
                if item['id'].startswith('S1A_') and item['properties'].get('sat:relative_orbit') == TRACK
                and item['properties'].get('sat:orbit_state') == 'descending']
    return sorted(selected, key=lambda item: abs(int(item['properties']['datetime'][5:7]) * 31
                                                  + int(item['properties']['datetime'][8:10]) - 248))[:4]


def read_vv(item, token):
    href = item['assets']['vv']['href'] + '?' + token
    width, height = SIZE
    transform = from_bounds(*transform_bounds('EPSG:4326', 'EPSG:3857', *STUDY), width, height)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', GDAL_HTTP_TIMEOUT='25',
                      GDAL_HTTP_MAX_RETRY='1', CPL_VSIL_CURL_USE_HEAD='NO'), rasterio.open(href) as raster:
        with WarpedVRT(raster, crs='EPSG:3857', transform=transform, width=width, height=height,
                       dtype='float32', nodata=np.nan, resampling=Resampling.bilinear) as window:
            power = window.read(1, masked=True).filled(np.nan)
    power[power <= 0] = np.nan
    return power


def composite(year, out, token):
    valid, source = [], []
    for scene in scenes(year):
        try:
            power = read_vv(scene, token)
        except (requests.RequestException, rasterio.errors.RasterioError) as error:
            print(f'{year} · {scene["id"]} · {type(error).__name__}', flush=True)
            continue
        if not np.isfinite(power).any():
            continue
        valid.append(power)
        source.append({'id': scene['id'], 'date': scene['properties']['datetime'][:10]})
    if len(valid) < 2:
        print(f'{year} · insufficient matched acquisitions', flush=True)
        return None, None
    stack = np.asarray(valid)
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', message='All-NaN slice encountered')
        power = np.nanmedian(stack, axis=0)
    has_data = np.count_nonzero(np.isfinite(stack), axis=0) >= 2
    db = 10 * np.log10(power)
    db[~has_data] = np.nan
    png = f'{year}.webp'
    shade = np.nan_to_num(np.clip((db + 26) / 29, 0, 1) * 255).astype('uint8')
    Image.fromarray(np.dstack([shade, shade, shade, has_data.astype('uint8') * 255])).save(out / png, lossless=True)
    record = {'year': year, 'image': f'data/radar/{png}', 'observations': source,
              'coverage': float(has_data.mean()), 'medianDb': float(np.nanmedian(db)) if has_data.any() else None}
    print(year, len(source), round(record['coverage'] * 100, 2), flush=True)
    return record, db


def run(years, out):
    out.mkdir(parents=True, exist_ok=True)
    response = requests.get(f'{BASE}/sas/v1/token/sentinel-1-rtc', timeout=25)
    response.raise_for_status()
    token = response.json()['token']
    with ThreadPoolExecutor(max_workers=3) as executor:
        pairs = list(executor.map(lambda year: composite(year, out, token), years))
    frames = [frame for frame, _ in pairs if frame]
    if len(frames) < 2:
        raise SystemExit('At least two summers require two valid matched observations each')
    west, south, east, north = STUDY
    manifest = {'source': 'Sentinel-1A RTC VV · Microsoft Planetary Computer',
                'url': 'https://planetarycomputer.microsoft.com/dataset/sentinel-1-rtc',
                'track': TRACK, 'orbit': 'descending', 'season': 'July–August',
                'displayGrid': '500 × 320 resampled pixels over the study extent',
                'corners': [[west, north], [east, north], [east, south], [west, south]],
                'bounds': [[west, south], [east, north]], 'frames': frames, 'change': []}
    series = {frame['year']: db for frame, db in pairs if frame}
    for early in sorted(series):
        for late in sorted(series):
            if late <= early:
                continue
            delta = series[late] - series[early]
            mask = np.isfinite(delta)
            negative = np.clip(-np.nan_to_num(delta) / 6, 0, 1)
            positive = np.clip(np.nan_to_num(delta) / 6, 0, 1)
            neutral = 1 - np.maximum(negative, positive)
            rgb = np.stack([239 * neutral + 186 * negative + 34 * positive,
                            233 * neutral + 74 * negative + 120 * positive,
                            222 * neutral + 72 * negative + 160 * positive], axis=-1)
            png = f'delta-{early}-{late}.webp'
            Image.fromarray(np.dstack([rgb.astype('uint8'), mask.astype('uint8') * 255])).save(out / png, lossless=True)
            manifest['change'].append({'earlier': early, 'later': late, 'image': f'data/radar/{png}',
                                       'coverage': float(mask.mean()),
                                       'medianDb': float(np.median(delta[mask])) if mask.any() else None})
    temp = out.parent / 'radar.tmp.json'
    temp.write_text(json.dumps(manifest, indent=2) + '\n')
    temp.replace(out.parent / 'radar.json')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--years', type=int, nargs='+', default=[2018, 2022, 2025])
    parser.add_argument('--output', type=Path, default=Path('web/data/radar'))
    args = parser.parse_args()
    run(sorted(set(args.years)), args.output)
