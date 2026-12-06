"""Compute label-free spectral texture in a 5×5 Sentinel-2 pixel window."""

import numpy as np

CONTEXT_FEATURES = tuple(f"{index}_{stat}_50m" for index in ("NDVI", "NBR", "NDMI")
                         for stat in ("mean", "standard_deviation"))
TEMPORAL_CONTEXT_FEATURES = tuple(f"{part}_{name}" for part in ("before", "after", "delta")
                                  for name in CONTEXT_FEATURES)


def neighborhood_features(bands, valid, rows, cols):
    offsets = np.arange(-2, 3)
    yy = rows[:, None, None] + offsets[None, :, None]
    xx = cols[:, None, None] + offsets[None, None, :]
    center_in_grid = (yy >= 0) & (xx >= 0) & (yy < valid.shape[0]) & (xx < valid.shape[1])
    yy = np.clip(yy, 0, valid.shape[0] - 1)
    xx = np.clip(xx, 0, valid.shape[1] - 1)
    usable = center_in_grid & valid[yy, xx]
    count = usable.sum(axis=(1, 2)).astype("float32").clip(min=1)
    nir = bands[1, yy, xx]
    features = []
    for other_band in (0, 3, 2):
        other = bands[other_band, yy, xx]
        total = nir + other
        values = np.divide(nir - other, total, out=np.zeros_like(nir), where=usable & (total > .01))
        mean = values.sum(axis=(1, 2)) / count
        variance = (values ** 2).sum(axis=(1, 2)) / count - mean ** 2
        features.extend((mean, np.sqrt(np.maximum(variance, 0))))
    return np.column_stack(features)


def sampled_context(current, previous, rows, cols):
    after = neighborhood_features(current.bands, current.valid, rows, cols)
    if previous is None:
        return after
    before = neighborhood_features(previous.bands, previous.valid, rows, cols)
    return np.column_stack((before, after, after - before))
