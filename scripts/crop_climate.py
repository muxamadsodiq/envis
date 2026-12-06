"""Build Uzbekistan's historical warm-season climatic water deficit layer."""

import argparse
import json
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from netCDF4 import Dataset, num2date
import numpy as np
from PIL import Image
import rasterio
from rasterio.features import geometry_mask
from rasterio.transform import array_bounds, from_bounds
from rasterio.warp import Resampling, calculate_default_transform, reproject, transform_bounds, transform_geom


YEAR_RANGE = range(2018, 2026)
MONTHS = tuple(range(4, 10))
NODATA = -9999.0
HOSTS = ('https://www.reacchpna.org', 'https://tds-proxy.nkn.uidaho.edu')
SERVICE = '/thredds/ncss/grid/TERRACLIMATE_ALL/data'
WEB_PATH = 'data/crop-climate'
COLORS = ('#4e8fc8', '#e4af50', '#ba5549')


def read_season(year, cache):
    query = urlencode({
        'var': 'def', 'north': 46, 'south': 36.9, 'west': 55.8, 'east': 73.3,
        'time_start': f'{year}-04-01T00:00:00Z',
        'time_end': f'{year}-09-30T23:59:59Z', 'accept': 'netcdf',
    })
    endpoint = f'{SERVICE}/TerraClimate_def_{year}.nc?{query}'
    url = HOSTS[0] + endpoint
    file = cache / f'{year}.nc'
    if not file.exists():
        for host in HOSTS:
            try:
                with urlopen(host + endpoint, timeout=24) as response:
                    payload = response.read()
                if not payload.startswith(b'CDF'):
                    raise ValueError(f'Invalid NetCDF response for {year}')
                file.write_bytes(payload)
                break
            except (URLError, TimeoutError) as error:
                if host == HOSTS[-1]:
                    raise RuntimeError(f'TerraClimate download failed for {year}') from error

    with Dataset(file) as dataset:
        if dataset.version != 'v1.1':
            raise ValueError(f'Unexpected TerraClimate version in {file}')
        time = dataset['time']
        dates = num2date(time[:], time.units, getattr(time, 'calendar', 'standard'))
        if [(date.year, date.month) for date in dates] != [(year, month) for month in MONTHS]:
            raise ValueError(f'Incomplete or unexpected months in {file}')
        deficit = dataset['def']
        if deficit.dimensions != ('time', 'lat', 'lon') or deficit.units != 'mm':
            raise ValueError(f'Unexpected TerraClimate variable metadata in {file}')
        lat = np.asarray(dataset['lat'][:])
        lon = np.asarray(dataset['lon'][:])
        values = deficit[:].astype('float64').filled(np.nan)
        if lat[0] < lat[-1]:
            lat = lat[::-1]
            values = values[:, ::-1, :]
        if lon[0] > lon[-1]:
            lon = lon[::-1]
            values = values[:, :, ::-1]
        values[values < 0] = np.nan
        return lat, lon, values.sum(axis=0), url


def native_grid(cache, country):
    records = [read_season(year, cache) for year in YEAR_RANGE]
    lat, lon = records[0][:2]
    for year, (other_lat, other_lon, _, _) in zip(YEAR_RANGE, records):
        if not (np.array_equal(lat, other_lat) and np.array_equal(lon, other_lon)):
            raise ValueError(f'TerraClimate grid changed in {year}')
    x_size = float(np.median(np.diff(lon)))
    y_size = float(np.median(-np.diff(lat)))
    if not (np.allclose(np.diff(lon), x_size) and np.allclose(-np.diff(lat), y_size)):
        raise ValueError('TerraClimate grid has uneven cell spacing')
    bounds = [lon[0] - x_size / 2, lat[-1] - y_size / 2, lon[-1] + x_size / 2, lat[0] + y_size / 2]
    grid = from_bounds(*bounds, len(lon), len(lat))
    values = np.mean([record[2] for record in records], axis=0)
    inside = geometry_mask(country, out_shape=values.shape, transform=grid, invert=True)
    valid = inside & np.isfinite(values)
    if not valid.any():
        raise ValueError('No complete seasonal water deficit cells intersect Uzbekistan')
    return np.where(valid, values, np.nan), grid, lat, [record[3] for record in records]


def write_overlay(output, values, grid, thresholds, country):
    height, width = values.shape
    bounds = array_bounds(height, width, grid)
    dst_grid, dst_width, dst_height = calculate_default_transform(
        'EPSG:4326', 'EPSG:3857', width, height, *bounds,
        dst_width=1200, dst_height=850,
    )
    projected = np.full((dst_height, dst_width), NODATA, dtype='float32')
    reproject(
        np.where(np.isfinite(values), values, NODATA).astype('float32'), projected,
        src_transform=grid, src_crs='EPSG:4326', src_nodata=NODATA,
        dst_transform=dst_grid, dst_crs='EPSG:3857', dst_nodata=NODATA,
        resampling=Resampling.nearest,
    )
    rgba = np.zeros((*projected.shape, 4), dtype='uint8')
    outline = [transform_geom('EPSG:4326', 'EPSG:3857', item) for item in country]
    inside = geometry_mask(outline, out_shape=projected.shape, transform=dst_grid, invert=True)
    valid = (projected != NODATA) & inside
    classes = np.digitize(projected, np.asarray(thresholds, dtype='float32'))
    for band, color in enumerate(COLORS):
        rgb = tuple(bytes.fromhex(color[1:]))
        rgba[valid & (classes == band)] = (*rgb, 210)
    Image.fromarray(rgba).save(output / 'water-deficit.webp', lossless=True)
    return list(transform_bounds('EPSG:3857', 'EPSG:4326', *array_bounds(dst_height, dst_width, dst_grid)))


def run(country, divisions, cache, output):
    cache.mkdir(parents=True, exist_ok=True)
    country_geometry = [feature['geometry'] for feature in json.loads(country.read_text())['features']]
    values, grid, lat, source_urls = native_grid(cache, country_geometry)
    height, width = values.shape
    valid = np.isfinite(values)
    national_cells = values[valid]
    thresholds = np.quantile(national_cells, [1 / 3, 2 / 3]).round(1).tolist()
    low, high = thresholds
    output.mkdir(parents=True, exist_ok=True)
    projected_bounds = write_overlay(output, values, grid, thresholds, country_geometry)
    with rasterio.open(
        output / 'water-deficit.tif', 'w', driver='GTiff', width=width, height=height,
        count=1, dtype='float32', crs='EPSG:4326', transform=grid, nodata=NODATA,
        compress='deflate', predictor=3,
    ) as raster:
        raster.write(np.where(valid, values, NODATA).astype('float32'), 1)
        raster.set_band_description(1, 'Mean April–September climatic water deficit, 2018–2025')
        raster.set_band_unit(1, 'mm')

    weights = np.broadcast_to(np.cos(np.radians(lat))[:, None], values.shape)
    regions = {}
    for feature in json.loads(divisions.read_text())['features']:
        inside = geometry_mask([feature['geometry']], out_shape=values.shape, transform=grid, invert=True)
        selection = valid & inside
        regions[feature['properties']['code']] = {
            'meanMm': round(float(np.average(values[selection], weights=weights[selection])), 1) if selection.any() else None,
            'validCells': int(selection.sum()),
        }

    with (output / 'values.json').open('w') as file:
        json.dump([round(float(cell), 4) if np.isfinite(cell) else None for cell in values.ravel()], file, separators=(',', ':'))
        file.write('\n')

    metadata = {
        'schemaVersion': 1,
        'source': 'TerraClimate v1.1 · Climatology Lab',
        'sourceUrl': 'https://www.climatologylab.org/terraclimate.html',
        'sourceAttribution': 'John T. Abatzoglou, Katherine C. Hegewisch, Chao Yin and Dmitri A. Kalashnikov · TerraClimate v1.1',
        'sourceLicense': 'CC BY 4.0',
        'sourceLicenseUrl': 'https://creativecommons.org/licenses/by/4.0/',
        'method': 'Mean of eight April–September totals of native TerraClimate def. Climatic water deficit is reference evapotranspiration minus modeled actual evapotranspiration. Map colors mark national grid-cell thirds and describe relative climatic water deficit. Crop irrigation requirements, allocated supply, and parcel suitability require separate evidence.',
        'methodUz': 'TerraClimate def ko‘rsatkichining 2018–2025-yillardagi sakkizta aprel–sentabr yig‘indisi o‘rtachasi. Iqlimiy suv tanqisligi — etalon evapotranspiratsiya va modellashtirilgan haqiqiy evapotranspiratsiya farqi. Ranglar mamlakat kataklarining uchta nisbiy guruhini ko‘rsatadi. Ekinning sug‘orish ehtiyoji, suv ajratmasi va uchastkaning mosligi alohida baholanadi.',
        'yearStart': YEAR_RANGE.start,
        'yearEnd': YEAR_RANGE.stop - 1,
        'months': list(MONTHS),
        'sourceRequests': source_urls,
        'validCells': int(valid.sum()),
        'nationalRangeMm': [round(float(national_cells.min()), 1), round(float(national_cells.max()), 1)],
        'regions': regions,
        'layer': {
            'label': 'Seasonal climatic water deficit',
            'labelUz': 'Mavsumiy iqlimiy suv tanqisligi',
            'bounds': projected_bounds,
            'overlay': f'{WEB_PATH}/water-deficit.webp',
            'overlayCrs': 'EPSG:3857',
            'classes': [
                {'label': f'Lower · < {low:g} mm', 'labelUz': f'Nisbatan past · < {low:g} mm', 'color': COLORS[0], 'maximumExclusiveMm': low},
                {'label': f'Middle · {low:g} to < {high:g} mm', 'labelUz': f'O‘rtacha · {low:g} dan < {high:g} mm', 'color': COLORS[1], 'minimumInclusiveMm': low, 'maximumExclusiveMm': high},
                {'label': f'Higher · ≥ {high:g} mm', 'labelUz': f'Nisbatan yuqori · ≥ {high:g} mm', 'color': COLORS[2], 'minimumInclusiveMm': high},
            ],
            'units': 'mm',
            'grid': {
                'bounds': array_bounds(height, width, grid), 'width': width, 'height': height,
                'values': f'{WEB_PATH}/values.json',
            },
            'raster': f'{WEB_PATH}/water-deficit.tif',
        },
    }
    (output / 'manifest.json').write_text(json.dumps(metadata, indent=2, ensure_ascii=False) + '\n')
    print(f'TerraClimate Apr–Sep 2018–2025, {valid.sum():,} complete cells, {national_cells.min():.1f}–{national_cells.max():.1f} mm')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--country', type=Path, default=Path('web/data/country.geojson'))
    parser.add_argument('--divisions', type=Path, default=Path('web/data/boundaries.json'))
    parser.add_argument('--cache-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=Path('web/data/crop-climate'))
    args = parser.parse_args()
    run(args.country, args.divisions, args.cache_dir, args.output)
