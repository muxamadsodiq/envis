"""Run exported model weights with NumPy and write scores to a GeoTIFF."""

import argparse
import json
from pathlib import Path

import numpy as np
import rasterio

from ml.data import read_composite, spectral_features, temporal_features


def predict_scores(model, features):
    if isinstance(model, Path):
        model = json.loads(model.read_text())
    if model.get("format") != "sentinel2-mlp-v1":
        raise ValueError("Unrecognized model format")
    x = (features - np.asarray(model["center"], dtype="float32")) / np.asarray(model["scale"], dtype="float32")
    layers = model["layers"]
    for number, layer in enumerate(layers):
        x = x @ np.asarray(layer["weight"], dtype="float32").T + np.asarray(layer["bias"], dtype="float32")
        if number < len(layers) - 1:
            x = np.maximum(x, 0)
    return (1 / (1 + np.exp(-np.clip(x[:, 0], -80, 80)))).astype("float32")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--current", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--crs", default="EPSG:32642")
    args = parser.parse_args()
    model = json.loads(args.model.read_text())
    if (model["task"] == "loss") != (args.previous is not None):
        parser.error("Supply --previous for a loss model only")
    current = read_composite(args.current)
    previous = read_composite(args.previous) if args.previous else None
    valid = current.valid
    if previous is not None:
        if previous.transform != current.transform or previous.valid.shape != current.valid.shape:
            parser.error("Current and previous rasters must have the same grid")
        valid = valid & previous.valid
    scores = np.full(valid.shape, -9999, dtype="float32")
    rows, cols = np.nonzero(valid)
    for start in range(0, rows.size, 32768):
        window = slice(start, start + 32768)
        r, c = rows[window], cols[window]
        bands = current.bands[:, r, c].T
        features = (temporal_features(previous.bands[:, r, c].T, bands)
                    if previous is not None else spectral_features(bands))
        scores[r, c] = predict_scores(model, features)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(args.output, "w", driver="GTiff", height=valid.shape[0], width=valid.shape[1],
                       count=1, dtype="float32", nodata=-9999, transform=current.transform,
                       crs=args.crs, compress="deflate") as raster:
        raster.write(scores, 1)
        raster.update_tags(task=model["task"], threshold=model["threshold"], model=args.model.name)


if __name__ == "__main__":
    main()
