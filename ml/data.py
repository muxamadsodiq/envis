"""Build spatially partitioned weak-label samples from annual Sentinel-2 composites."""

import argparse
import json
import math
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from shutil import copyfileobj
from urllib.request import urlopen

import numpy as np
import rasterio
from affine import Affine
from rasterio.crs import CRS
from rasterio.transform import array_bounds
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_bounds

from ml.context_features import CONTEXT_FEATURES, TEMPORAL_CONTEXT_FEATURES, sampled_context

BANDS = ("B04", "B08", "B11", "B12", "B03", "B02")
FEATURES = (*BANDS, "NDVI", "NBR", "NDMI")
TEMPORAL_FEATURES = tuple(f"{part}_{name}" for part in ("before", "after", "delta") for name in FEATURES)
SPLITS = ("train", "validation", "test")
WORLD_COVER = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_{}_Map.tif"
HANSEN = "https://storage.googleapis.com/earthenginepartners-hansen/GFC-2025-v1.13/"
IMPACT = "https://lulctimeseries.blob.core.windows.net/lulctimeseriesv003"
REFERENCE_NAMES = {
    "cover": "ESA WorldCover 2021 v200 tree-cover class",
    "impact": "Esri and Impact Observatory annual 10 m tree-to-non-tree transitions",
    "hansen": "Hansen Global Forest Change 2000–2025 v1.13 calendar-year loss",
}


@dataclass
class Composite:
    bands: np.ndarray
    valid: np.ndarray
    transform: Affine
    sources: list


def read_composite(path):
    with np.load(path, allow_pickle=False) as data:
        raw = data["bands"]
        shape = raw.shape[1:]
        if raw.shape[0] != len(BANDS) or any(data[key].shape != shape for key in ("counts", "inside")):
            raise ValueError(f"{path}: inconsistent band or mask shapes")
        transform = Affine(*data["transform"])
        if (transform.a, transform.b, transform.d, transform.e) != (10, 0, 0, -10):
            raise ValueError(f"{path}: expected a north-up 10 m projected grid")
        valid = data["inside"].astype(bool) & (data["counts"] >= 2) & (raw != -32768).all(axis=0)
        return Composite(raw.astype("float32") / 10000, valid, transform, json.loads(str(data["sources"])))


def pixel_coordinates(shape, transform):
    x = transform.c + (np.arange(shape[1]) + .5) * 10
    y = transform.f - (np.arange(shape[0]) + .5) * 10
    return x[None, :], y[:, None]


def spatial_partition(shape, transform):
    x, y = pixel_coordinates(shape, transform)
    x_block = np.floor_divide(x, 2000).astype("int64")
    y_block = np.floor_divide(y, 2000).astype("int64")
    x_offset, y_offset = x % 2000, y % 2000
    interior = (x_offset >= 100) & (x_offset < 1900) & (y_offset >= 100) & (y_offset < 1900)
    bucket = (37 * x_block + 19 * y_block) % 10
    split = np.where(bucket < 6, 0, np.where(bucket < 8, 1, 2))
    return np.where(interior, split, -1).astype("int8")


def spectral_features(bands):
    red, nir, swir1, swir2, _, _ = bands.T
    indices = []
    for a, b in ((nir, red), (nir, swir2), (nir, swir1)):
        ratio = np.divide(a - b, a + b, out=np.zeros_like(a), where=(a + b) > .01)
        indices.append(ratio)
    return np.column_stack([bands, *indices])


def temporal_features(before, after):
    first, second = spectral_features(before), spectral_features(after)
    return np.column_stack([first, second, second - first])


def worldcover_tiles(bounds):
    west, south, east, north = bounds
    for lon in range(math.floor(west / 3) * 3, math.ceil(east / 3) * 3, 3):
        for lat in range(math.floor(south / 3) * 3, math.ceil(north / 3) * 3, 3):
            yield f"{'N' if lat >= 0 else 'S'}{abs(lat):02d}{'E' if lon >= 0 else 'W'}{abs(lon):03d}"


def hansen_tiles(bounds):
    west, south, east, north = bounds
    for lon in range(math.floor(west / 10) * 10, math.ceil(east / 10) * 10, 10):
        for lat in range(math.floor(south / 10) * 10 + 10, math.ceil(north / 10) * 10 + 1, 10):
            yield f"{abs(lat):02d}{'N' if lat >= 0 else 'S'}_{abs(lon):03d}{'E' if lon >= 0 else 'W'}"


def impact_tiles(bounds):
    west, south, east, north = bounds
    # Standard UTM zones and latitude bands for Uzbekistan and nearby areas.
    letters = "CDEFGHJKLMNPQRSTUVWX"
    for lon in range(math.floor((west + 180) / 6), math.ceil((east + 180) / 6)):
        for lat in range(math.floor((south + 80) / 8), math.ceil((north + 80) / 8)):
            yield f"{lon + 1:02d}{letters[lat]}"


def impact_transition(before, after):
    tree = before == 2
    known_non_tree = np.isin(after, (1, 4, 5, 7, 8, 9, 11))
    return tree & (after == 2), tree & known_non_tree


class References:
    def __init__(self, stack, cache, crs):
        self.stack, self.cache, self.crs = stack, cache, crs
        self.rasters = {}
        self.urls = set()

    def raster(self, url, download):
        if url not in self.rasters:
            local = self.cache / url.rsplit("/", 1)[-1]
            if download and not local.is_file():
                self.cache.mkdir(parents=True, exist_ok=True)
                temp = local.with_suffix(".download")
                try:
                    with urlopen(url, timeout=30) as response, temp.open("wb") as output:
                        copyfileobj(response, output)
                    temp.replace(local)
                finally:
                    temp.unlink(missing_ok=True)
            self.rasters[url] = self.stack.enter_context(rasterio.open(local if local.is_file() else url))
            self.urls.add(url)
        return self.rasters[url]

    def aligned(self, urls, shape, transform, download=False):
        result = np.full(shape, 255, dtype="uint8")
        for url in urls:
            src = self.raster(url, download)
            with WarpedVRT(src, crs=self.crs, transform=transform, height=shape[0], width=shape[1],
                           src_nodata=None, nodata=255,
                           resampling=rasterio.enums.Resampling.nearest) as aligned:
                values = aligned.read(1)
                np.copyto(result, values, where=values != 255)
        return result

    def cover(self, bounds, shape, transform):
        urls = [WORLD_COVER.format(tile) for tile in worldcover_tiles(bounds)]
        return self.aligned(urls, shape, transform)

    def impact(self, year, bounds, shape, transform):
        end = f"{year}1231" if year >= 2024 else f"{year + 1}0101"
        urls = [f"{IMPACT}/lc{year}/{tile}_{year}0101-{end}.tif" for tile in impact_tiles(bounds)]
        return self.aligned(urls, shape, transform)

    def hansen(self, layer, bounds, shape, transform):
        urls = [f"{HANSEN}Hansen_GFC-2025-v1.13_{layer}_{tile}.tif" for tile in hansen_tiles(bounds)]
        return self.aligned(urls, shape, transform, download=True)


def inventory(directory):
    tiles = defaultdict(dict)
    for path in sorted(directory.glob("*.npz")):
        tile, delimiter, year = path.stem.rpartition("-")
        if delimiter and year.isdigit() and 2018 <= int(year) <= 2025:
            tiles[tile][int(year)] = path
    if not tiles:
        raise ValueError(f"{directory}: no matching tile-YYYY.npz files")
    return tiles


def build_dataset(args):
    tiles = inventory(args.composites)
    crs = CRS.from_string(args.crs)
    if not crs.is_projected or crs.linear_units_factor[1] != 1:
        raise ValueError("Composite CRS must be a common projected CRS with metre units")
    parts = {key: [] for key in ("x", "y", "split", "year", "group")}
    assets = defaultdict(set)
    used_tiles = set()
    features = FEATURES if args.task == "cover" else TEMPORAL_FEATURES
    if args.context_features:
        features = (*features, *(CONTEXT_FEATURES if args.task == "cover" else TEMPORAL_CONTEXT_FEATURES))
    reference_key = "cover" if args.task == "cover" else args.loss_reference

    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY=2,
                      GDAL_HTTP_TIMEOUT=20), ExitStack() as stack:
        references = References(stack, args.references, crs)
        for tile_id, years in tiles.items():
            expected = [2021] if args.task == "cover" else list(range(2018, 2026))
            paths = {year: years[year] for year in expected if year in years}
            if not paths or (args.task == "loss" and len(paths) < 2):
                continue
            base = read_composite(next(iter(paths.values())))
            shape, transform = base.valid.shape, base.transform
            bounds = transform_bounds(crs, "EPSG:4326", *array_bounds(*shape, transform))
            split = spatial_partition(shape, transform)
            x, y = pixel_coordinates(shape, transform)
            thin = (np.floor_divide(x, 10) % 4 == 0) & (np.floor_divide(y, 10) % 4 == 0)
            eligible = (split >= 0) & thin
            if args.partition == "development":
                eligible &= split < 2
            elif args.partition == "external":
                split = np.full_like(split, 2)

            pair_years = sorted(year for year in paths if year - 1 in paths
                                and (args.last_label_year is None or year <= args.last_label_year))
            if reference_key == "cover":
                cover = references.cover(bounds, shape, transform)
                stable = np.isin(cover, (20, 30, 40, 50, 60, 70, 80, 90, 95, 100))
                positive = cover == 10
                pair_years = [2021] if args.last_label_year is None or args.last_label_year >= 2021 else []
            elif reference_key == "hansen":
                land = references.hansen("datamask", bounds, shape, transform) == 1
                canopy = references.hansen("treecover2000", bounds, shape, transform)
                loss_year = references.hansen("lossyear", bounds, shape, transform)
                stable = land & (canopy >= 20) & (canopy <= 100) & (loss_year == 0)
            else:
                label_years = sorted(set(pair_years) | {year - 1 for year in pair_years})
                annual_cover = {year: references.impact(year, bounds, shape, transform)
                                for year in label_years}

            for year in pair_years:
                current = base if paths[year] == next(iter(paths.values())) else read_composite(paths[year])
                if current.transform != transform or current.valid.shape != shape:
                    raise ValueError(f"{paths[year]}: composites are not aligned")
                valid = current.valid
                previous = None
                if args.task == "loss":
                    previous = base if paths[year - 1] == next(iter(paths.values())) else read_composite(paths[year - 1])
                    if previous.transform != transform or previous.valid.shape != shape:
                        raise ValueError(f"{paths[year - 1]}: composites are not aligned")
                    if reference_key == "hansen":
                        positive = land & (loss_year == year - 2000)
                    else:
                        stable, positive = impact_transition(annual_cover[year - 1], annual_cover[year])
                    valid = valid & previous.valid
                rows, cols = np.nonzero(eligible & valid & (stable | positive))
                if not rows.size:
                    continue
                current_values = current.bands[:, rows, cols].T
                samples = (temporal_features(previous.bands[:, rows, cols].T, current_values)
                           if previous is not None else spectral_features(current_values))
                if args.context_features:
                    samples = np.column_stack((samples, sampled_context(current, previous, rows, cols)))
                grouped_x = np.floor_divide(x[0, cols], 2000).astype("int64")
                grouped_y = np.floor_divide(y[rows, 0], 2000).astype("int64")
                parts["x"].append(samples)
                parts["y"].append(positive[rows, cols].astype("uint8"))
                parts["split"].append(split[rows, cols])
                parts["year"].append(np.full(rows.size, year, dtype="uint16"))
                parts["group"].append(np.column_stack([grouped_x, grouped_y]))
                used_tiles.add(tile_id)
                for date, composite in ((year, current), (year - 1, previous)):
                    if composite is not None:
                        assets[date].update(source["id"] for source in composite.sources)
            print(f"{args.task} {tile_id}: {len(pair_years)} year(s) inspected", flush=True)

        if not parts["x"]:
            raise ValueError("No usable samples from the supplied composites and references")
        dataset = {key: np.concatenate(chunks) for key, chunks in parts.items()}
        metadata = dict(task=args.task, scope=args.scope, crs=crs.to_string(), bands=BANDS, features=features,
                        tiles=len(used_tiles), reference=REFERENCE_NAMES[reference_key],
                        reference_key=reference_key, reference_urls=sorted(references.urls),
                        sentinel_scene_ids={year: sorted(ids) for year, ids in sorted(assets.items())})
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.with_suffix(".tmp").open("wb") as file:
            np.savez_compressed(file, **dataset, metadata=json.dumps(metadata))
        args.output.with_suffix(".tmp").replace(args.output)
        for index, name in enumerate(SPLITS):
            selected = dataset["y"][dataset["split"] == index]
            print(f"{name}: {selected.size} samples, {selected.sum()} positives", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", choices=("cover", "loss"), required=True)
    parser.add_argument("--loss-reference", choices=("impact", "hansen"), default="impact")
    parser.add_argument("--composites", type=Path, required=True)
    parser.add_argument("--references", type=Path, default=Path("ml/cache"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--crs", default="EPSG:32642")
    parser.add_argument("--context-features", action="store_true", help="Append validity-masked 50 m spectral texture")
    parser.add_argument("--partition", choices=("all", "development", "external"), default="all")
    parser.add_argument("--last-label-year", type=int, help="Latest target label year for development samples")
    build_dataset(parser.parse_args())


if __name__ == "__main__":
    main()
