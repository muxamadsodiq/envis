"""Clip ESA WorldCover 2021 v200 tree cover to the Bo‘stonliq 10 m grid."""

import argparse
import json
import math
from pathlib import Path
from uuid import uuid4

import numpy as np
import rasterio
from rasterio.windows import Window
from shapely.geometry import box, shape

from district_collect import aligned_grid, projected, read_retry
from district_publish import COVER_NODATA, DISTRICT, PIXEL_HA, extent
from forest.analysis import WORLD_COVER
from forest.collect import blocks

SOURCE = "ESA WorldCover 2021 v200"
CITATION = "https://doi.org/10.5281/zenodo.7254221"
ATTRIBUTION = "© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium"
CLASSES = (10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 100)


def reference(aoi, output):
    tiles = list(blocks(aoi))
    grid = extent(tiles)
    district = np.zeros((grid["height"], grid["width"]), dtype=bool)
    cover = np.full(district.shape, COVER_NODATA, dtype="uint8")
    for _, _, block, inside in tiles:
        col, row = map(round, (~grid["transform"]) * (block["transform"].c, block["transform"].f))
        district[row:row + block["height"], col:col + block["width"]] = inside
    west, south, east, north = aoi.bounds
    sources = []
    for lon in range(math.floor(west / 3) * 3, math.ceil(east / 3) * 3, 3):
        for lat in range(math.floor(south / 3) * 3, math.ceil(north / 3) * 3, 3):
            region = aoi.intersection(box(lon, lat, lon + 3, lat + 3))
            if region.is_empty:
                continue
            name = f"N{lat:02}E{lon:03}"
            url = WORLD_COVER.format(name)
            # A 20 m margin on the projected crop permits both adjacent source
            # tiles to supply valid nearest-neighbor pixels at their seam.
            tile_grid = aligned_grid(projected(region).buffer(20), 10)
            data = read_retry({"href": url}, tile_grid, categorical=True)
            col, row = map(round, (~grid["transform"]) * (tile_grid["transform"].c, tile_grid["transform"].f))
            selection = Window(col, row, tile_grid["width"], tile_grid["height"])
            window = selection.intersection(Window(0, 0, grid["width"], grid["height"]))
            rows, cols = window.toslices()
            source_rows = slice(rows.start - row, rows.stop - row)
            source_cols = slice(cols.start - col, cols.stop - col)
            data = data[source_rows, source_cols]
            valid = district[rows, cols] & np.isin(data, CLASSES)
            cover[rows, cols][valid] = data[valid] == 10
            sources.append(url)
            print(f"{name}: {valid.sum():,} classified district pixels loaded", flush=True)
    valid = (cover != COVER_NODATA).sum()
    trees = (cover == 1).sum()
    district_pixels = int(district.sum())
    output.mkdir(parents=True, exist_ok=True)
    name = "worldcover-2021.tif"
    destination = output / name
    temporary = destination.with_suffix(f".{uuid4().hex}.tmp")
    with rasterio.open(temporary, "w", driver="GTiff", **grid, count=1, dtype="uint8",
                       nodata=COVER_NODATA, compress="deflate", tiled=True, sparse_ok=True) as dst:
        dst.write(cover, 1)
        dst.set_band_description(1, "ESA WorldCover 2021 tree cover (1), other land cover (0)")
        dst.update_tags(district=DISTRICT, product=SOURCE, year="2021", native_grid_m="10",
                        attribution=ATTRIBUTION, license="CC BY 4.0", citation=CITATION,
                        input_class="10", resampling="nearest neighbor")
    temporary.replace(destination)
    result = dict(raster=name, title="2021 tree-cover reference", source=SOURCE, year=2021,
                  annotation="ESA WorldCover class 10 (tree cover), resampled to the district 10 m UTM grid",
                  area_ha=round(valid * PIXEL_HA, 2), tree_cover_ha=round(trees * PIXEL_HA, 2),
                  district_area_ha=round(district_pixels * PIXEL_HA, 2),
                  coverage_pct=round(100 * valid / district_pixels, 5), citation=CITATION,
                  attribution=ATTRIBUTION, license="CC BY 4.0", sources=sources)
    result_path = output / "worldcover-2021.json"
    temporary = result_path.with_suffix(f".{uuid4().hex}.tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(result_path)
    print(json.dumps(result, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aoi", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    reference(shape(json.loads(args.aoi.read_text())), args.output)


if __name__ == "__main__":
    main()
