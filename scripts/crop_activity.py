"""Publish a three-class Sentinel-2 seasonal activity screen for Bo‘stonliq."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import calendar
import hashlib
import json
from pathlib import Path
import uuid
import warnings

import numpy as np
from PIL import Image, ImageColor
import rasterio
from rasterio.features import geometry_mask
from rasterio.transform import array_bounds, from_origin
from rasterio.warp import Resampling, calculate_default_transform, reproject, transform_bounds, transform_geom
from rasterio.windows import Window, transform as window_transform
from shapely.geometry import mapping, shape

from scripts import monitor


OUTSIDE, ACTIVE, NO_SIGNAL, INSUFFICIENT = range(4)
CLASSES = [
    {"code": ACTIVE, "color": "#238448", "label": "Crop activity detected"},
    {"code": NO_SIGNAL, "color": "#dfa638", "label": "No seasonal crop signal detected"},
    {"code": INSUFFICIENT, "color": "#8a98a5", "label": "Insufficient clear observations"},
]
SEASON = ((4, 5), (6, 7), (8, 9))
MIN_PEAK = .45
MIN_RANGE = .18
MIN_DATES = 2
PIXEL_M = 30
REFERENCE = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_{}_Map.tif"
DATA = Path("web/data")


def classify(cropland, phases):
    observed = cropland & np.isfinite(phases).all(axis=0)
    peak, low = phases.max(axis=0), phases.min(axis=0)
    result = np.where(cropland, INSUFFICIENT, OUTSIDE).astype("uint8")
    result[observed] = NO_SIGNAL
    result[observed & (peak >= MIN_PEAK) & (peak - low >= MIN_RANGE)] = ACTIVE
    return result


def season_year(today):
    return today.year if today >= date(today.year, 10, 7) else today.year - 1


def crop_grid(district):
    projected = shape(transform_geom("EPSG:4326", monitor.CRS, mapping(district)))
    left, bottom, right, top = projected.bounds
    transform = from_origin(left, top, PIXEL_M, PIXEL_M)
    width, height = int(np.ceil((right - left) / PIXEL_M)), int(np.ceil((top - bottom) / PIXEL_M))
    inside = geometry_mask([mapping(projected)], (height, width), transform, invert=True)
    crop = np.zeros(inside.shape, dtype=bool)
    west, south, east, north = district.bounds
    sources = []
    for lat in range(3 * int(south // 3), 3 * int(np.ceil(north / 3)), 3):
        for lon in range(3 * int(west // 3), 3 * int(np.ceil(east / 3)), 3):
            href = REFERENCE.format(f"N{lat:02d}E{lon:03d}")
            reference = monitor.window({"href": href}, monitor.CRS, transform, height, width, "scl")
            crop |= inside & (reference == 40)
            sources.append(href)
    rows, cols = np.where(crop)
    if not rows.size:
        raise ValueError("The WorldCover cropland mask is empty")
    window = Window(int(cols.min()), int(rows.min()), int(cols.max() - cols.min() + 1), int(rows.max() - rows.min() + 1))
    return crop[window.toslices()], window_transform(window, transform), sources


def candidate_groups(year, months, bounds):
    start = date(year, months[0], 1)
    end = date(year, months[-1], calendar.monthrange(year, months[-1])[1])
    items = monitor.catalogue(start, end, bounds=bounds, cloud_max=None)
    by_month_tile = defaultdict(list)
    for item in items:
        if {"red", "nir", "scl"} <= item["assets"].keys():
            properties = item["properties"]
            key = (monitor.day(item)[:7], properties.get("grid:code", item["id"].split("_")[1]))
            by_month_tile[key].append(item)
    selected = defaultdict(list)
    for tile_items in by_month_tile.values():
        dates = set()
        for item in sorted(tile_items, key=lambda x: (x["properties"].get("eo:cloud_cover", 100), x["id"])):
            observed = monitor.day(item)
            if observed not in dates:
                selected[observed].append(item)
                dates.add(observed)
            if len(dates) >= 3:
                break
    return [selected[day] for day in sorted(selected)]


def crop_observations(group, transform, rows, cols):
    mosaic = np.full(rows.shape, np.nan, dtype="float32")
    used = []
    for item in group:
        bbox = item.get("bbox") or shape(item["geometry"]).bounds
        west, south, east, north = transform_bounds("EPSG:4326", monitor.CRS, *bbox)
        cmin, rmin = (~transform) * (west, north)
        cmax, rmax = (~transform) * (east, south)
        inside = (cols >= np.floor(cmin)) & (cols <= np.ceil(cmax)) & (rows >= np.floor(rmin)) & (rows <= np.ceil(rmax))
        indices = np.flatnonzero(inside & ~np.isfinite(mosaic))
        if not indices.size:
            continue
        rr, cc = rows[indices], cols[indices]
        r0, c0 = int(rr.min()), int(cc.min())
        window = Window(c0, r0, int(cc.max() - c0 + 1), int(rr.max() - r0 + 1))
        subgrid = window_transform(window, transform)

        def sample(key):
            return monitor.window(item["assets"][key], monitor.CRS, subgrid,
                                  int(window.height), int(window.width), key,
                                  overview_level=None if key == "scl" else 0)[rr-r0, cc-c0]

        try:
            clear = np.isin(sample("scl"), (4, 5))
            if not clear.any():
                continue
            red, nir = sample("red"), sample("nir")
        except (rasterio.errors.RasterioError, OSError) as error:
            print(f"{item['id']}: {type(error).__name__}", flush=True)
            continue
        valid = clear & (red >= 0) & (nir > 0) & (nir + red > .01)
        if valid.any():
            mosaic[indices[valid]] = (nir[valid] - red[valid]) / (nir[valid] + red[valid])
            used.append(item["id"])
    return mosaic, {"date": monitor.day(group[0]), "scene_ids": used} if used else None


def observe_phase(crop, transform, year, months, cache):
    height, width = crop.shape
    bounds = transform_bounds(monitor.CRS, "EPSG:4326", *array_bounds(height, width, transform))
    groups = candidate_groups(year, months, bounds)
    print(f"{year} {months}: {len(groups)} candidate dates", flush=True)
    if not groups:
        return np.full(crop.shape, np.nan, dtype="float32"), []
    rows, cols = np.where(crop)
    signature = json.dumps([year, months, list(transform), [[item['id'] for item in group] for group in groups]])
    fingerprint = hashlib.sha256(b"phase-v3" + signature.encode() + crop.tobytes()).hexdigest()
    path = cache / f"phase-{fingerprint}.npz"
    if path.is_file():
        with np.load(path, allow_pickle=False) as archived:
            median, dates = archived["median"], json.loads(archived["dates"].item())
        result = np.full(crop.shape, np.nan, dtype="float32")
        result[rows, cols] = median
        return result, dates
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda group: crop_observations(group, transform, rows, cols), groups))
    rasters = [values for values, record in results if record]
    dates = [record for _, record in results if record]
    if len(rasters) < MIN_DATES:
        return np.full(crop.shape, np.nan, dtype="float32"), dates
    values = np.stack(rasters)
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="All-NaN slice encountered")
        median = np.nanmedian(values, axis=0)
    median[np.isfinite(values).sum(axis=0) < MIN_DATES] = np.nan
    print(f"{months}: {np.isfinite(median).sum():,} cropland cells with clear observations", flush=True)
    result = np.full(crop.shape, np.nan, dtype="float32")
    result[rows, cols] = median
    if len(dates) == len(groups):
        temporary = path.with_suffix(f".{uuid.uuid4().hex}.npz")
        np.savez_compressed(temporary, median=median, dates=json.dumps(dates))
        temporary.replace(path)
    return result, dates


def publish(codes, transform, aoi, year, observations, reference_sources, output):
    bounds = array_bounds(*codes.shape, transform)
    projected, width, height = calculate_default_transform(monitor.CRS, "EPSG:3857", codes.shape[1], codes.shape[0], *bounds)
    preview = np.zeros((height, width), dtype="uint8")
    reproject(codes, preview, src_crs=monitor.CRS, src_transform=transform, dst_crs="EPSG:3857",
              dst_transform=projected, src_nodata=OUTSIDE, dst_nodata=OUTSIDE, resampling=Resampling.nearest)
    palette = np.array([[0, 0, 0, 0]] + [[*ImageColor.getrgb(item["color"]), 255] for item in CLASSES], dtype="uint8")
    fingerprint = hashlib.sha256(codes.tobytes() + repr(transform).encode()).hexdigest()[:12]
    name = f"{year}-{fingerprint}"
    output.mkdir(parents=True, exist_ok=True)
    Image.fromarray(palette[preview]).save(output / f"{name}.tmp", format="WEBP", lossless=True)
    (output / f"{name}.tmp").replace(output / f"{name}.webp")
    with rasterio.open(output / f"{name}.tif.tmp", "w", driver="GTiff", crs=monitor.CRS,
                       transform=transform, width=codes.shape[1], height=codes.shape[0], count=1,
                       dtype="uint8", nodata=OUTSIDE, compress="deflate", tiled=True) as raster:
        raster.write(codes, 1)
        raster.update_tags(season=str(year), classes=json.dumps(CLASSES), source="Sentinel-2 L2A; ESA WorldCover cropland")
    (output / f"{name}.tif.tmp").replace(output / f"{name}.tif")
    bounds_wgs84 = transform_bounds("EPSG:3857", "EPSG:4326", *array_bounds(height, width, projected))
    manifest = {
        "year": year, "checkedAt": datetime.now(timezone.utc).isoformat(), "season": f"April–September {year}",
        "label": "Crop activity · Bo‘stonliq", "bounds": bounds_wgs84, "districtBounds": aoi.bounds,
        "overlay": f"data/crop-activity/{name}.webp", "raster": f"data/crop-activity/{name}.tif",
        "classes": [{**item, "hectares": round(int((codes == item["code"]).sum()) * PIXEL_M ** 2 / 10000, 2)}
                    for item in CLASSES],
        "source": "Copernicus Sentinel-2 L2A via Earth Search", "sourceUrl": "https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a",
        "referenceUrl": "https://esa-worldcover.org/en/data-access", "referenceScenes": reference_sources,
        "observations": observations, "gridMeters": PIXEL_M, "minimumClearDatesPerPeriod": MIN_DATES,
        "minimumPeakNdvi": MIN_PEAK, "minimumSeasonalNdviRange": MIN_RANGE,
        "description": "Rule-based activity screen within ESA WorldCover 2021 cropland. Yellow indicates no qualifying seasonal NDVI signal. Land use and crop type require separate evidence.",
        "method": "Sentinel-2 red and near-infrared 20 m overviews supply NDVI medians for April–May, June–July and August–September on a 30 m grid. Each period requires two distinct clear dates (SCL vegetation or bare ground). A seasonal signal requires peak NDVI ≥ 0.45 and a range ≥ 0.18. Transparent areas are outside the reference cropland mask.",
    }
    temporary = output / "manifest.tmp"
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(output / "manifest.json")
    print(json.dumps({"season": manifest["season"], "classes": manifest["classes"]}, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int)
    parser.add_argument("--cache", type=Path, default=Path("run/crop-activity/cache"))
    parser.add_argument("--output", type=Path, default=DATA / "crop-activity")
    args = parser.parse_args()
    monitor.RASTER_CACHE = args.cache
    year = args.year or season_year(datetime.now(timezone.utc).date())
    aoi = shape(json.loads((DATA / "forest/bostanliq.geojson").read_text())["geometry"])
    crop, transform, sources = crop_grid(aoi)
    print(f"WorldCover cropland: {crop.sum():,} cells on a {PIXEL_M} m grid", flush=True)
    monitor.RASTER_CACHE = None
    with ThreadPoolExecutor(max_workers=len(SEASON)) as pool:
        phases = list(pool.map(lambda period: observe_phase(crop, transform, year, period, args.cache), SEASON))
    observations = [{"months": months, "dates": result[1]} for months, result in zip(SEASON, phases)]
    codes = classify(crop, np.stack([phase[0] for phase in phases]))
    if not np.any((codes == ACTIVE) | (codes == NO_SIGNAL)):
        raise RuntimeError("The selected season has no cropland cells with sufficient observations")
    publish(codes, transform, aoi, year, observations, sources, args.output)


if __name__ == "__main__":
    main()
