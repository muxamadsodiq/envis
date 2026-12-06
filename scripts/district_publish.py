"""Publish georeferenced Bo‘stonliq forest and NDVI loss with measured coverage.

Reads the calibrated Falakus district cache or district_collect.py output.
Run with the Falakus forest package available on PYTHONPATH.
"""

import argparse
from collections import defaultdict
from contextlib import ExitStack
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import uuid4

import joblib
import numpy as np
from PIL import Image
import rasterio
from rasterio.features import rasterize, shapes
from rasterio.transform import Affine, from_origin
from rasterio.warp import transform_geom
from rasterio.windows import Window
from shapely.geometry import mapping, shape
from shapely.ops import unary_union
from shapely.validation import make_valid
from threadpoolctl import threadpool_limits

from forest.analysis import detect, features, png
from forest.collect import CRS, blocks
from forest.webmap import project_frames

YEARS = tuple(range(2018, 2026))
BAND_NODATA = -32768
COVER_NODATA = 255
YEAR_NODATA = 65535
PIXEL_HA = .01
MIN_PATCH_PIXELS = 10
DISPLAY_FACTOR = 8
DISTRICT = "Bo‘stonliq"


def available(tile, year, roots, inside):
    best = None
    for root in roots:
        path = root / f"{tile}-{year}.npz"
        if not path.exists():
            continue
        with np.load(path) as composite:
            sources = json.loads(composite["sources"].item())
            if any(scene.get("collection") == "sentinel-2-l2a" and not scene.get("boa_calibration")
                   for scene in sources):
                continue
            if not np.array_equal(composite["inside"], inside):
                raise ValueError(f"{path} uses a different district mask")
            count = int(np.count_nonzero(inside & (composite["counts"] >= 2)))
        if best is None or count > best[0]:
            best = count, path, sources
    if best is None:
        return None
    count, path, sources = best
    if not count:
        return None, sources
    with np.load(path) as composite:
        values = composite["bands"].astype("float32")
        values[values == BAND_NODATA] = np.nan
        values[:, composite["counts"] < 2] = np.nan
    return values / 10000, sources


def extent(tiles):
    left = min(grid["transform"].c for _, _, grid, _ in tiles)
    top = max(grid["transform"].f for _, _, grid, _ in tiles)
    right = max(grid["transform"].c + 10 * grid["width"] for _, _, grid, _ in tiles)
    bottom = min(grid["transform"].f - 10 * grid["height"] for _, _, grid, _ in tiles)
    return dict(crs=CRS, transform=from_origin(left, top, 10, 10),
                width=round((right - left) / 10), height=round((top - bottom) / 10))


def writer(path, grid, dtype, nodata, description):
    dst = rasterio.open(path, "w", driver="GTiff", **grid, dtype=dtype, nodata=nodata, count=1,
                        tiled=True, compress="deflate", sparse_ok=True)
    dst.set_band_description(1, description)
    dst.update_tags(district=DISTRICT, area_unit="ha", data_source="Copernicus Sentinel-2 L2A",
                    native_grid_m="10", season="July–August", clear_day_minimum="2")
    return dst


def classify(model, data, good):
    cover = np.full(good.shape, COVER_NODATA, dtype="uint8")
    if good.any():
        cover[good] = model.predict(data[good]).astype("uint8")
    return cover


def render(output, grid, colors, covers, counts, district_pixels, source_counts):
    preview = dict(crs=CRS, transform=grid["transform"] * Affine.scale(DISPLAY_FACTOR),
                   width=colors.shape[-1], height=colors.shape[-2])
    frames = {}
    for i, year in enumerate(YEARS):
        if not counts[year]["usable_pixels"]:
            continue
        prefix = str(year)
        observed = covers[i] != COVER_NODATA
        bands = np.zeros((6, *observed.shape), dtype="float32")
        bands[[0, 4, 5]] = colors[i].astype("float32") / 10000
        image = f"{prefix}.png"
        png(output / image, bands, observed)
        forest_image = f"{prefix}-cover.png"
        rgba = np.zeros((*observed.shape, 4), dtype="uint8")
        rgba[covers[i] == 0] = (211, 194, 148, 255)
        rgba[covers[i] == 1] = (26, 109, 65, 255)
        Image.fromarray(rgba).save(output / forest_image)
        frames[prefix] = dict(image=image, forest_image=forest_image,
                              sources=list(source_counts[year].values()),
                              clear=counts[year]["usable_pixels"] / district_pixels)
    bounds = project_frames(output, frames, preview) if frames else None
    return [{"id": "bostanliq", "bounds": bounds, "frames": frames}] if frames else []


def vectorize(path):
    patches = []
    with rasterio.open(path) as src:
        raster = src.read(1)
        candidate = (raster >= YEARS[1]) & (raster <= YEARS[-1])
        for geometry, value in shapes(raster, mask=candidate, transform=src.transform, connectivity=4):
            pixels = round(shape(geometry).area / 100)
            if pixels >= MIN_PATCH_PIXELS:
                polygon = shape(geometry)
                if not polygon.is_valid:
                    polygon = make_valid(polygon)
                    if polygon.geom_type == "GeometryCollection":
                        polygon = unary_union([part for part in polygon.geoms if part.area > 0])
                    geometry = mapping(polygon)
                patches.append((geometry, int(value), pixels))
    patches.sort(key=lambda patch: (-patch[2], patch[1], shape(patch[0]).bounds))
    return patches


def publish_loss(output, raw, grid, patches):
    features = []
    for i, (geometry, year, pixels) in enumerate(patches, 1):
        features.append(dict(type="Feature", geometry=transform_geom(CRS, "EPSG:4326", geometry, precision=7),
                             properties={"id": f"BOS-{i:05}", "year": year, "area": round(pixels * PIXEL_HA, 2),
                                         "area_unit": "ha", "presumed_cause": "unknown", "district": DISTRICT,
                                         "temporal_evidence": "2025 endpoint" if year == 2025 else "persistent decline"}))
    # Rasterize retained connected patches once across grid seams. Unknown paired
    # observations remain no-data even where no patch was retained.
    if patches:
        dated = rasterize([(geometry, year) for geometry, year, _ in patches],
                          out_shape=(grid["height"], grid["width"]), transform=grid["transform"], dtype="uint16")
    else:
        dated = np.zeros((grid["height"], grid["width"]), dtype="uint16")
    with rasterio.open(raw) as src, ExitStack() as stack:
        loss_year = stack.enter_context(writer(output / "loss-year.tif", grid, "uint16", YEAR_NODATA, "First persistent candidate loss year"))
        loss_binary = stack.enter_context(writer(output / "ndvi-loss.tif", grid, "uint8", COVER_NODATA, "NDVI loss candidate 2018–2025"))
        for _, window in src.block_windows():
            row, col = window.toslices()
            observed = src.read(1, window=window) != YEAR_NODATA
            values = dated[row, col]
            if observed.any():
                loss_year.write(np.where(observed, values, YEAR_NODATA).astype("uint16"), 1, window=window)
                binary = np.where(observed, values != 0, COVER_NODATA).astype("uint8")
                loss_binary.write(binary, 1, window=window)
    (output / "loss.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": features},
                                                    ensure_ascii=False, separators=(",", ":")))
    return features


def publish(args):
    aoi = shape(json.loads(args.aoi.read_text()))
    tiles = list(blocks(aoi))
    district_pixels = sum(int(inside.sum()) for _, _, _, inside in tiles)
    grid = extent(tiles)
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    model_info = json.loads(args.model_manifest.read_text())["model"]
    model = joblib.load(args.model)
    counts = {year: dict(blocks_processed=0, blocks_saved=0, usable_pixels=0, forest_pixels=0) for year in YEARS}
    source_counts = defaultdict(dict)
    display_size = (grid["height"] // DISPLAY_FACTOR, grid["width"] // DISPLAY_FACTOR)
    colors = np.zeros((len(YEARS), 3, *display_size), dtype="int16")
    covers = np.full((len(YEARS), *display_size), COVER_NODATA, dtype="uint8")
    comparable_pixels = baseline_forest_comparable = all_year_pixels = 0
    paired_regions = []
    raw = output / f".{uuid4().hex}-loss.tif"
    with ExitStack() as stack:
        stack.enter_context(threadpool_limits(limits=2))
        baseline, latest = [stack.enter_context(writer(output / f"forest-{year}.tif", grid, "uint8", COVER_NODATA,
                                                       f"Estimated forest cover {year}")) for year in (2018, 2025)]
        loss = stack.enter_context(writer(raw, grid, "uint16", YEAR_NODATA, "Candidate loss before area filtering"))
        for key, region, block, inside in tiles:
            x, y = block["transform"].c, block["transform"].f
            col, row = map(round, (~grid["transform"]) * (x, y))
            window = Window(col, row, block["width"], block["height"])
            ndvi = np.full((len(YEARS), *inside.shape), np.nan, dtype="float32")
            endpoint = np.full((2, *inside.shape), COVER_NODATA, dtype="uint8")
            preview_rows = slice(row // DISPLAY_FACTOR, (row + block["height"]) // DISPLAY_FACTOR)
            preview_cols = slice(col // DISPLAY_FACTOR, (col + block["width"]) // DISPLAY_FACTOR)
            for i, year in enumerate(YEARS):
                item = available(key, year, args.cache, inside)
                if item is None:
                    continue
                bands, sources = item
                counts[year]["blocks_processed"] += 1
                if bands is None:
                    continue
                data = features(bands)
                good = inside & np.isfinite(data).all(axis=-1)
                if not good.any():
                    continue
                cover = classify(model, data, good)
                counts[year]["blocks_saved"] += 1
                counts[year]["usable_pixels"] += int(good.sum())
                counts[year]["forest_pixels"] += int((cover == 1).sum())
                ndvi[i, good] = data[..., 6][good]
                if year in (2018, 2025):
                    position = int(year == 2025)
                    endpoint[position] = cover
                    (baseline, latest)[position].write(cover, 1, window=window)
                center = DISPLAY_FACTOR // 2
                display = np.s_[center::DISPLAY_FACTOR, center::DISPLAY_FACTOR]
                colors[i, :, preview_rows, preview_cols] = np.nan_to_num(bands[[0, 4, 5]][:, *display] * 10000).astype("int16")
                covers[i, preview_rows, preview_cols] = cover[display]
                for scene in sources:
                    provenance = source_counts[year].setdefault(scene["id"], {**scene, "clear_pixels": 0})
                    provenance["clear_pixels"] += scene.get("clear_pixels", 0)
            comparable = (endpoint != COVER_NODATA).all(axis=0)
            if comparable.any():
                paired_regions.append(region)
                comparable_pixels += int(comparable.sum())
                baseline_forest_comparable += int((comparable & (endpoint[0] == 1)).sum())
                all_year_pixels += int(np.isfinite(ndvi).all(axis=0).sum())
                _, dated = detect(ndvi, endpoint[0] == 1, np.asarray(YEARS))
                dated[~comparable] = YEAR_NODATA
                loss.write(dated, 1, window=window)
    patches = vectorize(raw)
    published = publish_loss(output, raw, grid, patches)
    raw.unlink()
    preview_tiles = render(output, grid, colors, covers, counts, district_pixels, source_counts)
    stats = []
    for year in YEARS[1:]:
        same_year = [item["properties"] for item in published if item["properties"]["year"] == year]
        stats.append(dict(year=year, district=DISTRICT, patches=len(same_year),
                          area_ha=round(sum(item["area"] for item in same_year), 2)))
    with (output / "annual.csv").open("w", newline="") as stream:
        csv_data = csv.DictWriter(stream, fieldnames=list(stats[0]))
        csv_data.writeheader()
        csv_data.writerows(stats)
    coverage = {year: {**values, "usable_ha": round(values["usable_pixels"] * PIXEL_HA, 2),
                       "forest_ha_in_observed_area": round(values["forest_pixels"] * PIXEL_HA, 2),
                       "coverage_pct": round(100 * values["usable_pixels"] / district_pixels, 3),
                       "grid_cells": len(tiles)} for year, values in counts.items()}
    complete = all(v["blocks_processed"] == len(tiles) for v in counts.values())
    manifest = dict(mode="district" if complete else "district_partial", title=DISTRICT,
                    aoi=aoi.__geo_interface__,
                    analysis_aoi=unary_union(paired_regions).intersection(aoi).__geo_interface__ if paired_regions else None,
                    analysis_aoi_kind="Paired observation grid-cell footprint",
                    years=list(YEARS), status="complete" if complete else "partial",
                    generated_at=datetime.now(timezone.utc).isoformat(),
                    tiles=preview_tiles, statistics=stats,
                    model={**model_info, "fit_scope": args.model_scope,
                           "report_scope": "Original fit's spatial holdout against ESA WorldCover"},
                    area_ha=round(comparable_pixels * PIXEL_HA, 2),
                    district_area_ha=round(district_pixels * PIXEL_HA, 2), grid_cells=len(tiles),
                    usable_pct_by_year={year: value["coverage_pct"] for year, value in coverage.items()},
                    coverage_by_year=coverage,
                    missing_summers=[year for year in YEARS if not counts[year]["usable_pixels"]],
                    paired_2018_2025_ha=round(comparable_pixels * PIXEL_HA, 2),
                    paired_2018_2025_pct=round(100 * comparable_pixels / district_pixels, 3),
                    paired_2018_2025_baseline_forest_ha=round(baseline_forest_comparable * PIXEL_HA, 2),
                    all_years_observed_pct=round(100 * all_year_pixels / district_pixels, 3),
                    forest_raster="forest-2018.tif", forest_raster_latest="forest-2025.tif",
                    forest_raster_classes={"0": "Other observed cover", "1": "Estimated forest", "255": "No data"},
                    loss_raster="ndvi-loss.tif", loss_year_raster="loss-year.tif", loss_geojson="loss.geojson",
                    manual={"status": "pending", "reviewed": 0, "minimum": 50},
                    ndvi_drop=.18, min_area_ha=.10, pixel_size_m=10, clear_observation_minimum=2,
                    loss_scope="NDVI loss candidates in observed 2018 forest and comparable 2025 area",
                    loss_year_method="First persistent summer with available observations; 2025 endpoint may be unconfirmed",
                    season="July–August",
                    source="Copernicus Sentinel-2 Level-2A, with transport provenance recorded for each scene",
                    quality_mask="SCL classes 4–7 and all six spectral bands valid",
                    mosaic_method="Median surface reflectance of selected distinct clear dates",
                    ndvi_method="(NIR − red) / (NIR + red) from median surface reflectance")
    reference_path = args.reference or output / "worldcover-2021.json"
    if reference_path.is_file():
        reference = json.loads(reference_path.read_text())
        raster = reference_path.parent / reference["raster"]
        if raster.parent.resolve() != output.resolve():
            shutil.copy2(raster, output / raster.name)
            shutil.copy2(reference_path, output / reference_path.name)
        if (output / raster.name).is_file():
            manifest["forest_reference"] = reference
    tmp = output / ".manifest.json.tmp"
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(output / "manifest.json")
    print(f"{manifest['status']}: {comparable_pixels * PIXEL_HA:.2f} comparable ha, "
          f"{len(published)} loss candidates, {manifest['paired_2018_2025_pct']}% district coverage", flush=True)
    print(json.dumps(manifest["usable_pct_by_year"]), flush=True)



def optionally_enrich(snapshot):
    script_directory = Path(__file__).resolve().parent
    script = script_directory / "district_gis.py"
    project = script_directory.parents[1] if script_directory.parent.name == "worker" else script_directory.parent
    context = project / "web" / "data" / "forest" / "context"
    prerequisites = (script, context / "terrain-30m.tif", context / "terrain.json", context / "roads.geojson",
                     context / "protected-areas.geojson", context / "osm-provenance.json")
    if not all(path.is_file() for path in prerequisites):
        return
    try:
        subprocess.run([sys.executable, str(script), "--snapshot", str(snapshot), "--context", str(context)],
                       check=True, stdin=subprocess.DEVNULL, timeout=90)
    except (OSError, subprocess.SubprocessError) as error:
        print(f"Optional GIS context unavailable for this snapshot. {error}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aoi", type=Path, required=True, help="Bo‘stonliq geometry JSON from forest.collect")
    parser.add_argument("--cache", type=Path, required=True, action="append", help="Repeat for a second scene cache")
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--model-manifest", type=Path, required=True)
    parser.add_argument("--model-scope", default="Chimgan–Chorvoq pilot, 2021")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--reference", type=Path, help="Verified district WorldCover JSON and adjacent GeoTIFF")
    args = parser.parse_args()
    publish(args)
    optionally_enrich(args.output)


if __name__ == "__main__":
    main()
