#!/usr/bin/env python3
"""Build Uzbekistan NDVI timelines from the open MODIS Terra COG archive.

Run with rasterio, numpy, and Pillow installed. The output directory must
contain country.geojson and boundaries.json from the dashboard's boundary data.
"""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
import math
from pathlib import Path
import time
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

import numpy as np
from PIL import Image
import rasterio
from rasterio.crs import CRS
from rasterio.features import bounds, rasterize
from rasterio.io import MemoryFile
from rasterio.transform import Affine, from_bounds
from rasterio.warp import Resampling, reproject, transform_bounds, transform_geom
from rasterio.windows import Window


STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
COLLECTION = "modis-13A1-061"
ASSET_HOST = "modiseuwest.blob.core.windows.net"
TOKEN = "https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs"
BANDS = ("500m_16_days_NDVI", "500m_16_days_pixel_reliability")
CRS_MODIS = CRS.from_proj4("+proj=sinu +R=6371007.181 +units=m +no_defs")
PIXEL = 463.31271652777775
MODIS_GRID = Affine(PIXEL, 0, -20015109.354, 0, -PIXEL, 10007554.677)
NODATA = -3000
CHANGE_NODATA = -32768
GREEN_MIN = 3000
SEASON = (5, 6)

PALETTE = [
    (-0.2, "6077a8"), (0.0, "bea48c"), (0.16, "e9c48a"),
    (0.3, "cbd865"), (0.45, "82bd56"), (0.6, "2d9656"), (1.0, "165438"),
]
COMPARISON_PALETTE = [
    (-0.3, "9b3e26"), (-0.15, "dc8452"), (-0.05, "efb98c"),
    (0.0, "f5eace"), (0.05, "add6b1"), (0.15, "499f84"), (0.3, "175954"),
]


def fetch(url):
    for attempt in range(4):
        try:
            request = Request(url, headers={"User-Agent": "Uzbekistan-vegetation-dashboard/1.0"})
            with urlopen(request, timeout=45) as response:
                return response.read()
        except (URLError, TimeoutError) as error:
            if attempt == 3:
                raise RuntimeError(f"Remote download failed: {urlsplit(url).path}: {error.reason if isinstance(error, URLError) else error}") from None
            time.sleep(2 ** attempt)


def read_json(path):
    return json.loads(path.read_text())


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n")
    temporary.replace(path)


def catalog(year, bbox):
    params = urlencode({
        "collections": COLLECTION,
        "bbox": ",".join(str(value) for value in bbox),
        "datetime": f"{year}-01-01T00:00:00Z/{year}-12-31T23:59:59Z",
        "limit": 500,
    })
    url = f"{STAC}/search?{params}"
    composites = defaultdict(dict)
    while url:
        result = json.loads(fetch(url))
        for item in result["features"]:
            properties = item["properties"]
            # Historical items may omit platform. NASA's MOD prefix identifies Terra.
            if not item["id"].startswith("MOD13A1."):
                continue
            start, end = (date.fromisoformat(properties[key][:10]) for key in ("start_datetime", "end_datetime"))
            tile = properties["modis:horizontal-tile"], properties["modis:vertical-tile"]
            existing = composites[start, end].get(tile)
            if existing is None or existing["id"] < item["id"]:
                composites[start, end][tile] = item
        url = next((link["href"] for link in result["links"] if link["rel"] == "next"), None)
    return composites


def select_composite(composites, year, month, tile_ids):
    midpoint = date(year, month, 15).toordinal()
    options = []
    for (start, end), tiles in composites.items():
        center = (start.toordinal() + end.toordinal()) / 2
        if date.fromordinal(int(center)).strftime("%Y-%m") == f"{year}-{month:02d}" and tile_ids <= tiles.keys():
            options.append((abs(center - midpoint), start, end))
    if not options:
        return None
    _, start, end = min(options)
    return start, end, [composites[start, end][tile] for tile in sorted(tile_ids)]


class Grid:
    def __init__(self, output):
        country = read_json(output / "country.geojson")["features"][0]["geometry"]
        self.bbox = bounds(country)
        national = transform_geom("EPSG:4326", CRS_MODIS, country)
        left, bottom, right, top = bounds(national)
        column, row = (~MODIS_GRID) * (left, top)
        end_column, end_row = (~MODIS_GRID) * (right, bottom)
        self.column, self.row = math.floor(column), math.floor(row)
        self.width = math.ceil(end_column) - self.column
        self.height = math.ceil(end_row) - self.row
        self.transform = MODIS_GRID * Affine.translation(self.column, self.row)
        self.shape = self.height, self.width
        self.country = rasterize([national], out_shape=self.shape, transform=self.transform).astype(bool)
        regions = read_json(output / "boundaries.json")["features"]
        shapes = [(transform_geom("EPSG:4326", CRS_MODIS, region["geometry"]), index)
                  for index, region in enumerate(regions, 1)]
        self.region_grid = rasterize(shapes, out_shape=self.shape, transform=self.transform)
        self.regions = [
            {"name": region["properties"]["shapeName"], "code": region["properties"]["code"]}
            for region in regions
        ]
        self.tile_ids = {
            (self.column // 2400 + int(col), self.row // 2400 + int(row))
            for row, col in zip(*np.where(self.tile_presence()))
        }
        west, south, east, north = self.bbox
        self.map_bounds = [[south, west], [north, east]]
        mercator = transform_bounds("EPSG:4326", "EPSG:3857", *self.bbox)
        self.map_width = 1450
        self.map_height = round(self.map_width * (mercator[3] - mercator[1]) / (mercator[2] - mercator[0]))
        self.map_transform = from_bounds(*mercator, self.map_width, self.map_height)

    def tile_presence(self):
        rows, columns = np.where(self.country)
        y = (rows + self.row) // 2400 - self.row // 2400
        x = (columns + self.column) // 2400 - self.column // 2400
        present = np.zeros((y.max() + 1, x.max() + 1), dtype=bool)
        present[y, x] = True
        return present

    def window(self, asset):
        properties = asset["properties"]
        tile_column = properties["modis:horizontal-tile"] * 2400
        tile_row = properties["modis:vertical-tile"] * 2400
        column0 = max(tile_column, self.column)
        row0 = max(tile_row, self.row)
        column1 = min(tile_column + 2400, self.column + self.width)
        row1 = min(tile_row + 2400, self.row + self.height)
        rows, columns = np.where(self.country[row0 - self.row:row1 - self.row,
                                               column0 - self.column:column1 - self.column])
        column0, column1 = column0 + int(columns.min()), column0 + int(columns.max()) + 1
        row0, row1 = row0 + int(rows.min()), row0 + int(rows.max()) + 1
        window = Window(column0 - tile_column, row0 - tile_row, column1 - column0, row1 - row0)
        return window, (slice(row0 - self.row, row1 - self.row), slice(column0 - self.column, column1 - self.column))

    def analyze(self, values):
        valid = (values != NODATA) & self.country
        if not np.any(valid):
            raise ValueError("No MODIS pixel passed QA within the national boundary")
        nation = statistics(values[valid], np.count_nonzero(self.country))
        regions = []
        for index, region in enumerate(self.regions, 1):
            mask = (self.region_grid == index) & self.country
            regions.append({**region, **statistics(values[valid & mask], np.count_nonzero(mask))})
        return {**nation, "regions": regions}

    def render(self, path, ndvi, palette=PALETTE, nodata=NODATA):
        display = np.full((self.map_height, self.map_width), nodata, dtype=np.int16)
        reproject(ndvi, display, src_transform=self.transform, src_crs=CRS_MODIS, src_nodata=nodata,
                  dst_transform=self.map_transform, dst_crs="EPSG:3857", dst_nodata=nodata,
                  resampling=Resampling.nearest)
        rgba = np.zeros((*display.shape, 4), dtype=np.uint8)
        breaks, hex_colors = zip(*palette)
        colors = [list(bytes.fromhex(color)) for color in hex_colors]
        for channel, intensity in enumerate(zip(*colors)):
            rgba[:, :, channel] = np.interp(display / 10000, breaks, intensity).astype(np.uint8)
        rgba[:, :, 3] = np.where(display == nodata, 0, 255)
        temporary = path.with_suffix(".tmp")
        Image.fromarray(rgba).save(temporary, "WEBP", quality=85, method=3)
        temporary.replace(path)

    def save_raster(self, path, values, nodata=NODATA, description="NDVI"):
        temporary = path.with_suffix(".tmp")
        with rasterio.open(temporary, "w", driver="GTiff", width=self.width, height=self.height,
                           count=1, dtype="int16", nodata=nodata, crs=CRS_MODIS,
                           transform=self.transform, compress="deflate", predictor=2, tiled=True) as output:
            output.write(values, 1)
            output.scales = (0.0001,)
            output.set_band_description(1, description)
            output.update_tags(source="NASA MOD13A1.061", unit="unitless", valid_pixel_reliability="0")
        temporary.replace(path)


def statistics(valid, total):
    samples = len(valid)
    green = np.count_nonzero(valid >= GREEN_MIN)
    return {
        "meanNdvi": round(float(np.mean(valid)) / 10000, 4) if samples else None,
        "coverage": round(samples / total, 4) if total else None,
        "greenShare": round(green / samples, 4) if samples else None,
        "greenAreaKm2": round(float(green) * PIXEL ** 2 / 1_000_000, 1) if samples else None,
        "validAreaKm2": round(float(samples) * PIXEL ** 2 / 1_000_000, 1),
    }


def masked_ndvi(ndvi, quality):
    return np.where((quality == 0) & (ndvi >= -2000) & (ndvi <= 10000), ndvi, NODATA)


def seasonal_mean(may, june):
    common = (may != NODATA) & (june != NODATA)
    total = may.astype(np.int32) + june
    return np.where(common, np.rint(total / 2), NODATA).astype(np.int16)


def read_window(dataset, item, window):
    if (dataset.width, dataset.height) != (2400, 2400):
        raise ValueError(f"Unexpected MODIS grid size for {item['id']}")
    if not np.allclose(tuple(dataset.transform)[:6], item["properties"]["proj:transform"], rtol=0, atol=0.01):
        raise ValueError(f"Unexpected MODIS grid alignment for {item['id']}")
    return dataset.read(1, window=window)


def read_tile(grid, item, token):
    window, target = grid.window(item)
    arrays = []
    for key in BANDS:
        url = item["assets"][key]["href"]
        if urlsplit(url).hostname != ASSET_HOST or not url.startswith("https://"):
            raise ValueError("Unexpected MODIS data asset host")
        signed_url = url + "?" + token
        try:
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="30",
                              GDAL_HTTP_MAX_RETRY="1"), rasterio.open(signed_url) as dataset:
                arrays.append(read_window(dataset, item, window))
        except rasterio.errors.RasterioIOError:
            with MemoryFile(fetch(signed_url)) as memory, memory.open() as dataset:
                arrays.append(read_window(dataset, item, window))
    return target, masked_ndvi(*arrays)


def monthly(grid, year, month, composite, output, cache, fetchers, token):
    label = f"{year}-{month:02d}"
    preview = output / "vegetation" / f"{label}.webp"
    data = cache / f"{label}.tif"
    meta = cache / f"{label}.json"
    if preview.exists() and data.exists() and meta.exists():
        return read_json(meta)
    start, end, tiles = composite
    ndvi = np.full(grid.shape, NODATA, dtype=np.int16)
    futures = [fetchers.submit(read_tile, grid, item, token) for item in tiles]
    for future in futures:
        window, numbers = future.result()
        ndvi[window] = numbers
    ndvi[~grid.country] = NODATA
    result = {
        "month": label, "date": start.isoformat(), "endDate": end.isoformat(),
        "overlay": f"data/vegetation/{preview.name}",
        "items": [item["id"] for item in tiles], **grid.analyze(ndvi),
    }
    grid.render(preview, ndvi)
    grid.save_raster(data, ndvi)
    write_json(meta, result)
    return result


def annual(grid, year, rows, output, cache):
    preview = output / "vegetation" / f"{year}-may-jun.webp"
    raster = output / "vegetation" / f"{year}-may-jun.tif"
    meta = cache / f"{year}-may-jun.json"
    if preview.exists() and raster.exists() and meta.exists():
        return read_json(meta)
    periods = []
    for row in rows:
        with rasterio.open(cache / f"{row['month']}.tif") as source:
            periods.append(source.read(1))
    ndvi = seasonal_mean(*periods)
    result = {
        "year": year,
        "season": "May–June",
        "periods": [{key: row[key] for key in ("month", "date", "endDate")} for row in rows],
        "overlay": f"data/vegetation/{preview.name}",
        "raster": f"data/vegetation/{raster.name}",
        **grid.analyze(ndvi),
    }
    grid.render(preview, ndvi)
    grid.save_raster(raster, ndvi)
    write_json(meta, result)
    return result


def compare(grid, output, earlier, later):
    vegetation = output / "vegetation"
    values = []
    for year in (earlier, later):
        with rasterio.open(vegetation / f"{year}-may-jun.tif") as source:
            if source.shape != grid.shape or source.transform != grid.transform or source.crs != CRS_MODIS:
                raise ValueError(f"Annual MODIS raster for {year} is on a different grid")
            values.append(source.read(1))
    before, after = values
    shared = (before != NODATA) & (after != NODATA) & grid.country
    pairs = np.count_nonzero(shared)
    if not pairs:
        raise ValueError(f"Years {earlier} and {later} share no quality-masked MODIS pixels")
    difference = np.where(shared, after - before, CHANGE_NODATA).astype(np.int16)
    name = f"change-{earlier}-{later}"
    preview = vegetation / f"{name}.webp"
    raster = vegetation / f"{name}.tif"
    grid.render(preview, difference, COMPARISON_PALETTE, CHANGE_NODATA)
    grid.save_raster(raster, difference, CHANGE_NODATA, f"NDVI change: {later} minus {earlier}")
    return {
        "earlier": earlier,
        "later": later,
        "overlay": f"data/vegetation/{preview.name}",
        "raster": f"data/vegetation/{raster.name}",
        "meanDelta": round(float(np.mean(difference[shared])) / 10000, 4),
        "coverage": round(float(pairs / np.count_nonzero(grid.country)), 4),
    }


def publish(grid, output, monthly_rows, annual_rows, unavailable, comparisons=()):
    write_json(output / "vegetation.json", {
        "source": {
            "name": "NASA MODIS Terra Vegetation Indices (MOD13A1 v061)",
            "doi": "https://doi.org/10.5067/MODIS/MOD13A1.061",
            "catalog": "https://planetarycomputer.microsoft.com/dataset/modis-13A1-061",
            "boundaries": "https://www.geoboundaries.org/api/current/gbOpen/UZB/ADM0/",
            "nativeResolutionMeters": 500,
        },
        "methodology": {
            "monthly": "One Terra 16-day composite centered closest to the 15th in each month. The source period can cross calendar boundaries.",
            "annual": "Equal average of the selected May and June NDVI values per pixel, requiring valid QA in both periods. Each displayed year uses the same two months.",
            "quality": "MODIS pixel reliability = 0 (good) and raw NDVI between −2000 and 10000. All other samples are transparent and excluded.",
            "areas": "Native MODIS sinusoidal equal-area grid, clipped to the geoBoundaries country. Coverage is the share of boundary cells with valid observations. Green share is the share of valid cells at NDVI ≥ 0.30. Green area measures observed qualifying cells.",
            "gap2025": "The Planetary Computer archive has an ingestion gap after the Terra composite of June 26, 2025, with later observations resuming in November. Months without observations remain blank.",
            "comparison": "Later minus earlier May–June NDVI, evaluated only on cells passing quality screening in both years. Coverage is the share of national cells retained in the comparison.",
            "seasonMonths": list(SEASON),
            "greenThreshold": 0.30,
        },
        "bounds": grid.map_bounds,
        "palette": [{"value": value, "color": "#" + color} for value, color in PALETTE],
        "comparisonPalette": [{"value": value, "color": "#" + color} for value, color in COMPARISON_PALETTE],
        "monthly": sorted(monthly_rows.values(), key=lambda row: row["month"]),
        "annual": sorted(annual_rows.values(), key=lambda row: row["year"]),
        "unavailable": sorted(unavailable),
        "comparisons": comparisons,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("web/data"))
    parser.add_argument("--cache", type=Path, default=Path(".vegetation-cache"))
    parser.add_argument("--years", nargs="+", type=int, default=list(range(2018, 2026)))
    parser.add_argument("--months", nargs="+", type=int, choices=range(1, 13),
                        help="Refresh only selected months while retaining existing observations")
    parser.add_argument("--season-only", action="store_true")
    parser.add_argument("--comparisons-only", action="store_true",
                        help="Rebuild paired changes from already processed annual GeoTIFFs")
    args = parser.parse_args()
    output, cache = args.output, args.cache
    cache.mkdir(exist_ok=True, parents=True)
    (output / "vegetation").mkdir(exist_ok=True)
    grid = Grid(output)
    years = sorted(set(args.years), key=lambda year: (year not in (2022, 2025), year))
    print(f"National grid {grid.width}×{grid.height}; tiles {sorted(grid.tile_ids)}", flush=True)
    previous = read_json(output / "vegetation.json") if (output / "vegetation.json").exists() else {}
    monthly_rows = {row["month"]: row for row in previous.get("monthly", [])}
    annual_rows = {row["year"]: row for row in previous.get("annual", [])}
    unavailable = set(previous.get("unavailable", []))
    pairs = [(2018, 2025), (2022, 2025)]
    latest = max(years)
    if latest > 2025:
        pairs.extend([(2018, latest), (2025, latest)])
    if args.comparisons_only:
        comparisons = [compare(grid, output, earlier, later) for earlier, later in pairs]
        publish(grid, output, monthly_rows, annual_rows, unavailable, comparisons)
        return
    comparisons = previous.get("comparisons", [])
    token = json.loads(fetch(TOKEN))["token"]
    selected_months = set(args.months or range(1, 13))
    current = date.today()
    seasonal_pass = SEASON if set(SEASON) <= selected_months else ()
    other_months = tuple(sorted(selected_months - set(seasonal_pass)))
    passes = [SEASON] if args.season_only else [months for months in (seasonal_pass, other_months) if months]
    with (ThreadPoolExecutor(max_workers=4) as queries,
          ThreadPoolExecutor(max_workers=16) as fetchers,
          ThreadPoolExecutor(max_workers=4) as processing):
        requests = {year: queries.submit(catalog, year, grid.bbox) for year in years}
        for months in passes:
            pending = {}
            for year in years:
                composites = requests[year].result()
                for month in months:
                    if args.months and (year, month) > (current.year, current.month):
                        continue
                    label = f"{year}-{month:02d}"
                    composite = select_composite(composites, year, month, grid.tile_ids)
                    if composite is None:
                        if label not in monthly_rows:
                            unavailable.add(label)
                        print(f"{label}: no complete Terra composite in archive", flush=True)
                        continue
                    unavailable.discard(label)
                    previous_row = monthly_rows.get(label)
                    asset_ids = [item["id"] for item in composite[2]]
                    if months != SEASON and previous_row and previous_row.get("items") == asset_ids and (
                        output.parent / previous_row["overlay"]
                    ).is_file():
                        continue
                    pending[year, month] = processing.submit(monthly, grid, year, month, composite,
                                                            output, cache, fetchers, token)
            for year in years:
                for month in months:
                    future = pending.get((year, month))
                    if future is None:
                        continue
                    try:
                        row = future.result()
                    except (OSError, RuntimeError, ValueError, rasterio.errors.RasterioError) as error:
                        label = f"{year}-{month:02d}"
                        if label not in monthly_rows:
                            unavailable.add(label)
                        print(f"{label}: {type(error).__name__}, keeping previous observations", flush=True)
                        continue
                    label = row["month"]
                    monthly_rows[label] = row
                    print(f"{label}: {row['date']}–{row['endDate']}, coverage {row['coverage']:.1%}", flush=True)
                    publish(grid, output, monthly_rows, annual_rows, unavailable, comparisons)
                if months == SEASON:
                    keys = [f"{year}-{month:02d}" for month in SEASON]
                    if all(key in monthly_rows for key in keys):
                        annual_rows[year] = annual(grid, year, [monthly_rows[key] for key in keys], output, cache)
                        publish(grid, output, monthly_rows, annual_rows, unavailable, comparisons)
                        print(f"{year} May–June: coverage {annual_rows[year]['coverage']:.1%}", flush=True)
    if SEASON in passes:
        comparisons = [compare(grid, output, earlier, later) for earlier, later in pairs
                       if earlier in annual_rows and later in annual_rows]
    publish(grid, output, monthly_rows, annual_rows, unavailable, comparisons)


if __name__ == "__main__":
    main()
