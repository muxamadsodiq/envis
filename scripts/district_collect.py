"""Stage district-wide Sentinel-2 scenes once, then composite exact-grid blocks.

Requires the Falakus forest package on PYTHONPATH and a cache/district/catalog
from forest.collect. Run on the raster worker with its working cache outside
of the published site.
"""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
from datetime import datetime
from threading import Lock
from urllib.parse import urlsplit
from uuid import uuid4
import warnings

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_geom
from rasterio.windows import Window
from shapely.geometry import box, mapping, shape
from shapely.validation import make_valid

from forest.collect import BANDS, CRS, GDAL, blocks, clear_pixels, get_json, legacy_calibrated, read

NODATA = -32768
YEAR_ORDER = (2018, 2025, 2022, 2021, 2019, 2020, 2023, 2024)
MIRROR_TOKENS = {}
TOKEN_LOCK = Lock()


def projected(geometry):
    return make_valid(shape(transform_geom("EPSG:4326", CRS, mapping(geometry))))


def aligned_grid(region, resolution):
    left, bottom, right, top = region.bounds
    x0 = math.floor(left / resolution) * resolution
    y0 = math.ceil(top / resolution) * resolution
    return dict(crs=CRS, transform=from_origin(x0, y0, resolution, resolution),
                width=math.ceil((right - x0) / resolution),
                height=math.ceil((y0 - bottom) / resolution))


def mask(region, grid):
    return geometry_mask([mapping(region)], (grid["height"], grid["width"]),
                         grid["transform"], invert=True)


def atomic_json(path, value):
    temp = path.with_suffix(f".{uuid4().hex}.tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    temp.replace(path)


def acquisition_date(scene):
    return scene["properties"]["datetime"][:10]


def source_record(scene, clear_count):
    return dict(id=scene["id"], date=acquisition_date(scene), clear_pixels=int(clear_count),
                collection=scene["collection"], archive=scene.get("archive", "Element 84 Earth Search"),
                boa_calibration="already-applied" if legacy_calibrated(scene) else "asset-scale-offset")


def candidates(catalog, geographic_aoi):
    _, records = json.loads(catalog.read_text())
    for scene in records:
        if not all(key in scene["assets"] for key in (*BANDS, "scl")):
            continue
        if scene["collection"] == "sentinel-2-l2a" and not legacy_calibrated(scene):
            continue
        footprints = make_valid(shape(scene["geometry"])).intersection(geographic_aoi)
        if footprints.area / geographic_aoi.area >= 0.001:
            yield scene, projected(footprints)


def signed_href(href):
    url = urlsplit(href)
    if url.hostname != "sentinel2l2a01.blob.core.windows.net" or url.query:
        return href
    container = url.path.split("/")[1]
    with TOKEN_LOCK:
        token, expiry = MIRROR_TOKENS.get(container, ("", 0))
        if expiry < time.time() + 300:
            credentials = get_json(f"https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel2l2a01/{container}")
            token = credentials["token"]
            expiry = datetime.fromisoformat(credentials["msft:expiry"].replace("Z", "+00:00")).timestamp()
            MIRROR_TOKENS[container] = (token, expiry)
    return f"{href}?{token}"


def failure_details(scene, error):
    return type(error).__name__ if scene.get("archive") else str(error)


def read_retry(asset, grid, categorical=False):
    for attempt in range(3):
        try:
            return read(signed_href(asset["href"]), grid, categorical)
        except (OSError, rasterio.errors.RasterioError):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def screened_scene(candidate, screen_grid, inside, output):
    scene, region = candidate
    path = output / f"{scene['id']}-screen.npy"
    if path.exists():
        return np.load(path)
    scl = read_retry(scene["assets"]["scl"], screen_grid, categorical=True)
    result = clear_pixels(scl) & inside & mask(region, screen_grid)
    temporary = path.with_suffix(f".{uuid4().hex}.tmp")
    with temporary.open("wb") as stream:
        np.save(stream, result)
    temporary.replace(path)
    return result


def select_scenes(scene_masks, inside, goal, limit):
    dates = defaultdict(lambda: np.zeros(inside.shape, dtype=bool))
    coverage = np.zeros(inside.shape, dtype="uint8")
    pending = scene_masks.copy()
    chosen = []
    for _ in range(limit):
        weight = np.where(inside, np.maximum(goal + 1 - coverage.astype("int16"), 0), 0)
        by_day = {acquisition_date(scene): weight * ~dates[acquisition_date(scene)]
                  for scene, _, _ in pending}
        scores = [int((by_day[acquisition_date(scene)] * clear).sum()) for scene, _, clear in pending]
        if not scores or max(scores) == 0:
            break
        scene, region, clear = pending.pop(int(np.argmax(scores)))
        date = acquisition_date(scene)
        coverage += clear & ~dates[date]
        dates[date] |= clear
        chosen.append((scene, region))
        if (coverage[inside] >= goal).mean() >= .985:
            break
    return chosen, coverage


def clear_windows(clear, size=512):
    """Restrict full-resolution COG reads to strips touching usable AOI pixels."""
    for first_row in range(0, clear.shape[0], size):
        last_row = min(first_row + size, clear.shape[0])
        columns = np.flatnonzero(clear[first_row:last_row].any(axis=0))
        if not columns.size:
            continue
        splits = np.flatnonzero(np.diff(columns) > size) + 1
        for section in np.split(columns, splits):
            left, right = int(section[0]), int(section[-1]) + 1
            yield Window(left, first_row, right - left, last_row - first_row)


def source_url(href):
    url = urlsplit(href)
    if url.hostname in ("e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com",
                        "sentinel-cogs.s3.us-west-2.amazonaws.com"):
        return f"/vsis3/{url.hostname.split('.', 1)[0]}{url.path}"
    return href


def scaled_band(asset, scene, grid, clear, windows):
    declared = asset["raster:bands"][0]
    scale = declared["scale"] * 10000
    offset = 0 if legacy_calibrated(scene) else declared["offset"] * 10000
    options = dict(GDAL, AWS_NO_SIGN_REQUEST="YES", AWS_REGION="us-west-2",
                   AWS_S3_ENDPOINT="s3.us-west-2.amazonaws.com", GDAL_HTTP_MULTIRANGE="YES")
    for attempt in range(3):
        result = np.full(clear.shape, NODATA, dtype="int16")
        try:
            url = source_url(signed_href(asset["href"]))
            with rasterio.Env(**options), rasterio.open(url) as src:
                with WarpedVRT(src, **grid, src_nodata=0, nodata=0, resampling=Resampling.bilinear) as vrt:
                    for window in windows:
                        section = window.toslices()
                        raw = vrt.read(1, window=window)
                        data = raw.astype("float32") * scale + offset
                        valid = clear[section] & (raw != 0) & (data >= 0)
                        result[section] = np.where(valid, np.round(np.minimum(data, 32767)), NODATA)
            return result
        except (OSError, rasterio.errors.RasterioError):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def stage(candidate, output, pool):
    scene, region = candidate
    path = output / f"{scene['id']}.tif"
    if path.exists():
        return path
    grid = aligned_grid(region, 10)
    assets = scene["assets"]
    scl = read_retry(assets["scl"], grid, categorical=True)
    clear = clear_pixels(scl) & mask(region, grid)
    if not clear.any():
        return None
    windows = tuple(clear_windows(clear))
    temporary = path.with_suffix(f".{uuid4().hex}.tmp")
    started = time.monotonic()
    try:
        futures = [pool.submit(scaled_band, assets[band], scene, grid, clear, windows) for band in BANDS]
        with rasterio.open(temporary, "w", driver="GTiff", **grid, count=len(BANDS), dtype="int16",
                           nodata=NODATA, tiled=True, blockxsize=256, blockysize=256,
                           compress="deflate", zlevel=2, predictor=2, interleave="band", sparse_ok=True) as dst:
            for index, (band, future) in enumerate(zip(BANDS, futures), 1):
                dst.write(future.result(), index)
                dst.set_band_description(index, band)
                print(f"{scene['id']} {band}: {time.monotonic() - started:.0f}s", flush=True)
            dst.scales = (0.0001,) * len(BANDS)
            dst.update_tags(scene=scene["id"], acquired=acquisition_date(scene), collection=scene["collection"])
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"{scene['id']}: staged {path.stat().st_size / 1e6:.1f} MB", flush=True)
    return path


def block_cube(source, grid, inside):
    source_bounds = box(*source.bounds)
    x, y = grid["transform"].c, grid["transform"].f
    tile_box = box(x, y - grid["height"] * 10, x + grid["width"] * 10, y)
    if not source_bounds.intersects(tile_box):
        return None
    col, row = (~source.transform) * (x, y)
    window = Window(round(col), round(row), grid["width"], grid["height"])
    values = source.read(window=window, boundless=True, fill_value=NODATA)
    good = inside & (values != NODATA).all(axis=0)
    if not good.any():
        return None
    values[:, ~good] = NODATA
    return values, good


def mosaic_block(grid, inside, sources):
    daily = {}
    used = []
    for scene, source in sources:
        sample = block_cube(source, grid, inside)
        if sample is None:
            continue
        values, good = sample
        date = acquisition_date(scene)
        if date in daily:
            missing = good & (daily[date][0] == NODATA)
            if not missing.any():
                continue
            daily[date][:, missing] = values[:, missing]
            good = missing
        else:
            daily[date] = values
        used.append(source_record(scene, good.sum()))
    if not used:
        return None
    stack = np.stack(list(daily.values())).astype("float32")
    count = np.sum(stack[:, 0] != NODATA, axis=0, dtype="uint8")
    stack[stack == NODATA] = np.nan
    median = np.nanmedian(stack, axis=0, overwrite_input=True)
    median[:, count < 2] = NODATA
    return np.round(median).astype("int16"), count, used


def composite_group(tiles, sources, year_output, year):
    valid = total = completed = 0
    scene_plan = json.dumps([scene["id"] for scene, _ in sources])
    for key, _, grid, inside in tiles:
        total += int(inside.sum())
        path = year_output / f"{key}-{year}.npz"
        if path.exists():
            with np.load(path) as previous:
                if "scene_plan" in previous and previous["scene_plan"].item() == scene_plan:
                    good = int((inside & (previous["counts"] >= 2)).sum())
                    valid += good
                    completed += good > 0
                    continue
        result = mosaic_block(grid, inside, sources)
        if result is None:
            count = np.zeros(inside.shape, dtype="uint8")
            bands = np.full((len(BANDS), *inside.shape), NODATA, dtype="int16")
            used = []
        else:
            bands, count, used = result
        good = int((inside & (count >= 2)).sum())
        temporary = path.with_suffix(f".{uuid4().hex}.tmp")
        with temporary.open("wb") as stream:
            np.savez_compressed(stream, bands=bands, counts=count, inside=inside,
                                transform=np.array(grid["transform"])[:6], sources=json.dumps(used),
                                scene_plan=scene_plan)
        temporary.replace(path)
        valid += good
        completed += good > 0
        if good and completed % 20 == 0:
            print(f"{year}: {completed} blocks written", flush=True)
    return completed, valid, total


def composite_blocks(aoi, sources, output, year, workers):
    year_output = output / "composites"
    year_output.mkdir(exist_ok=True)
    tiles = list(blocks(aoi))
    chunk_size = math.ceil(len(tiles) / workers)
    batches = [tiles[start:start + chunk_size] for start in range(0, len(tiles), chunk_size)]

    def render(batch):
        with ExitStack() as handles:
            opened = [(scene, handles.enter_context(rasterio.open(path))) for scene, path in sources]
            return composite_group(batch, opened, year_output, year)

    with warnings.catch_warnings(), ThreadPoolExecutor(workers) as pool:
        warnings.filterwarnings("ignore", message="All-NaN slice encountered", category=RuntimeWarning)
        completed, valid, total = map(sum, zip(*pool.map(render, batches)))
    return dict(blocks=completed, valid_pixels=valid, district_pixels=total,
                coverage_pct=round(100 * valid / total, 3))


def process_year(year, input_dir, aoi, output, max_scenes, screen_workers, scene_workers, band_workers,
                 mosaic_workers):

    directory = output / str(year)
    directory.mkdir(exist_ok=True)
    progress = directory / "summary.json"
    if progress.exists():
        result = json.loads(progress.read_text())
        if (result.get("max_scenes", 22) >= max_scenes and not result.get("failed_scenes")
                and not result.get("failed_screens")):
            print(f"{year}: resume {result}", flush=True)
            return
    regional = projected(aoi)
    screen_grid = aligned_grid(regional, 160)
    inside = mask(regional, screen_grid)
    catalogue = list(candidates(input_dir / "catalog" / f"{year}.json", aoi))
    print(f"{year}: screening {len(catalogue)} candidate scenes at 160 m", flush=True)
    with ThreadPoolExecutor(screen_workers) as pool:
        pending = [pool.submit(screened_scene, candidate, screen_grid, inside, directory)
                   for candidate in catalogue]
        scene_masks, failed_screens = [], []
        for (scene, region), future in zip(catalogue, pending):
            try:
                scene_masks.append((scene, region, future.result()))
            except (OSError, rasterio.errors.RasterioError) as error:
                print(f"{scene['id']}: quality screen failed ({failure_details(scene, error)})", flush=True)
                failed_screens.append(scene["id"])
    selected, predicted = select_scenes(scene_masks, inside, goal=3, limit=max_scenes)
    print(f"{year}: {len(selected)} scenes selected; 160 m screen predicts "
          f"{(predicted[inside] >= 2).mean():.1%} usable", flush=True)
    with ExitStack() as stack:
        scene_pool = stack.enter_context(ThreadPoolExecutor(scene_workers))
        band_pool = stack.enter_context(ThreadPoolExecutor(band_workers))
        pending = [scene_pool.submit(stage, candidate, directory, band_pool) for candidate in selected]
        staged, failed = [], []
        for (scene, _), future in zip(selected, pending):
            try:
                path = future.result()
            except (OSError, rasterio.errors.RasterioError) as error:
                print(f"{scene['id']}: spectral download failed ({failure_details(scene, error)})", flush=True)
                failed.append(scene["id"])
            else:
                if path is not None:
                    staged.append((scene, path))
        if not staged:
            raise RuntimeError(f"{year}: no staged scenes")
    result = composite_blocks(aoi, staged, output, year, mosaic_workers)
    result.update(scene_ids=[scene["id"] for scene, _ in staged], failed_scenes=failed,
                  failed_screens=failed_screens,
                  blocks_processed=sum(1 for _ in blocks(aoi)), max_scenes=max_scenes)
    atomic_json(progress, result)
    print(f"{year}: {result['coverage_pct']:.3f}% district coverage from {result['blocks']} blocks", flush=True)



def run_seasons(args):
    """Start a fresh raster worker per season so native caches are reclaimed."""
    policy = dict(os.environ, MALLOC_ARENA_MAX="2", GDAL_CACHEMAX="128", VSI_CACHE_SIZE="4194304")
    base = [sys.executable, "-u", str(Path(__file__).resolve()), "--input", str(args.input),
            "--output", str(args.output), "--max-scenes", str(args.max_scenes),
            "--screen-workers", str(args.screen_workers), "--scene-workers", str(args.scene_workers),
            "--band-workers", str(args.band_workers), "--mosaic-workers", str(args.mosaic_workers)]
    failures = []
    for year in args.years:
        print(f"Starting independent raster worker for {year}", flush=True)
        result = subprocess.run([*base, "--years", str(year)], env=policy, check=False)
        if result.returncode:
            failures.append(year)
    if failures:
        raise SystemExit(f"Missing years: {failures}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Existing district catalog and AOI directory")
    parser.add_argument("--output", type=Path, required=True, help="Working cache for staged scenes and composites")
    parser.add_argument("--years", type=int, nargs="+", choices=sorted(YEAR_ORDER), default=YEAR_ORDER)
    parser.add_argument("--max-scenes", type=int, default=10)
    parser.add_argument("--screen-workers", type=int, default=12)
    parser.add_argument("--scene-workers", type=int, default=2)
    parser.add_argument("--band-workers", type=int, default=8)
    parser.add_argument("--mosaic-workers", type=int, default=2)
    args = parser.parse_args()
    if min(args.screen_workers, args.scene_workers, args.band_workers, args.mosaic_workers) < 1:
        parser.error("Worker counts must be positive")
    if len(args.years) > 1:
        run_seasons(args)
        return
    aoi = shape(json.loads((args.input / "aoi.geojson").read_text()))
    args.output.mkdir(parents=True, exist_ok=True)
    failures = []
    for year in args.years:
        try:
            process_year(year, args.input, aoi, args.output, args.max_scenes,
                         args.screen_workers, args.scene_workers, args.band_workers, args.mosaic_workers)
        except (RuntimeError, OSError, rasterio.errors.RasterioError) as error:
            failures.append(year)
            print(f"{year}: collection incomplete ({error})", flush=True)
    if failures:
        raise SystemExit(f"Missing years: {failures}")


if __name__ == "__main__":
    main()
