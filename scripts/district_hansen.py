"""Cross-check Sentinel-2 NDVI loss against native Hansen Global Forest Change cells."""

import argparse
import json
import math
from pathlib import Path
from uuid import uuid4

import numpy as np
import rasterio
from rasterio.warp import Resampling, reproject, transform_bounds
from rasterio.windows import Window, from_bounds

from forest.analysis import metrics
from forest.validation import hansen_tiles

ROOT = "https://storage.googleapis.com/earthenginepartners-hansen/GFC-2025-v1.13/"
DATASET = "https://developers.google.com/earth-engine/datasets/catalog/UMD_hansen_global_forest_change_2025_v1_13"


def native_window(src, bounds):
    edges = from_bounds(*bounds, src.transform)
    left, top = math.floor(edges.col_off), math.floor(edges.row_off)
    right, bottom = math.ceil(edges.col_off + edges.width), math.ceil(edges.row_off + edges.height)
    window = Window(left, top, right - left, bottom - top)
    return window.intersection(Window(0, 0, src.width, src.height))


def hansen_agreement(loss, cache):
    with rasterio.open(loss) as src:
        projected = src.read(1)
        coverage = (projected != src.nodata).astype("uint8")
        binary = np.where(coverage, projected, 255).astype("uint8")
        if not np.isin(projected, (0, 1, src.nodata)).all():
            raise ValueError("Expected binary NDVI candidate raster with no-data")
        bounds = transform_bounds(src.crs, "EPSG:4326", *src.bounds)
        transform, crs = src.transform, src.crs
    references, predictions, sources = [], [], []
    for tile in hansen_tiles(bounds):
        files = [f"Hansen_GFC-2025-v1.13_{kind}_{tile}.tif" for kind in ("lossyear", "datamask")]
        with rasterio.open(cache / files[0]) as ref, rasterio.open(cache / files[1]) as mask:
            if (ref.crs, ref.transform, ref.shape) != (mask.crs, mask.transform, mask.shape):
                raise ValueError(f"Mismatched native grids for Hansen {tile}")
            window = native_window(ref, bounds)
            dates = ref.read(1, window=window)
            land = mask.read(1, window=window) == 1
            validity = np.zeros(dates.shape, dtype="float32")
            fraction = np.full(dates.shape, -1, dtype="float32")
            grid = dict(src_crs=crs, src_transform=transform, dst_crs=ref.crs,
                        dst_transform=ref.window_transform(window), resampling=Resampling.average,
                        warp_mem_limit=128)
            reproject(coverage, validity, **grid)
            reproject(binary, fraction, src_nodata=255, dst_nodata=-1, **grid)
            comparable = land & (validity >= .98) & (fraction >= 0) & (dates <= 25)
            references.append((dates[comparable] >= 19) & (dates[comparable] <= 25))
            predictions.append(fraction[comparable] >= .5)
            sources.extend(ROOT + name for name in files)
    agreement = metrics(np.concatenate(references), np.concatenate(predictions))
    agreement.update(product="Hansen Global Forest Change v1.13", dataset=DATASET,
                     sources=sources, comparison_years=[2019, 2025],
                     grid="Native Hansen WGS84 cells, nominal ~28 m",
                     method="Area-weighted aggregation of 10 m candidates. Include mapped land cells with ≥98% paired Sentinel-2 coverage. Flag Sentinel-2 loss when candidates cover ≥50% of the valid cell.",
                     interpretation="Product agreement between NDVI loss candidates and Landsat stand-replacement loss. Manual interpretation scores are reported separately.",
                     sentinel2_coverage_threshold=.98, candidate_area_fraction_threshold=.5)
    return agreement


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--loss", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    score = hansen_agreement(args.loss, args.cache)
    temporary = args.output.with_suffix(f".{uuid4().hex}.tmp")
    temporary.write_text(json.dumps(score, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(args.output)
    print(json.dumps(score, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
