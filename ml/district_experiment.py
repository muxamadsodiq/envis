"""Freeze geography and extract a compact district weak-label experiment."""

import argparse
from collections import defaultdict
from contextlib import ExitStack
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path

import numpy as np
import rasterio
from rasterio.crs import CRS
from rasterio.transform import array_bounds
from rasterio.warp import transform_bounds

from ml.context_features import TEMPORAL_CONTEXT_FEATURES, sampled_context
from ml.data import (
    BANDS, REFERENCE_NAMES, TEMPORAL_FEATURES, References, impact_transition,
    pixel_coordinates, read_composite, spatial_partition, temporal_features,
)


SEED = 'district-weak-label-20261206:'
CRS_NAME = 'EPSG:32642'
TILE_METRES = 7680
GROUP_METRES = 2000
PREVIOUS_DATASETS = (
    'cover', 'loss-impact', 'retrain-cover-development', 'retrain-loss-development',
    'retrain-cover-external', 'retrain-loss-external',
)
PREVIOUS_CACHES = (
    Path('../falakus-forest/cache/district'), Path('../falakus-forest/cache/pilot'),
    Path('ml/cache/retrain-holdout-frozen'),
)
TARGET_YEARS = {'development': (2019, 2020, 2021, 2022, 2023), 'holdout': (2024, 2025)}


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def json_digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n')
    temp.replace(path)


def groups(tile):
    x, y = map(int, tile.split('_'))
    return {(a, b) for a in range(x // GROUP_METRES, (x + TILE_METRES - 1) // GROUP_METRES + 1)
            for b in range(y // GROUP_METRES, (y + TILE_METRES - 1) // GROUP_METRES + 1)}


def geographic_order(tile):
    x, y = map(int, tile.split('_'))
    return y, x


def plan_experiment(boundary):
    from forest.collect import blocks
    from shapely.geometry import shape

    used_groups, previous_hashes = set(), {}
    for name in PREVIOUS_DATASETS:
        path = Path('ml/cache') / f'{name}.npz'
        previous_hashes[name] = digest(path)
        with np.load(path, allow_pickle=False) as previous:
            used_groups.update(map(tuple, previous['group'].tolist()))
    previous_tiles = set()
    for directory in PREVIOUS_CACHES:
        files = list(directory.glob('*.npz'))
        if not files:
            raise ValueError(f'Original imagery cache is missing: {directory}')
        previous_tiles.update(path.stem.rsplit('-', 1)[0] for path in files)
    for tile in previous_tiles:
        used_groups.update(groups(tile))

    boundary_geom = shape(json.loads(boundary.read_text())['geometry'])
    all_tiles = {tile: int(inside.sum()) for tile, _, _, inside in blocks(boundary_geom)}
    new_tiles = {tile: count for tile, count in all_tiles.items() if not groups(tile) & used_groups}
    supported = sorted((tile for tile, pixels in new_tiles.items() if pixels >= 147456), key=geographic_order)
    tile_rank = lambda tile: sha256((SEED + tile).encode()).hexdigest()
    holdout_strata = [sorted(map(str, stratum), key=tile_rank)[:6] for stratum in np.array_split(supported, 3)]
    if any(len(stratum) != 6 for stratum in holdout_strata):
        raise ValueError('The fixed geometry design requires six holdout tiles per stratum')
    holdout = {tile for stratum in holdout_strata for tile in stratum}
    development = set(new_tiles) - holdout
    heldout_groups = set().union(*(groups(tile) for tile in holdout))
    return dict(
        schemaVersion=1, seed=SEED, crs=CRS_NAME, tileMetres=TILE_METRES, groupMetres=GROUP_METRES,
        boundarySha256=digest(boundary), previousDatasetSha256=previous_hashes,
        previousTiles=sorted(previous_tiles, key=geographic_order), previousGroups=sorted(used_groups),
        holdoutStrata=holdout_strata, holdoutGroups=sorted(heldout_groups),
        tiles={'development': sorted(development, key=geographic_order), 'holdout': sorted(holdout, key=geographic_order)},
        targetYears=TARGET_YEARS, districtTiles=len(all_tiles), districtPixels=sum(all_tiles.values()),
        tilePixels=new_tiles,
    )


def selected_files(plan):
    for cohort, tiles in plan['tiles'].items():
        years = plan['targetYears'][cohort]
        for tile in tiles:
            for year in range(min(years) - 1, max(years) + 1):
                yield f'{tile}-{year}.npz'


def pin(plan, source, destination):
    names = list(selected_files(plan))
    missing = [name for name in names if not (source / name).is_file()]
    if missing:
        raise ValueError(f'Missing {len(missing)} selected source files: {missing[:8]}')
    destination.mkdir(parents=True, exist_ok=False)
    pinned = {}
    for name in names:
        target = destination / name
        os.link(source / name, target)
        state = target.stat()
        pinned[name] = dict(bytes=state.st_size, mtimeNs=state.st_mtime_ns)
    write_json(destination / 'snapshot.json', dict(source=str(source), files=pinned))
    print(f'Pinned {len(pinned)} selected composites without copying their pixel data.', flush=True)


def eligible_cells(base, cohort, forbidden):
    x, y = pixel_coordinates(base.valid.shape, base.transform)
    gx = np.floor_divide(x.ravel(), GROUP_METRES).astype('int32')
    gy = np.floor_divide(y.ravel(), GROUP_METRES).astype('int32')
    partitions = spatial_partition(base.valid.shape, base.transform)
    thin = (np.floor_divide(x, 10) % 4 == 0) & (np.floor_divide(y, 10) % 4 == 0)
    eligible = thin & (partitions >= 0)
    if cohort == 'development':
        eligible &= partitions < 2
        excluded = np.array([[(a, b) in forbidden for a in np.unique(gx)] for b in np.unique(gy)])
        gx_lookup = np.searchsorted(np.unique(gx), gx)
        gy_lookup = np.searchsorted(np.unique(gy), gy)
        eligible &= ~excluded[np.ix_(gy_lookup, gx_lookup)]
    else:
        partitions.fill(2)
    return eligible, partitions, gx, gy, x.ravel(), y.ravel()


def provenance(path, composite, snapshot):
    state = path.stat()
    frozen = snapshot[path.name]
    if (state.st_size, state.st_mtime_ns) != (frozen['bytes'], frozen['mtimeNs']):
        raise ValueError(f'Locked composite changed: {path.name}')
    scenes = [{key: item[key] for key in ('id', 'date', 'collection', 'archive', 'boa_calibration') if key in item}
              for item in composite.sources]
    return dict(**frozen, sha256=digest(path), sceneMetadataSha256=json_digest(scenes), scenes=scenes)


def assert_selection(plan, selection_path, development_path):
    if selection_path is None or development_path is None:
        raise ValueError('Pass the frozen selection and its development dataset before extracting the holdout')
    selection = json.loads(selection_path.read_text())
    if selection['development_sha256'] != digest(development_path):
        raise ValueError('Selection was not frozen on this development snapshot')
    if selection['task'] != 'loss' or not set(selection['development_years']) <= set(plan['targetYears']['development']):
        raise ValueError('Selection used data outside the loss development period')
    with np.load(development_path, allow_pickle=False) as dataset:
        source = json.loads(str(dataset['metadata']))
        if source['planSha256'] != json_digest(plan):
            raise ValueError('Frozen selection uses a different geographic plan')
    return digest(selection_path)


def extract(plan, cohort, snapshot_path, reference_cache, output, selection_digest=None):
    if output.exists():
        raise ValueError(f'Experiment dataset already exists: {output}')
    snapshot = json.loads((snapshot_path / 'snapshot.json').read_text())
    forbidden = {tuple(group) for group in plan['holdoutGroups']}
    old_groups = {tuple(group) for group in plan['previousGroups']}
    parts = defaultdict(list)
    lineage, by_tile, assets = {}, {}, defaultdict(set)
    crs = CRS.from_string(plan['crs'])
    years = plan['targetYears'][cohort]
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', GDAL_HTTP_TIMEOUT=20,
                      GDAL_HTTP_MAX_RETRY=1, GDAL_CACHEMAX=64 * 1024 * 1024), ExitStack() as stack:
        references = References(stack, reference_cache, crs)
        for tile_index, tile in enumerate(plan['tiles'][cohort]):
            tile_groups = groups(tile)
            if tile_groups & old_groups or (cohort == 'holdout') != (tile in plan['tiles']['holdout']):
                raise ValueError(f'Unexpected spatial fold for {tile}')
            by_tile[tile] = {}
            first = years[0] - 1
            prior_path = snapshot_path / f'{tile}-{first}.npz'
            before = read_composite(prior_path)
            lineage[prior_path.name] = provenance(prior_path, before, snapshot['files'])
            shape, transform = before.valid.shape, before.transform
            eligible, partitions, gx, gy, x, y = eligible_cells(before, cohort, forbidden)
            bounds = transform_bounds(crs, 'EPSG:4326', *array_bounds(*shape, transform))
            reference_before = None
            for year in years:
                current_path = snapshot_path / f'{tile}-{year}.npz'
                after = read_composite(current_path)
                lineage[current_path.name] = provenance(current_path, after, snapshot['files'])
                if after.transform != transform or after.valid.shape != shape:
                    raise ValueError(f'Composite geometry changed: {current_path.name}')
                usable = eligible & before.valid & after.valid
                reference_after = None
                if usable.any():
                    reference_before = (references.impact(year - 1, bounds, shape, transform)
                                        if reference_before is None else reference_before)
                    reference_after = references.impact(year, bounds, shape, transform)
                    stable, positive = impact_transition(reference_before, reference_after)
                    rows, cols = np.nonzero(usable & (stable | positive))
                    if rows.size:
                        samples = temporal_features(before.bands[:, rows, cols].T, after.bands[:, rows, cols].T)
                        parts['x'].append(np.column_stack((samples, sampled_context(after, before, rows, cols))))
                        parts['y'].append(positive[rows, cols].astype('uint8'))
                        parts['split'].append(partitions[rows, cols])
                        parts['year'].append(np.full(rows.size, year, dtype='uint16'))
                        parts['group'].append(np.column_stack((gx[cols], gy[rows])))
                        parts['pixel'].append(np.column_stack((x[cols], y[rows])).astype('int32'))
                        parts['tile'].append(np.full(rows.size, tile_index, dtype='uint16'))
                        for source_year, composite in ((year - 1, before), (year, after)):
                            assets[source_year].update(item['id'] for item in composite.sources)
                    by_tile[tile][str(year)] = dict(clearSampleLocations=int(usable.sum()),
                                                    samples=int(rows.size), positives=int(positive[rows, cols].sum()))
                else:
                    by_tile[tile][str(year)] = dict(clearSampleLocations=0, samples=0, positives=0)
                before, reference_before = after, reference_after
            print(f'{cohort} {tile_index + 1}/{len(plan["tiles"][cohort])} {tile} complete', flush=True)
        if not parts['y']:
            raise ValueError('No eligible paired Sentinel observations intersected the reference class domain')

        dataset = {key: np.concatenate(chunks) for key, chunks in parts.items()}
        used = set(map(tuple, dataset['group'].tolist()))
        if used & old_groups or (cohort == 'development' and used & forbidden) or (cohort == 'holdout' and not used <= forbidden):
            raise ValueError('Sample groups failed geographic separation')
        metadata = dict(
            task='loss', scope=f'Bo‘stonliq district-wide sampling frame, fixed {cohort} geography',
            crs=plan['crs'], bands=BANDS, features=(*TEMPORAL_FEATURES, *TEMPORAL_CONTEXT_FEATURES),
            tiles=len(np.unique(dataset['tile'])), sampledTileOrder=plan['tiles'][cohort],
            reference=REFERENCE_NAMES['impact'], reference_key='impact', reference_urls=sorted(references.urls),
            sentinel_scene_ids={year: sorted(ids) for year, ids in sorted(assets.items())},
            inputSource=snapshot['source'], inputComposites=lineage, tileTargetCounts=by_tile,
            planSha256=json_digest(plan), frozenSelectionSha256=selection_digest,
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.with_suffix('.tmp').open('wb') as stream:
        np.savez_compressed(stream, **dataset, metadata=json.dumps(metadata))
    output.with_suffix('.tmp').replace(output)
    print(f'{cohort}: {len(dataset["y"]):,} matched weak reference samples over {len(used)} blocks', flush=True)


def score_records(plan, holdout, selection, issued, output, issued_cover=None):
    from ml.infer import predict_scores
    from ml.retrain import calibration_score, load_frozen
    from threadpoolctl import threadpool_limits

    if output.exists():
        raise ValueError(f'Per-record scores already exist: {output}')
    candidate, _ = load_frozen(selection.parent)
    published = json.loads(issued.read_text())
    with np.load(holdout, allow_pickle=False) as dataset:
        metadata = json.loads(str(dataset['metadata']))
        feature_names = metadata['features']
        x = dataset['x']
        output_data = {key: dataset[key] for key in ('y', 'year', 'group', 'pixel', 'tile')}
        if set(dataset['split']) != {2} or metadata['planSha256'] != json_digest(plan):
            raise ValueError('Per-record scoring requires the frozen holdout dataset')
    if metadata['frozenSelectionSha256'] != digest(selection):
        raise ValueError('The candidate selection changed after holdout extraction')
    if feature_names[:len(published['features'])] != published['features']:
        raise ValueError('Published model has a different feature ordering')
    with threadpool_limits(limits=4):
        output_data['candidateRaw'], output_data['candidate'] = calibration_score(candidate, x)
        output_data['issued'] = predict_scores(published, x[:, :len(published['features'])])
        if issued_cover is not None:
            cover_model = json.loads(issued_cover.read_text())
            columns = [feature_names.index(f'before_{feature}') for feature in cover_model['features']]
            output_data['issuedCoverGate'] = predict_scores(cover_model, x[:, columns]) >= cover_model['threshold']
    score_source = dict(
        holdoutSha256=digest(holdout), frozenSelectionSha256=digest(selection), issuedModelSha256=digest(issued),
        candidateThreshold=candidate['threshold'], issuedThreshold=published['threshold'],
        sampledTileOrder=metadata['sampledTileOrder'], crs=metadata['crs'], reference=metadata['reference'],
    )
    if issued_cover is not None:
        score_source['issuedCoverModelSha256'] = digest(issued_cover)
        score_source['issuedCoverThreshold'] = cover_model['threshold']
    with output.with_suffix('.tmp').open('wb') as stream:
        np.savez_compressed(stream, **output_data, metadata=json.dumps(score_source))
    output.with_suffix('.tmp').replace(output)
    print(f'Saved both scores on {len(output_data["y"]):,} identical weak-label records.', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('plan', 'pin', 'development', 'holdout', 'scores'))
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--boundary', type=Path, default=Path('web/data/forest/bostanliq.geojson'))
    parser.add_argument('--source', type=Path)
    parser.add_argument('--snapshot', type=Path)
    parser.add_argument('--references', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--selection', type=Path)
    parser.add_argument('--development-data', type=Path)
    parser.add_argument('--holdout-data', type=Path)
    parser.add_argument('--issued', type=Path, default=Path('ml/artifacts/loss.json'))
    parser.add_argument('--issued-cover', type=Path)
    args = parser.parse_args()
    if args.stage == 'plan':
        if args.plan.exists():
            raise ValueError(f'Geographic design is already frozen at {args.plan}')
        write_json(args.plan, plan_experiment(args.boundary))
    else:
        plan = json.loads(args.plan.read_text())
        if args.stage == 'pin':
            pin(plan, args.source, args.snapshot)
        elif args.stage == 'scores':
            score_records(plan, args.holdout_data, args.selection, args.issued, args.output, args.issued_cover)
        else:
            selection_hash = (assert_selection(plan, args.selection, args.development_data)
                              if args.stage == 'holdout' else None)
            extract(plan, args.stage, args.snapshot, args.references, args.output, selection_hash)
