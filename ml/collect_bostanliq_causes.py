"""Extract matching Sentinel-2 observations at documented Bo'stonliq sites."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

import rasterio
from rasterio.warp import transform

from ml.cause_features import event_features, near_event, summers

STAC = "https://earth-search.aws.element84.com/v1/search"
ASSETS = ("red", "nir", "swir16", "swir22")
CASES = [
    dict(id="chotqol-fire-2025", event_year=2025, event_date="2025-07-31", lon=70.10387, lat=41.54375,
         reference_label="fire", source="https://gov.uz/oz/urmon/news/view/74435",
         reference_note="Dated agency report, same-day VIIRS and persistent 8.04 ha dNBR signal."),
    dict(id="burchmulla-fire-2019", event_year=2019, event_date="2019-10-21", lon=70.00691, lat=41.64568,
         reference_label="fire", source="https://daryo.uz/2019/10/22/burchmullo-ormonidagi-ochiq-maydonda-yongin-sodir-boldi/",
         reference_note="Reported trees, grass and branches burned, with same-time VIIRS and repeated dNBR scar."),
    dict(id="amirsoy-road-clearing-2021", event_year=2021, lon=69.93976389, lat=41.48881389,
         reference_label=None, source="https://www.scitepress.org/Papers/2023/129860/129860.pdf",
         reference_note="Field point of road-related clearing. Event year and attribution to a mapped loss are uncertain."),
    dict(id="amirsoy-road-slide-2021", event_year=2021, lon=69.940475, lat=41.49019167,
         reference_label=None, source="https://www.scitepress.org/Papers/2023/129860/129860.pdf",
         reference_note="Active slide near roadcut. Exact canopy loss date and independent natural cause are unverified."),
]


def catalogue(lon, lat, start, end):
    query = urlencode({
        "collections": "sentinel-2-c1-l2a",
        "bbox": f"{lon-.0001},{lat-.0001},{lon+.0001},{lat+.0001}",
        "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z", "limit": 100,
    })
    with urlopen(f"{STAC}?{query}", timeout=25) as response:
        scenes = json.load(response)["features"]
    return sorted(scenes, key=lambda scene: (
        scene["properties"].get("eo:cloud_cover", 100), scene["id"]))


def value(asset, lon, lat, calibrated):
    href = asset.get("alternate", {}).get("s3", {}).get("href", asset["href"])
    with rasterio.open(href) as dataset:
        xs, ys = transform("EPSG:4326", dataset.crs, [lon], [lat])
        row, col = dataset.index(xs[0], ys[0])
        if not (0 <= row < dataset.height and 0 <= col < dataset.width):
            return None
        sample = next(dataset.sample([(xs[0], ys[0])], masked=True))
        if sample.mask.any():
            return None
    if not calibrated:
        return int(sample[0])
    band = asset["raster:bands"][0]
    return float(sample[0]) * band["scale"] + band["offset"]


def collect(case, nearby=False):
    observations, sources, errors = [], {}, []
    lon, lat = case["lon"], case["lat"]
    event_day = date.fromisoformat(case["event_date"]) if nearby else None
    windows = near_event(event_day) if event_day else summers(case["event_year"])
    with rasterio.Env(AWS_NO_SIGN_REQUEST="YES", GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                      GDAL_HTTP_TIMEOUT="16", GDAL_HTTP_MAX_RETRY="1"):
        for start, end in windows:
            scenes = catalogue(lon, lat, start, end)
            if event_day:
                scenes.sort(key=lambda scene: abs((date.fromisoformat(
                    scene["properties"]["datetime"][:10]) - event_day).days))
            for scene in scenes:
                day = date.fromisoformat(scene["properties"]["datetime"][:10])
                if day.isoformat() in sources:
                    continue
                try:
                    assets = scene["assets"]
                    scl = value(assets["scl"], lon, lat, False)
                    if scl not in (4, 5, 6):
                        continue
                    reflectance = [value(assets[key], lon, lat, True) for key in ASSETS]
                except (KeyError, OSError, rasterio.errors.RasterioError) as error:
                    errors.append({"scene": scene["id"], "error": type(error).__name__})
                    continue
                if all(v is not None and 0 < v <= 1 for v in reflectance):
                    observations.append((day, scl, reflectance))
                    sources[day.isoformat()] = scene["id"]
                    if sum(start <= observed <= end for observed, _, _ in observations) >= 8:
                        break
    result = event_features(observations, case["event_year"], event_day=event_day)
    print(case["id"], "available" if result else "insufficient clear dates", flush=True)
    return {**case, "features": result[0] if result else None,
            "dates": result[1] if result else None, "scene_ids": sources, "read_errors": errors}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--near-event", action="store_true")
    args = parser.parse_args()
    cases = [case for case in CASES if case.get("event_date")] if args.near_event else CASES
    with ThreadPoolExecutor(max_workers=4) as workers:
        results = list(workers.map(lambda case: collect(case, args.near_event), cases))
    args.output.write_text(json.dumps(results, indent=2), encoding="utf-8")
