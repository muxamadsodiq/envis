"""Try one frozen same-month Landsat-8 alternate for each failed review window."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from copy import deepcopy
import csv
from html import escape
import json
from pathlib import Path
from shutil import copy2, copytree
from urllib.parse import parse_qs, urlsplit, urlunsplit

import numpy as np
import rasterio
from rasterio.warp import transform
from rasterio.windows import Window
import requests
from shapely.geometry import Point, shape

from landsat_review import BANDS, SIDE, digest, now, quality_mask, quality_ready, thumbnail, write_report


def passing(record):
    return (record['status'] == 'available' and record['centralNineClear']
            and record['chipClearPercent'] >= 80)


def frozen_plan(primary, catalogs):
    attempts = []
    for point in primary['points']:
        position = Point(point['longitude'], point['latitude'])
        for record in point['observations']:
            if passing(record):
                continue
            month = f'{record["year"]}-{record["month"]:02d}'
            candidates = sorted((item for item in catalogs[record['year']]['features']
                                 if item['properties'].get('platform') == 'landsat-8'
                                 and item['properties'].get('landsat:collection_category') == 'T1'
                                 and item['properties']['datetime'].startswith(month)
                                 and item['properties']['datetime'][:10] != record['date']
                                 and shape(item['geometry']).covers(position)),
                                key=lambda item: (item['properties'].get('eo:cloud_cover', 100),
                                                  item['properties']['datetime'], item['id']))
            attempts.append(dict(point=point['id'], year=record['year'], month=record['month'],
                                 primarySceneId=record['sceneId'], primaryDate=record['date'],
                                 alternateSceneId=candidates[0]['id'] if candidates else None,
                                 alternateDate=candidates[0]['properties']['datetime'][:10] if candidates else None,
                                 eligibleAlternateScenes=len(candidates)))
    return attempts


def record_chip(item, datasets, point, original, kit):
    ds = datasets['red']
    date = item['properties']['datetime'][:10]
    x, y = transform('EPSG:4326', ds.crs, [point['longitude']], [point['latitude']])
    row, col = ds.index(x[0], y[0])
    window = Window(col - 15, row - 15, SIDE, SIDE)
    if window.col_off < 0 or window.row_off < 0 or window.col_off + SIDE > ds.width or window.row_off + SIDE > ds.height:
        raise ValueError('Alternate chip extends outside its native grid')
    affine = ds.window_transform(window)
    if list(affine)[:6] != original['grid']['transform']:
        raise ValueError('Alternate chip is shifted relative to the primary native grid')
    raw = np.stack([datasets[band].read(1, window=window, masked=False) for band in BANDS])
    scales = [item['assets'][band]['raster:bands'][0] for band in BANDS[:4]]
    reflectance = np.stack([raw[i].astype('float32') * scale['scale'] + scale['offset']
                            for i, scale in enumerate(scales)])
    valid = (quality_mask(*raw[4:]) & np.all(raw[:4] > 0, axis=0)
             & np.all(np.isfinite(reflectance) & (reflectance >= 0) & (reflectance <= 1), axis=0))
    cx, cy = (~affine) * (x[0], y[0])
    center = valid[14:17, 14:17]
    key = f'{point["id"]}-{date}-alternate'
    chip = kit / 'chips' / f'{key}.tif'
    png = kit / 'thumbnails' / f'{key}.png'
    with rasterio.open(chip, 'w', driver='GTiff', width=SIDE, height=SIDE, count=7, dtype='uint16',
                       crs=ds.crs, transform=affine, compress='deflate') as dst:
        dst.write(raw)
        for index, band in enumerate(BANDS, 1):
            dst.set_band_description(index, band)
        dst.update_tags(scene_id=item['id'], observation_date=date, point_id=point['id'],
                        note='Raw reflectance DN and QA bitfields on the native grid')
    thumbnail(reflectance, valid, (cx, cy), png)
    return dict(year=int(date[:4]), month=int(date[5:7]), date=date, sceneId=item['id'], status='available',
                itemUrl=f'https://planetarycomputer.microsoft.com/api/stac/v1/collections/landsat-c2-l2/items/{item["id"]}',
                sceneCloudMetadataPercent=item['properties'].get('eo:cloud_cover'),
                chip=chip.relative_to(kit).as_posix(), chipSha256=digest(chip),
                thumbnail=png.relative_to(kit).as_posix(), thumbnailSha256=digest(png),
                chipClearPercent=round(float(valid.mean() * 100), 4),
                centralNineClearPixels=int(center.sum()), centralNineClear=bool(center.all()),
                pointPixelXY=[cx, cy], grid=original['grid'])


def read_alternates(plan, items, points, originals, kit):
    grouped = defaultdict(list)
    for attempt in plan:
        if attempt['alternateSceneId']:
            grouped[attempt['alternateSceneId']].append(attempt)
    if not grouped:
        return {}

    example = items[next(iter(grouped))]['assets']['red']['href']
    response = requests.get('https://planetarycomputer.microsoft.com/api/sas/v1/sign',
                            params={'href': example}, timeout=30)
    response.raise_for_status()
    signed = urlsplit(response.json()['href'])
    if parse_qs(signed.query).get('sr') != ['c']:
        raise ValueError('Expected the public container scope')

    def job(entry):
        scene_id, queue = entry
        item = items[scene_id]
        records = {}
        try:
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', CPL_VSIL_CURL_ALLOWED_EXTENSIONS='.TIF',
                              GDAL_HTTP_TIMEOUT=20, GDAL_HTTP_MAX_RETRY=1, GDAL_CACHEMAX=32 * 1024 * 1024), ExitStack() as stack:
                datasets = {}
                for band in BANDS:
                    part = urlsplit(item['assets'][band]['href'])
                    if part.netloc != signed.netloc or not part.path.startswith('/landsat-c2/'):
                        raise ValueError('Unexpected storage container')
                    datasets[band] = stack.enter_context(rasterio.open(urlunsplit((part.scheme, part.netloc, part.path, signed.query, ''))))
                ds = datasets['red']
                if ds.crs.to_epsg() != 32642 or tuple(ds.res) != (30, 30):
                    raise ValueError('Unexpected native projection or resolution')
                if any(src.crs != ds.crs or src.transform != ds.transform or src.shape != ds.shape for src in datasets.values()):
                    raise ValueError('Alternate bands are misaligned')
                for attempt in queue:
                    key = attempt['point'], attempt['year'], attempt['month']
                    try:
                        records[key] = record_chip(item, datasets, points[key[0]], originals[key], kit)
                    except (OSError, ValueError, rasterio.errors.RasterioError) as error:
                        records[key] = dict(status='unavailable', reason=type(error).__name__ + ' while reading a bounded alternate')
        except (KeyError, OSError, ValueError, rasterio.errors.RasterioError) as error:
            records.update({(a['point'], a['year'], a['month']): dict(status='unavailable',
                            reason=type(error).__name__ + ' opening the alternate scene') for a in queue})
        print(f'Checked {len(queue)} bounded alternates for {scene_id}', flush=True)
        return records

    results = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        for batch in pool.map(job, grouped.items()):
            results.update(batch)
    return results


def write_alternate_log(kit, summary):
    def evidence(record):
        if record['status'] != 'available':
            return escape(record['reason'])
        return (f'<a href="{escape(record["thumbnail"])}">{record["date"]}</a> · '
                f'{record["chipClearPercent"]:.1f}% valid · {record["centralNineClearPixels"]}/9 center')

    rows = []
    for attempt in summary['attempts']:
        link = f'index.html#{escape(attempt["point"])}'
        outcome = 'Alternate passed' if attempt['selected'] else 'Quality failure retained'
        rows.append(f'<tr><td><a href="{link}">{escape(attempt["point"])}</a></td>'
                    f'<td>{attempt["year"]}-{attempt["month"]:02d}</td><td>{evidence(attempt["original"])}</td>'
                    f'<td>{evidence(attempt["alternate"])}</td><td>{outcome}</td></tr>')
    header = ('<!doctype html><html lang="en"><meta charset="utf-8">'
              '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Alternate scene quality</title>'
              '<style>body{font:16px/1.5 system-ui;max-width:1050px;margin:24px auto;padding:0 16px}'
              'table{border-collapse:collapse;width:100%}td,th{border:1px solid #adbbb8;padding:8px;text-align:left}</style>'
              '<p><a href="index.html">Back to blinded review</a> · <a href="manifest.json">Native chip links and provenance</a></p>'
              '<h1>Alternate scene quality</h1><p>The original screen requires valid data on at least 80% of '
              'the chip and in all nine central pixels. Every entry below starts with a failed primary image.</p>'
              '<table><thead><tr><th>Point</th><th>Month</th><th>Primary quality</th><th>Alternate quality</th>'
              '<th>Result</th></tr></thead><tbody>')
    (kit / 'alternate-quality.html').write_text(header + ''.join(rows) + '</tbody></table></html>')
    for path in [kit / 'index.html', *sorted(kit.glob('batch-*.html'))]:
        text = path.read_text()
        heading = '<h1>Blinded Landsat reference review kit</h1>'
        supplemental = ('<h1>Blinded Landsat supplemental quality review</h1>'
                        '<p>Passing primary images are retained. One ranked alternate date from the same month '
                        'was checked for each eligible primary quality failure. '
                        '<a href="alternate-quality.html">Review alternate scene quality</a>.</p>')
        path.write_text(text.replace(heading, supplemental, 1))


def build(primary_dir, output):
    if output.exists() or output.resolve().is_relative_to(primary_dir.resolve()):
        raise ValueError('Use a new archive path outside the immutable primary archive')
    primary_kit = primary_dir / 'kit'
    primary_path = primary_kit / 'manifest.json'
    primary = json.loads(primary_path.read_text())
    check = json.loads((primary_dir / 'verification.json').read_text())
    if digest(primary_path) != check['kitManifestSha256'] or primary['accuracyPercent'] is not None:
        raise ValueError('Primary manifest no longer matches the verified blinded archive')
    catalogs = {year: json.loads((primary_dir / f'catalog-{year}.json').read_text()) for year in (2018, 2025)}
    if any(digest(primary_dir / f'catalog-{year}.json') != primary['catalogSha256'][str(year)] for year in catalogs):
        raise ValueError('Frozen primary catalog bytes changed')
    if digest(primary_kit / 'blinded-points.csv') != primary['pointSampleSha256']:
        raise ValueError('Blinded point bytes changed')
    if any(point['referenceLabel'] is not None for point in primary['points']):
        raise ValueError('Primary observations must remain blinded')
    attempts = frozen_plan(primary, catalogs)
    output.mkdir(parents=True, exist_ok=False)
    plan_path = output / 'alternate-selection.json'
    plan_path.write_text(json.dumps(dict(primaryManifestSha256=digest(primary_path), districtGeneration=primary['districtGeneration'],
                                        pointSampleSha256=primary['pointSampleSha256'], attempts=attempts), indent=2) + '\n')
    print(f'Frozen {len(attempts)} failed windows and {sum(bool(a["alternateSceneId"]) for a in attempts)} alternates', flush=True)

    kit = output / 'kit'
    for source, target in ((primary_kit / 'chips', kit / 'chips'), (primary_kit / 'thumbnails', kit / 'thumbnails')):
        copytree(source, target)
    copy2(primary_kit / 'blinded-points.csv', kit / 'blinded-points.csv')
    points = {point['id']: point for point in primary['points']}
    originals = {(point['id'], record['year'], record['month']): record
                 for point in primary['points'] for record in point['observations']}
    items = {item['id']: item for catalog in catalogs.values() for item in catalog['features']}
    alternates = read_alternates(attempts, items, points, originals, kit)

    result = deepcopy(primary)
    attempt_records = []
    for attempt in attempts:
        key = attempt['point'], attempt['year'], attempt['month']
        alternate = alternates.get(key, dict(status='unavailable', reason='No different-date covering Tier 1 scene within the required month'))
        use = passing(alternate)
        attempt_records.append(dict(**attempt, original=originals[key], alternate=alternate, selected=use))
    chosen = {(attempt['point'], attempt['year'], attempt['month']): attempt['alternate']
              for attempt in attempt_records if attempt['selected']}
    for point in result['points']:
        point['observations'] = [chosen.get((point['id'], record['year'], record['month']), record)
                                 for record in point['observations']]
        point['qualityReady'] = quality_ready(point['observations'])

    result['checkedAt'] = now()
    result['counts']['qualityReady'] = sum(point['qualityReady'] for point in result['points'])
    result['supplementalQa'] = dict(primaryManifestSha256=digest(primary_path), alternateSelectionSha256=digest(plan_path),
                                   primaryQualityReady=primary['counts']['qualityReady'], eligibleFailedWindows=len(attempts),
                                   attemptedAlternates=len(alternates), selectedAlternates=len(chosen), attempts=attempt_records,
                                   rule='Select the earliest-ranked covering different-date Landsat-8 Tier 1 item in the same month by scene cloud percentage, date and ID. Only primary failures are eligible. Keep the alternate only if the original quality screen passes.')
    used_ids = sorted({a['alternateSceneId'] for a in attempts if a['alternateSceneId']})
    primary_ids = {scene['id'] for scene in primary['scenes']}
    result['scenes'].extend(dict(id=i, datetime=items[i]['properties']['datetime'], platform='landsat-8',
                                 collection='landsat-c2-l2', category='T1',
                                 assets={b: dict(href=items[i]['assets'][b]['href'], rasterBands=items[i]['assets'][b].get('raster:bands'))
                                         for b in BANDS}) for i in used_ids if i not in primary_ids)
    result['limitations'] = [text for text in result['limitations'] if not text.startswith('Only one preselected acquisition')]
    result['limitations'].append('The supplemental selection may fill some quality failures. It changes the image availability cohort and does not supply reference labels.')
    (kit / 'manifest.json').write_text(json.dumps(result, indent=2) + '\n')
    with (kit / 'review-labels.csv').open('w', newline='') as file:
        writer = csv.writer(file)
        writer.writerow(['id', 'longitude', 'latitude', 'baseline_2018_tree', 'endpoint_2025_tree', 'reference_loss',
                         'confidence', 'image_dates', 'image_source', 'reviewer', 'notes'])
        for point in result['points']:
            dates = ';'.join(record['date'] for record in point['observations'] if record['status'] == 'available')
            writer.writerow([point['id'], point['longitude'], point['latitude'], '', '', '', '', dates, 'Landsat-8 C2 L2', '', ''])
    write_report(kit, result)
    write_alternate_log(kit, result['supplementalQa'])
    print(json.dumps({key: value for key, value in result['supplementalQa'].items() if key != 'attempts'}), flush=True)
    print('Final quality-ready:', result['counts']['qualityReady'], 'of', result['counts']['points'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--primary', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    build(args.primary, args.output)
