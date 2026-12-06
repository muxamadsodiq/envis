"""Render portable PyTorch-derived scores over real Sentinel-2 pilot composites."""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image
from rasterio.transform import from_bounds
from rasterio.warp import Resampling, reproject, transform_bounds

from ml.data import read_composite, spectral_features, temporal_features
from ml.infer import predict_scores


def scores_for(model, current, previous=None, baseline=None):
    keep = current.valid.copy()
    if previous is not None:
        keep &= previous.valid & baseline
    out = np.full(keep.shape, -1, dtype='float32')
    rows, cols = np.nonzero(keep)
    for start in range(0, len(rows), 32768):
        stop = start + 32768
        r, c = rows[start:stop], cols[start:stop]
        current_bands = current.bands[:, r, c].T
        features = spectral_features(current_bands) if previous is None else temporal_features(previous.bands[:,r,c].T, current_bands)
        out[r,c] = predict_scores(model, features)
    return out


def paint(scores, current, bounds, target, change=False):
    left, bottom, right, top = transform_bounds('EPSG:4326', 'EPSG:3857', *bounds)
    height, width = scores.shape
    projected = np.full_like(scores, -1)
    reproject(scores, projected, src_crs='EPSG:32642', src_transform=current.transform, src_nodata=-1,
              dst_crs='EPSG:3857', dst_transform=from_bounds(left, bottom, right, top, width, height),
              dst_nodata=-1, resampling=Resampling.nearest)
    score = np.clip(projected, 0, 1)
    low = np.asarray([233, 231, 211], dtype='float32')
    high = np.asarray([185, 61, 83] if change else [15, 91, 51], dtype='float32')
    rgb = low[None,None,:] * (1 - score[:,:,None]) + high[None,None,:] * score[:,:,None]
    alpha = np.where(projected >= 0, 255, 0).astype('uint8')
    Image.fromarray(np.dstack((rgb.astype('uint8'), alpha))).save(target, quality=88, method=4)


def run(cache, out):
    manifest = json.loads(Path('web/data/forest/pilot/manifest.json').read_text())
    cover, change = [json.loads(Path(f'ml/artifacts/{part}.json').read_text()) for part in ('cover','loss')]
    out.mkdir(parents=True, exist_ok=True)
    tiles = []
    for tile in manifest['tiles']:
        identity = tile['id']
        records = {}
        previous = baseline = None
        for year in manifest['years']:
            raw = cache / f'{identity}-{year}.npz'
            current = read_composite(raw)
            canopy = scores_for(cover, current)
            cover_file = f'{identity}-{year}-cover.webp'
            paint(canopy, current, tile['bounds'], out / cover_file)
            records[year] = {'cover': f'data/model/{cover_file}'}
            if previous is not None:
                changes = scores_for(change, current, previous, baseline)
                loss_file = f'{identity}-{year}-loss.webp'
                paint(changes, current, tile['bounds'], out / loss_file, change=True)
                records[year]['loss'] = f'data/model/{loss_file}'
            previous, baseline = current, canopy >= cover['threshold']
        tiles.append({'id': identity, 'bounds': tile['bounds'], 'frames': records})
    result = {'scope': 'Chimgan–Chorvoq pilot', 'years': manifest['years'], 'tiles': tiles}
    (out.parent / 'model-layers.json').write_text(json.dumps(result, indent=2) + '\n')
    print(f"Rendered {len(tiles)} tiles across {len(manifest['years'])} summers")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=Path('../falakus-forest/cache/pilot'))
    parser.add_argument('--out', type=Path, default=Path('web/data/model'))
    options = parser.parse_args()
    run(options.cache, options.out)
