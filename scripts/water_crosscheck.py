"""Measure July–August 2018 surface water in published NDVI-loss candidates."""

import argparse
from collections import defaultdict
from contextlib import ExitStack
from hashlib import sha256
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image
import rasterio
from rasterio.enums import Resampling
from rasterio.features import bounds, geometry_mask
from rasterio.io import MemoryFile
from rasterio.merge import merge
from rasterio.transform import array_bounds, from_origin
from rasterio.vrt import WarpedVRT
from rasterio.warp import reproject, transform_bounds, transform_geom
from rasterio.windows import Window, from_bounds, transform as window_transform


MONTHS = ("2018-07", "2018-08")
DATASET = "JRC Global Surface Water Monthly History"
EDITION = "VER5-0"
ATTRIBUTION = "Source: EC JRC/Google"
PRIMARY_URL = "https://global-surface-water.appspot.com/download"
CLASS_URL = "https://developers.google.com/earth-engine/datasets/catalog/JRC_GSW1_4_MonthlyHistory"
CITATION_URL = "https://doi.org/10.1038/nature20584"
MIRROR_URL = "https://source.coop/epoch/jrc-global-surface-water-monthly"
MIRROR_BASE = "https://data.source.coop/epoch/jrc-global-surface-water-monthly/tiles/2018"
PRIMARY_BASE = f"https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GSWE/MonthlyHistory/{EDITION}/tiles/2018"
RASTER_NAME = "water-overlap-2018.tif"
AUDIT_NAME = "water-crosscheck.json"
FOREST_NAME = "forest-2018-water-screened.tif"
PREVIEW_NAME = "forest-2018-water-screened.webp"
RATIONAL_THRESHOLD = (9, 10)


def both_months(july, august):
    """Use 0 for incomplete coverage, 1 for other observed pairs, 2 for water twice."""
    if july.shape != august.shape:
        raise ValueError("MonthlyHistory rasters must be sampled on the same grid")
    if np.any(july > 2) or np.any(august > 2) or np.any(july < 0) or np.any(august < 0):
        raise ValueError("Unexpected MonthlyHistory class")
    jointly_observed = (july != 0) & (august != 0)
    return jointly_observed.astype("uint8") + ((july == 2) & (august == 2))


def source_urls(month, base=MIRROR_BASE):
    archive_month = month.replace("-", "_")
    return [f"{base}/{archive_month}/{archive_month}-0000120000-{column}.tif"
            for column in ("0000960000", "0001000000")]


def open_month(stack, month, aoi_bounds, grid):
    # A margin of four native pixels avoids edge artifacts in the UTM warp.
    west, south, east, north = aoi_bounds
    with ExitStack() as remote:
        tiles = [remote.enter_context(rasterio.open(url)) for url in source_urls(month)]
        for tile in tiles:
            if tile.crs.to_epsg() != 4326 or tile.res != (0.00025, 0.00025) or tile.dtypes[0] != "uint8":
                raise ValueError(f"Unexpected {month} MonthlyHistory source raster metadata")
        data, transform = merge(tiles, bounds=(west - .001, south - .001, east + .001, north + .001),
                                nodata=0, target_aligned_pixels=True)
    if np.any(data > 2):
        raise ValueError("Unexpected MonthlyHistory class")
    memory = stack.enter_context(MemoryFile())
    with memory.open(driver="GTiff", count=1, dtype="uint8", nodata=0, crs="EPSG:4326", transform=transform,
                     height=data.shape[1], width=data.shape[2]) as native:
        native.write(data)
    source = stack.enter_context(memory.open())
    return stack.enter_context(WarpedVRT(source, **grid, src_nodata=0, nodata=0,
                                        resampling=Resampling.nearest))


def extract_water(aoi, grid, destination, generation, cache_key):
    projected_aoi = transform_geom("EPSG:4326", grid["crs"], aoi)
    water = np.zeros((grid["height"], grid["width"]), dtype="uint8")
    monthly_counts = {month: np.zeros(3, dtype="int64") for month in MONTHS}
    district_pixels = 0
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="50",
                      GDAL_HTTP_MAX_RETRY="2", GDAL_CACHEMAX=96 * 1024 * 1024), ExitStack() as stack:
        native = [open_month(stack, month, bounds(aoi), grid) for month in MONTHS]
        output = stack.enter_context(rasterio.open(destination, "w", driver="GTiff", **grid, count=1,
                                                   dtype="uint8", nodata=0, compress="deflate", tiled=True,
                                                   blockxsize=512, blockysize=512, sparse_ok=True))
        output.set_band_description(1, "JRC Monthly History: July and August 2018 surface water")
        output.update_tags(source=DATASET, edition=EDITION, attribution=ATTRIBUTION, reference=PRIMARY_URL,
                           months=",".join(MONTHS), native_resolution="0.00025 degrees (nominal 30 m)",
                           resampling="nearest neighbor", generated_from=generation, reference_cache_key=cache_key,
                           classes="0 unobserved in at least one month; 1 both observed, not water in both; 2 water in both")
        for _, window in output.block_windows():
            rows, cols = window.toslices()
            inside = geometry_mask([projected_aoi], (int(window.height), int(window.width)),
                                   window_transform(window, grid["transform"]), invert=True)
            if not inside.any():
                continue
            district_pixels += int(inside.sum())
            readings = [source.read(1, window=window) for source in native]
            for month, labels in zip(MONTHS, readings):
                monthly_counts[month] += np.bincount(labels[inside], minlength=3)
            classified = both_months(*readings)
            classified[~inside] = 0
            water[rows, cols] = classified
            output.write(classified, 1, window=window)
    return water, district_pixels, {month: dict(zip(("unobserved", "not_water", "water"), map(int, values)))
                                    for month, values in monthly_counts.items()}


def reuse_water(output, destination, cache_key, generation):
    # The reference only depends on the district/grid and the named source tiles.
    # Audits against a newer candidate export can therefore use the same water.
    try:
        previous = json.loads((output / AUDIT_NAME).read_text())
        if previous.get("reference_cache_key") != cache_key:
            return None
        cached = (output / RASTER_NAME).read_bytes()
        if previous.get("water_raster_sha256") != sha256(cached).hexdigest():
            return None
        district = previous["district_reference"]
        destination.write_bytes(cached)
        with rasterio.open(destination, "r+") as source:
            if source.tags().get("reference_cache_key") != cache_key:
                return None
            source.update_tags(generated_from=generation, edition=EDITION)
            return source.read(1), district["district_grid_pixels"], district["monthly_grid_pixels"]
    except (OSError, ValueError, KeyError):
        return None


def screen_baseline(original, water):
    return np.where((original == 1) & (water == 2), np.uint8(0), original)


def baseline_export(source_path, destination, water, grid, generation, cache_key):
    tree_pixels = screened_pixels = 0
    with rasterio.open(source_path) as source:
        if (source.shape != water.shape or source.crs != grid["crs"] or source.transform != grid["transform"]
                or source.count != 1 or source.dtypes[0] != "uint8" or source.nodata != 255):
            raise ValueError("The 2018 forest raster does not match the original loss grid and expected classes")
        profile = source.profile.copy()
        profile.update(compress="deflate", sparse_ok=True)
        with rasterio.open(destination, "w", **profile) as screened:
            screened.update_tags(**source.tags())
            screened.update_tags(water_reference=DATASET, attribution=ATTRIBUTION, months=",".join(MONTHS),
                                 generated_from=generation, reference_cache_key=cache_key)
            screened.set_band_description(1, "2018 model forest estimate screened for water in both baseline months")
            for _, window in source.block_windows(1):
                raw = source.read(1, window=window)
                if np.any((raw > 1) & (raw != 255)):
                    raise ValueError("Unexpected class in the 2018 forest raster")
                cleaned = screen_baseline(raw, water[window.toslices()])
                tree_pixels += int(np.count_nonzero(raw == 1))
                screened_pixels += int(np.count_nonzero(cleaned == 1))
                if np.any(cleaned != 255):
                    screened.write(cleaned, 1, window=window)
    reduction = tree_pixels - screened_pixels
    return dict(raw_forest_pixels=tree_pixels, screened_forest_pixels=screened_pixels, reduction_pixels=reduction,
                raw_forest_area_ha=round(tree_pixels * .01, 2), screened_forest_area_ha=round(screened_pixels * .01, 2),
                reduction_ha=round(reduction * .01, 2))


def preview_export(source_path, destination, aoi):
    web_crs = "EPSG:3857"
    west, south, east, north = transform_bounds("EPSG:4326", web_crs, *bounds(aoi))
    resolution = max(east - west, north - south) / 1600
    width, height = math.ceil((east - west) / resolution), math.ceil((north - south) / resolution)
    transform = from_origin(west, north, resolution, resolution)
    preview = np.full((height, width), 255, dtype="uint8")
    with rasterio.open(source_path) as source:
        reproject(rasterio.band(source, 1), preview, dst_crs=web_crs, dst_transform=transform,
                  src_nodata=255, dst_nodata=255, resampling=Resampling.nearest)
    district = transform_geom("EPSG:4326", web_crs, aoi)
    inside = geometry_mask([district], preview.shape, transform, invert=True)
    rgba = np.zeros((height, width, 4), dtype="uint8")
    rgba[inside & (preview == 1)] = (26, 109, 65, 255)
    rgba[inside & (preview == 0)] = (211, 194, 148, 255)
    Image.fromarray(rgba).save(destination, format="WEBP", lossless=True)
    return list(transform_bounds(web_crs, "EPSG:4326", *array_bounds(height, width, transform)))


def empty_counts():
    return dict(candidate_count=0, candidate_pixels=0, candidate_area_ha=0.0,
                both_months_observed_pixels=0, unknown_pixels=0, both_months_water_pixels=0,
                intersecting_candidate_count=0, intersecting_candidate_area_ha=0.0,
                screened_candidate_count=0, screened_candidate_area_ha=0.0, screened_overlap_pixels=0)


def measure_candidates(water, transform, grid_crs, features, feature_crs="EPSG:4326"):
    pixel_ha = abs(transform.determinant) / 10_000
    total, by_year, intersecting = empty_counts(), defaultdict(empty_counts), {}
    ids = set()
    for feature in features:
        properties = feature["properties"]
        patch_id = properties["id"]
        if patch_id in ids:
            raise ValueError(f"Duplicate candidate ID {patch_id}")
        ids.add(patch_id)
        geometry = transform_geom(feature_crs, grid_crs, feature["geometry"])
        extent = from_bounds(*bounds(geometry), transform)
        left = max(0, math.floor(extent.col_off))
        top = max(0, math.floor(extent.row_off))
        right = min(water.shape[1], math.ceil(extent.col_off + extent.width))
        bottom = min(water.shape[0], math.ceil(extent.row_off + extent.height))
        if right <= left or bottom <= top:
            raise ValueError(f"Candidate {patch_id} outside the loss raster grid")
        window = Window(left, top, right - left, bottom - top)
        cropped = water[window.toslices()]
        inside = geometry_mask([geometry], cropped.shape, window_transform(window, transform), invert=True)
        unknown, other, overlap = map(int, np.bincount(cropped[inside], minlength=3))
        pixels = unknown + other + overlap
        if pixels == 0:
            raise ValueError(f"Candidate {patch_id} had no cells at the model's native grid resolution")
        year, area_ha = int(properties["year"]), float(properties["area"])
        observed = other + overlap
        screened = overlap * RATIONAL_THRESHOLD[1] >= pixels * RATIONAL_THRESHOLD[0]
        for group in (total, by_year[str(year)]):
            group["candidate_count"] += 1
            group["candidate_pixels"] += pixels
            group["candidate_area_ha"] += area_ha
            group["both_months_observed_pixels"] += observed
            group["unknown_pixels"] += unknown
            group["both_months_water_pixels"] += overlap
            if overlap:
                group["intersecting_candidate_count"] += 1
                group["intersecting_candidate_area_ha"] += area_ha
            if screened:
                group["screened_candidate_count"] += 1
                group["screened_candidate_area_ha"] += area_ha
                group["screened_overlap_pixels"] += overlap
        if overlap:
            intersecting[patch_id] = dict(year=year, candidate_area_ha=area_ha, candidate_pixels=pixels,
                                          both_months_observed_pixels=observed, unknown_pixels=unknown,
                                          both_months_water_pixels=overlap, both_months_water_ha=round(overlap * pixel_ha, 4),
                                          both_months_water_fraction_of_candidate=overlap / pixels,
                                          both_months_water_fraction_of_observed=overlap / observed,
                                          screened=screened)
    for group in (total, *by_year.values()):
        group["both_months_water_ha"] = round(group["both_months_water_pixels"] * pixel_ha, 4)
        group["screened_overlap_ha"] = round(group["screened_overlap_pixels"] * pixel_ha, 4)
        for field in ("candidate_area_ha", "intersecting_candidate_area_ha", "screened_candidate_area_ha"):
            group[field] = round(group[field], 4)
    return total, dict(sorted(by_year.items())), intersecting


def audit(snapshot, output):
    manifest_path = snapshot / "manifest.json"
    raw_manifest = manifest_path.read_bytes()
    manifest = json.loads(raw_manifest)
    candidate_path = snapshot / manifest["loss_geojson"]
    raw_candidates = candidate_path.read_bytes()
    features = json.loads(raw_candidates)["features"]
    raster_path = snapshot / manifest["loss_year_raster"]
    baseline_path = snapshot / manifest["forest_raster"]
    baseline_hash = sha256(baseline_path.read_bytes()).hexdigest()
    with rasterio.open(raster_path) as original:
        grid = dict(crs=original.crs, transform=original.transform, height=original.height, width=original.width)
    generation = manifest["generated_at"]
    affine = grid["transform"]
    if grid["crs"].to_epsg() != 32642 or (affine.a, affine.b, affine.d, affine.e) != (10, 0, 0, -10):
        raise ValueError("Expected the north-up, 10 m UTM 42N district loss raster")
    grid_key = (grid["crs"].to_string(), list(affine)[:6], grid["width"], grid["height"])
    source_key = [source_urls(month) for month in MONTHS]
    reference_key = sha256(json.dumps((manifest["aoi"], grid_key, source_key),
                                      sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".water-crosscheck-", dir=output) as work:
        temporary = Path(work)
        water_path = temporary / RASTER_NAME
        cached = reuse_water(output, water_path, reference_key, generation)
        if cached is None:
            cached = extract_water(manifest["aoi"], grid, water_path, generation, reference_key)
        else:
            print("Reused the district's verified two-month water raster", flush=True)
        water, district_pixels, monthly_counts = cached
        totals, years, patches = measure_candidates(water, grid["transform"], grid["crs"], features)
        forest = baseline_export(baseline_path, temporary / FOREST_NAME, water, grid, generation, reference_key)
        preview_bounds = preview_export(temporary / FOREST_NAME, temporary / PREVIEW_NAME, manifest["aoi"])
        forest.update(raster=FOREST_NAME, raster_sha256=sha256((temporary / FOREST_NAME).read_bytes()).hexdigest(),
                      source_raster=manifest["forest_raster"], source_raster_sha256=baseline_hash, preview=PREVIEW_NAME,
                      preview_sha256=sha256((temporary / PREVIEW_NAME).read_bytes()).hexdigest(), bounds=preview_bounds,
                      method="Class 1 becomes non-forest when both baseline months show water. Original non-forest and unobserved classes remain unchanged.")
        district_water = int(np.count_nonzero(water == 2))
        district_observed = int(np.count_nonzero(water))
        result = dict(
            schema_version=1, generated_from=generation, loss_geojson_sha256=sha256(raw_candidates).hexdigest(),
            loss_geojson=manifest["loss_geojson"], raster=RASTER_NAME,
            reference_cache_key=reference_key, water_raster_sha256=sha256(water_path.read_bytes()).hexdigest(),
            reference=dict(dataset=DATASET, edition=EDITION, attribution=ATTRIBUTION, official_url=PRIMARY_URL,
                           citation_url=CITATION_URL, class_url=CLASS_URL, mirror_url=MIRROR_URL,
                           months=list(MONTHS), native_resolution_degrees=0.00025,
                           native_resolution_nominal_m=30, classification_codes={"0": "Unobserved", "1": "Not water", "2": "Water"},
                           sources={month: source_urls(month) for month in MONTHS},
                           official_sources={month: source_urls(month, PRIMARY_BASE) for month in MONTHS}),
            grid=dict(crs=grid["crs"].to_string(), resolution_m=10, width=grid["width"], height=grid["height"],
                      affine=list(affine)[:6], resampling="nearest neighbor",
                      candidate_sampling="Centers of 10 m model cells inside each candidate polygon"),
            method=dict(screened_min_fraction=RATIONAL_THRESHOLD[0] / RATIONAL_THRESHOLD[1],
                        screened_denominator="All 10 m cell centers in the candidate, including any unobserved in either month",
                        limitations="Independent two-month water reference at nominal 30 m, resampled to align with the model. Mixed shore pixels and unobserved months remain uncertain. This audit does not estimate model accuracy or verify forest loss."),
            district_reference=dict(district_grid_pixels=district_pixels, monthly_grid_pixels=monthly_counts,
                                    both_months_observed_pixels=district_observed,
                                    both_months_water_pixels=district_water,
                                    both_months_water_ha=round(district_water * .01, 4)),
            totals=totals, by_year=years, patches=patches, baseline_forest_screen=forest,
        )
        (temporary / AUDIT_NAME).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        if (raw_manifest != manifest_path.read_bytes() or raw_candidates != candidate_path.read_bytes()
                or baseline_hash != sha256(baseline_path.read_bytes()).hexdigest()):
            raise RuntimeError("District snapshot changed during the water audit; rerun against the new snapshot")
        for name in (RASTER_NAME, FOREST_NAME, PREVIEW_NAME, AUDIT_NAME):
            (temporary / name).replace(output / name)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.snapshot, args.output)
    print(json.dumps(result["totals"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
