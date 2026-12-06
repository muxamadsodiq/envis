#!/usr/bin/env python3
"""Build Uzbekistan crop-zone maps from the FAO/IIASA GAEZ v5 public rasters."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from fcntl import LOCK_EX, flock
import json
from math import ceil, floor
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

import numpy as np
from PIL import Image
import rasterio
from rasterio.features import bounds, geometry_mask
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds as affine_from_bounds
from rasterio.warp import Resampling, reproject, transform_bounds, transform_geom
from rasterio.windows import Window, bounds as window_bounds, from_bounds


BUCKET = "https://storage.googleapis.com/fao-gismgr-gaez-v5-data/DATA/GAEZ-V5"
LEGEND = f"{BUCKET}/STYLE/GAEZ-V5.SIX.json"
PROJECT = "https://www.fao.org/gaez/en"
METHOD = "https://github.com/un-fao/gaezv5/wiki/07.-Module-V-(Integration-of-climatic-and-edaphic-evaluation)"
CROP_CATALOG = f"{BUCKET}/DIMENSION/GAEZ-V5.CROP-RES05.csv"
YIELD_METHOD = "https://github.com/un-fao/gaezv5/wiki/04.-Module-II-(Biomass-and-yield-calculation)"
SELECTION_SOURCES = [
    "https://siat.stat.uz/data/?lang=en",
    "https://nsdg.stat.uz/publication/2025/en.pdf",
    "https://stat.uz/en/press-center/news-of-committee/64456-zbekistonda-33-ming-tonnadan-zijod-n-khat-etishtirilgan-4",
    "https://siat.stat.uz/data/351/?lang=en",
    "https://stat.uz/en/press-center/news-of-committee/66639-zbekiston-khorizhga-2-1-mlrd-dollarlik-meva-sabzavotlar-eksport-ilgan-5",
]
PERIOD = "2001–2020"
NODATA = -9999
CROPS = {
    "wheat": ("WHE", "Wheat", "GAEZ wheat types combined."),
    "sorghum": ("SRG", "Grain sorghum", "GAEZ grain sorghum."),
    "cotton": ("COT", "Cotton", "Attainable output is expressed as cotton lint."),
    "maize": ("MZE", "Grain maize", "GAEZ grain maize."),
    "potato": ("WPO", "Potato", "GAEZ white potato. Attainable output is expressed as dry matter."),
    "barley": ("BRL", "Barley", "GAEZ barley types combined."),
    "alfalfa": ("ALF", "Alfalfa", "Perennial forage. Attainable output is expressed as dry matter."),
    "chickpea": ("CHK", "Chickpea", "GAEZ chickpea."),
    "sunflower": ("SFL", "Sunflower", "GAEZ sunflower."),
    "rice": ("RCW", "Wetland rice", "GAEZ wetland rice."),
    "soybean": ("SOY", "Soybean", "GAEZ soybean."),
    "onion": ("ONI", "Onion", "Attainable output is expressed as dry matter."),
    "tomato": ("TOM", "Tomato", "Attainable output is expressed as dry matter."),
    "carrot": ("CAR", "Carrot", "Attainable output is expressed as dry matter."),
    "cabbage": ("CAB", "Cabbage", "Attainable output is expressed as dry matter."),
    "watermelon": ("WMEL", "Watermelon", "GAEZ watermelon. Attainable output is expressed as dry matter."),
    "pea": ("PEA", "Dry pea", "GAEZ dry pea."),
    "groundnut": ("GRD", "Peanut", "GAEZ groundnut."),
    "sesame": ("SES", "Sesame", "GAEZ sesame."),
    "tobacco": ("TOB", "Tobacco", "GAEZ tobacco."),
    "bean": ("PHB", "Common bean", "GAEZ Phaseolus bean."),
    "oat": ("OAT", "Oat", "GAEZ oat."),
    "rye": ("RYE", "Rye", "GAEZ rye types combined."),
    "buckwheat": ("BCK", "Buckwheat", "GAEZ buckwheat."),
    "sugar-beet": ("SUB", "Sugar beet", "Attainable output is expressed as sugar."),
}
LAYERS = {
    "rainfed": ("SIX", "HRLM", "suitability · rainfed", "class"),
    "irrigated": ("SIX", "HILM", "suitability · irrigated", "class"),
    "water": ("WDL", "HILM", "net irrigation requirement", "mm per crop cycle"),
    "yieldRainfed": ("YLX", "HRLM", "attainable output density · rainfed", "kg dry matter/ha of grid cell"),
    "yieldIrrigated": ("YLX", "HILM", "attainable output density · irrigated", "kg dry matter/ha of grid cell"),
}
SUITABILITY_COLORS = {
    1: "#09643f", 2: "#268454", 3: "#67a85b", 4: "#d7c957",
    5: "#e7a14c", 6: "#da763d", 7: "#c34b3d", 8: "#a72f3e", 9: "#5081a4",
}
WATER_COLORS = ("#18784e", "#4e9e55", "#a9ae52", "#e7b654", "#dc7d47", "#ce4f3d", "#a72f3e")
YIELD_COLORS = ("#a72f3e", "#d26b49", "#e4a554", "#d9ca69", "#78a85e", "#3a9159", "#09643f")
YIELD_UNITS = {"cotton": "kg lint/ha of grid cell", "sugar-beet": "kg sugar/ha of grid cell"}
YIELD_BREAKS = {"cotton": (0, 100, 250, 500, 750, 1000, 1500),
                "alfalfa": (0, 1000, 3000, 6000, 9000, 12000, 16000)}


def fetch(url):
    request = Request(url, headers={"User-Agent": "Uzbekistan-crop-zones/1.0"})
    with urlopen(request, timeout=30) as response:
        return response.read()


def save_json(path, record):
    path.write_text(json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")


def range_legend(breaks, colors):
    result = []
    for position, (minimum, color) in enumerate(zip(breaks, colors)):
        maximum = breaks[position + 1] if position + 1 < len(breaks) else None
        label = f"{minimum:,} to <{maximum:,}" if maximum is not None else f"{minimum:,}+"
        result.append({"code": minimum, "min": minimum, "max": maximum, "label": label, "color": color})
    return result


def crop_window(dataset, geometry, kind):
    if dataset.crs != rasterio.crs.CRS.from_epsg(4326) or dataset.count != 1:
        raise ValueError("Expected one native WGS84 GAEZ band")
    if dataset.scales != (1.0,) or dataset.offsets != (0.0,):
        raise ValueError("Unexpected GAEZ band scale or offset")
    raw = from_bounds(*bounds(geometry), transform=dataset.transform)
    col = floor(raw.col_off)
    row = floor(raw.row_off)
    win = Window(col, row, ceil(raw.col_off + raw.width) - col, ceil(raw.row_off + raw.height) - row)
    source = dataset.read(1, window=win, masked=True)
    affine = dataset.window_transform(win)
    inside = geometry_mask([geometry], out_shape=source.shape, transform=affine,
                           all_touched=True, invert=True)
    good = inside & ~np.ma.getmaskarray(source) & np.isfinite(source.data)
    allowed = np.isin(source.data, tuple(SUITABILITY_COLORS)) if kind == "class" else source.data >= 0
    if np.any(good & ~allowed) or not np.any(good):
        raise ValueError("Unexpected data values in the GAEZ crop layer")
    dtype = np.int16 if kind == "class" else np.float32
    return np.where(good, source.data.astype(dtype), NODATA), affine, window_bounds(win, dataset.transform)


def read_source(url, geometry, kind):
    try:
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="18",
                          GDAL_HTTP_MAX_RETRY="1"), rasterio.open(url) as dataset:
            return crop_window(dataset, geometry, kind)
    except rasterio.errors.RasterioIOError:
        with MemoryFile(fetch(url)) as memory, memory.open() as dataset:
            return crop_window(dataset, geometry, kind)


def render(path, data, source_affine, geometry, classes, kind):
    mercator = transform_bounds("EPSG:4326", "EPSG:3857", *bounds(geometry))
    west, south, east, north = mercator
    width = 1320
    height = round(width * ((north - south) / (east - west)))
    affine = affine_from_bounds(*mercator, width, height)
    display = np.full((height, width), NODATA, dtype=data.dtype)
    reproject(data, display, src_transform=source_affine, src_crs="EPSG:4326", src_nodata=NODATA,
              dst_transform=affine, dst_crs="EPSG:3857", dst_nodata=NODATA, resampling=Resampling.nearest)
    clip = geometry_mask([transform_geom("EPSG:4326", "EPSG:3857", geometry)], out_shape=display.shape,
                         transform=affine, invert=True)
    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    for item in classes:
        if kind == "class":
            in_class = display == item["code"]
        else:
            in_class = display >= item["min"]
            if item["max"] is not None:
                in_class &= display < item["max"]
        rgba[in_class & clip] = (*bytes.fromhex(item["color"][1:]), 255)
    Image.fromarray(rgba).save(path, "WEBP", lossless=True, method=3)


def build_layer(output, geometry, crop, key, suitability_classes, water_classes, water_mask=None):
    crop_code, crop_name, crop_description = CROPS[crop]
    variable, management, layer_name, units = LAYERS[key]
    mapset = f"RES05-{variable}"
    case = f"GAEZ-V5.{mapset}.HP0120.AGERA5.HIST.{crop_code}.{management}"
    src_url = f"{BUCKET}/MAPSET/{mapset}/{case}.tif"
    if variable == "YLX":
        units = YIELD_UNITS.get(crop, units)
    data, affine, grid_bounds = read_source(src_url, geometry, units)
    if variable == "YLX":
        classes = range_legend(YIELD_BREAKS.get(crop, (0, 500, 1500, 2500, 4000, 6000, 8000)), YIELD_COLORS)
    else:
        classes = suitability_classes if units == "class" else water_classes
    name = f"{crop}-{key}"
    web_path = f"data/crop-zones/{name}"
    preview = data
    if water_mask is not None:
        grid_water, water_affine = water_mask
        if affine != water_affine or data.shape != grid_water.shape:
            raise ValueError("GAEZ suitability and numeric grids do not align")
        preview = np.where(grid_water, NODATA, data)
    render(output / f"{name}.webp", preview, affine, geometry, classes, units)
    with rasterio.open(output / f"{name}.tif", "w", driver="GTiff", height=data.shape[0],
                       width=data.shape[1], count=1, dtype=data.dtype, crs="EPSG:4326",
                       transform=affine, nodata=NODATA, compress="deflate") as dataset:
        dataset.write(data, 1)
        dataset.update_tags(source=src_url, variable=variable, units=units, period=PERIOD)
    values = [None if value == NODATA else value for value in data.ravel().tolist()]
    save_json(output / f"{name}.json", values)
    detail = {
        "SIX": "FAO/IIASA suitability class for the entire grid cell, based on climate, soils and terrain.",
        "WDL": "Modelled net irrigation at the crop during a growing cycle, before conveyance losses.",
        "YLX": "Modelled attainable crop output divided by entire grid-cell area, under the stated water and input assumptions.",
    }
    print(f"{name}: {data.shape[1]}×{data.shape[0]}, {np.count_nonzero(data != NODATA)} modelled cells", flush=True)
    return crop, key, {
        "label": f"{crop_name} {layer_name}", "description": f"{crop_description} {detail[variable]}",
        "sourceUrl": src_url, "sourceMetadataUrl": src_url.replace(".tif", ".json"),
        "variable": variable, "scenario": "High-input rainfed" if management == "HRLM" else "High-input irrigated",
        "period": PERIOD, "units": units, "bounds": list(bounds(geometry)),
        "overlay": f"{web_path}.webp", "raster": f"{web_path}.tif", "classes": classes,
        "previewMask": "GAEZ water cells transparent for display. Numeric downloads retain source values." if water_mask is not None else None,
        "grid": {"bounds": list(grid_bounds), "width": data.shape[1], "height": data.shape[0],
                 "values": f"{web_path}.json", "ordering": "row-major northwest origin"},
    }


def shared_water_mask(output, crops):
    shared = None
    for crop in crops:
        for mode in ("rainfed", "irrigated"):
            with rasterio.open(output / f"{crop}-{mode}.tif") as source:
                water, affine = source.read(1) == 9, source.transform
            if shared is None:
                shared = water, affine
            elif affine != shared[1] or not np.array_equal(water, shared[0]):
                raise ValueError(f"GAEZ water grids differ for {crop}-{mode}")
    return shared


def build_crops(output, selected, geometry, classes, water_classes):
    crops = {crop: {} for crop in selected}
    with ThreadPoolExecutor(max_workers=8) as pool:
        class_jobs = [pool.submit(build_layer, output, geometry, crop, key, classes, water_classes)
                      for key in ("rainfed", "irrigated") for crop in crops]
        for job in class_jobs:
            crop, key, layer = job.result()
            crops[crop][key] = layer
        water_mask = shared_water_mask(output, selected)
        numeric_jobs = [pool.submit(build_layer, output, geometry, crop, key, classes, water_classes, water_mask)
                        for key in ("water", "yieldRainfed", "yieldIrrigated") for crop in crops]
        for job in numeric_jobs:
            crop, key, layer = job.result()
            crops[crop][key] = layer
    return crops


def publish(output, staging, new_crops):
    directory = os.open(output, os.O_RDONLY)
    try:
        flock(directory, LOCK_EX)
        target = output / "manifest.json"
        previous = json.loads(target.read_text()) if target.exists() else {"crops": {}}
        crops = {**previous["crops"], **new_crops}
        # Keep the catalog order independent of the sequence of targeted runs.
        crops = {crop: crops[crop] for crop in CROPS if crop in crops}
        save_json(staging / "manifest.json", {
            "source": "FAO and IIASA Global Agro-Ecological Zones v5",
            "sourceUrl": PROJECT, "methodUrl": METHOD, "legendSourceUrl": LEGEND,
            "sourceCropCatalogUrl": CROP_CATALOG, "yieldUnitsSourceUrl": YIELD_METHOD,
            "selectionSources": SELECTION_SOURCES,
            "method": "Historical AgERA5 2001–2020 under high-input management. The native 5 arc-minute grid is clipped to Uzbekistan and reprojected for display with nearest-neighbour sampling. Values describe scenario-based suitability, output potential and crop water requirements.",
            "period": PERIOD, "resolutionArcMinutes": 5,
            "cropNames": {crop: CROPS[crop][1] for crop in crops},
            "cropNotes": {crop: CROPS[crop][2] for crop in crops},
            "crops": crops,
            "missingCrops": {"apple": "Apple suitability is unavailable in the selected GAEZ v5 products.",
                             "grape": "Grape suitability is unavailable in the selected GAEZ v5 products."},
        })
        for path in staging.iterdir():
            if path.name != "manifest.json":
                path.replace(output / path.name)
        (staging / "manifest.json").replace(target)
    finally:
        os.close(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boundary", type=Path, default=Path("web/data/country.geojson"))
    parser.add_argument("--output", type=Path, default=Path("web/data/crop-zones"))
    parser.add_argument("--crops", nargs="+", choices=CROPS, metavar="CROP",
                        help="Rebuild selected crop IDs while keeping the other published layers")
    args = parser.parse_args()
    geometry = json.loads(args.boundary.read_text())["features"][0]["geometry"]
    classes = [
        {"code": int(item["quantity"]), "label": item["label"], "sourceColor": item["color"],
         "color": SUITABILITY_COLORS[int(item["quantity"])]}
        for item in json.loads(fetch(LEGEND))["colorMap"]["items"] if item["quantity"]
    ]
    water_classes = range_legend((0, 100, 200, 300, 400, 500, 650), WATER_COLORS)
    selected = list(dict.fromkeys(args.crops or CROPS))
    args.output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".build-", dir=args.output) as folder:
        staging = Path(folder)
        crops = build_crops(staging, selected, geometry, classes, water_classes)
        publish(args.output, staging, crops)


if __name__ == "__main__":
    main()
