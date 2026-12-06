"""Derive Bo‘stonliq slope and aspect on a 30 m grid from Copernicus GLO-30."""
import argparse
import json
from math import ceil, floor
from pathlib import Path

import numpy as np
from PIL import Image
import rasterio
from rasterio.features import geometry_mask
from rasterio.transform import array_bounds, from_bounds, from_origin
from rasterio.warp import reproject, Resampling, transform_bounds, transform_geom
from shapely.geometry import box, shape


CRS = "EPSG:32642"
SIZE = 30
SLOPE_LIMITS = [10, 20, 35, 50]
SLOPE_COLORS = ["#e8e5b9", "#c7cc85", "#a7a657", "#a87952", "#794538"]
ASPECT_COLORS = ["#2166ac", "#5298b9", "#69b894", "#b1c67c",
                 "#e8c272", "#db965f", "#b67182", "#805895"]


def slopes_and_aspects(values):
    south, east = np.gradient(values, SIZE)
    slope = np.degrees(np.arctan(np.hypot(south, east)))
    aspect = (np.degrees(np.arctan2(-east, south)) + 360) % 360
    aspect[slope < 0.1] = np.nan
    return slope, aspect


def write_overlay(values, colors, target, west_south_east_north, output):
    mercator_bounds = transform_bounds(CRS, "EPSG:3857", *west_south_east_north)
    native_height, native_width = values.shape
    ratio = min(1, 1600 / max(native_height, native_width))
    height, width = round(native_height * ratio), round(native_width * ratio)
    codes = np.full((height, width), 255, dtype="uint8")
    reproject(values, codes, src_crs=CRS, src_transform=target,
              dst_crs="EPSG:3857", dst_transform=from_bounds(*mercator_bounds, width, height),
              src_nodata=255, dst_nodata=255)
    rgba = np.zeros((height, width, 4), dtype="uint8")
    for index, color in enumerate(colors):
        rgb = [int(color[start:start + 2], 16) for start in (1, 3, 5)]
        rgba[codes == index] = [*rgb, 220]
    Image.fromarray(rgba).save(output, lossless=True)
    return transform_bounds("EPSG:3857", "EPSG:4326", *mercator_bounds)


def run(boundary, output):
    geometry = json.loads(boundary.read_text())["aoi"]
    district = shape(geometry)
    projected = transform_geom("EPSG:4326", CRS, geometry)
    west, south, east, north = shape(projected).bounds
    left, top = floor(west / SIZE) * SIZE - SIZE, ceil(north / SIZE) * SIZE + SIZE
    width, height = ceil((east - left) / SIZE) + 1, ceil((top - south) / SIZE) + 1
    transform = from_origin(left, top, SIZE, SIZE)
    inside = geometry_mask([projected], (height, width), transform, invert=True)
    elevation = np.full(inside.shape, np.nan, dtype="float32")
    w, s, e, n = district.bounds
    margin = district.buffer(0.002)
    sources = []
    options = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="30",
                   GDAL_HTTP_MAX_RETRY="2", CPL_VSIL_CURL_USE_HEAD="NO")
    with rasterio.Env(**options):
        for latitude in range(floor(s), ceil(n)):
            for longitude in range(floor(w), ceil(e)):
                if not margin.intersects(box(longitude, latitude, longitude + 1, latitude + 1)):
                    continue
                name = f"Copernicus_DSM_COG_10_N{latitude:02}_00_E{longitude:03}_00_DEM"
                url = f"https://copernicus-dem-30m.s3.eu-central-1.amazonaws.com/{name}/{name}.tif"
                with rasterio.open(url) as dataset:
                    reproject(rasterio.band(dataset, 1), elevation, dst_crs=CRS,
                              dst_transform=transform, dst_nodata=np.nan, init_dest_nodata=False,
                              resampling=Resampling.bilinear)
                sources.append(url)
                print(name, flush=True)
    slope, aspect = slopes_and_aspects(elevation)
    valid = inside & np.isfinite(slope)
    if not valid.any():
        raise ValueError("No valid district slope pixels")
    output.mkdir(parents=True, exist_ok=True)
    raster = output / "terrain-30m.tif"
    with rasterio.open(raster, "w", driver="GTiff", width=width, height=height, count=3,
                       dtype="float32", crs=CRS, transform=transform, nodata=-9999,
                       tiled=True, compress="deflate", predictor=3) as dataset:
        for index, (name, values) in enumerate(
            zip(("Elevation (m)", "Slope (degrees)", "Aspect (degrees clockwise from north)"),
                (elevation, slope, aspect)), 1
        ):
            dataset.write(np.where(inside & np.isfinite(values), values, -9999), index)
            dataset.set_band_description(index, name)
    bounds = array_bounds(height, width, transform)
    slope_classes = np.where(valid, np.digitize(slope, SLOPE_LIMITS), 255).astype("uint8")
    aspect_classes = np.full(inside.shape, 255, dtype="uint8")
    is_directional = valid & np.isfinite(aspect)
    aspect_classes[is_directional] = ((aspect[is_directional] + 22.5) // 45) % 8
    layers = {}
    for key, classes, labels, colors in (
        ("slope", slope_classes, ["<10°", "10–20°", "20–35°", "35–50°", "≥50°"], SLOPE_COLORS),
        ("aspect", aspect_classes, ["N", "NE", "E", "SE", "S", "SW", "W", "NW"], ASPECT_COLORS),
    ):
        path = output / f"{key}.webp"
        corners = write_overlay(classes, colors, transform, bounds, path)
        layers[key] = dict(bounds=corners, overlay=f"data/forest/context/{path.name}",
                           classes=[dict(label=label, color=color) for label, color in zip(labels, colors)])
    result = dict(
        source="Copernicus DEM GLO-30 Public",
        sourceUrl="https://registry.opendata.aws/copernicus-dem/",
        attribution="© DLR 2010–2014 and © Airbus Defence and Space 2014–2018, provided by the European Union and ESA.",
        coveragePct=round(100 * valid.sum() / inside.sum(), 3),
        medianSlope=round(float(np.median(slope[valid])), 1),
        steepPct=round(100 * np.count_nonzero(valid & (slope >= 35)) / valid.sum(), 2),
        raster="data/forest/context/terrain-30m.tif",
        method="Elevation is bilinearly reprojected to a 30 m UTM grid. Centered elevation gradients give slope and downhill aspect. Aspect is undefined on flat cells.",
        layers=layers, tiles=sources,
    )
    (output / "terrain.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"{len(sources)} source tiles, {result['coveragePct']}% usable slope coverage")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district", type=Path, default=Path("web/data/forest/district/manifest.json"))
    parser.add_argument("--output", type=Path, default=Path("web/data/forest/context"))
    args = parser.parse_args()
    run(args.district, args.output)
