"""Watch the district collector and atomically publish verified host snapshots."""

import argparse
from collections import Counter
from contextlib import ExitStack
import csv
import ctypes
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import Request, urlopen
from uuid import uuid4

import numpy as np
from PIL import Image
import rasterio
from shapely.geometry import shape

YEARS = (2018, 2025, 2022, 2021, 2019, 2020, 2023, 2024)
AT_FDCWD = -100
RENAME_EXCHANGE = 2
PUBLIC_URL = "http://127.0.0.1:8765/data/forest/district/"


def read_json(path):
    return json.loads(path.read_text())


def save_json(path, content):
    candidate = path.with_suffix(f".{uuid4().hex}.tmp")
    candidate.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n")
    candidate.replace(path)


def required_file(root, name):
    path = root / name
    if Path(name).name != name or not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"Missing publication file {name}")
    return path


def verify(snapshot, previous):
    """Cross-check downloaded products and measured coverage before going live."""
    manifest = read_json(required_file(snapshot, "manifest.json"))
    if sorted(manifest["years"]) != sorted(YEARS):
        raise ValueError("Forest manifests must represent the eight requested summers")
    if manifest["paired_2018_2025_ha"] <= 0 or manifest["area_ha"] != manifest["paired_2018_2025_ha"]:
        raise ValueError("Invalid paired analysis area")
    if manifest["paired_2018_2025_ha"] + .01 < previous.get("paired_2018_2025_ha", 0):
        raise ValueError("The snapshot reduced the published area with paired observations")
    for year in map(str, YEARS):
        if manifest["usable_pct_by_year"][year] + .002 < previous.get("usable_pct_by_year", {}).get(year, 0):
            raise ValueError(f"The snapshot reduced published usable coverage in {year}")
    block_years_complete = all(item["blocks_processed"] == manifest["grid_cells"]
                               for item in manifest["coverage_by_year"].values())
    if (manifest["mode"] == "district") != block_years_complete:
        raise ValueError("District completion label disagrees with processed blocks")
    for tile in manifest["tiles"]:
        west, south, east, north = tile["bounds"]
        if not (west < east and south < north):
            raise ValueError("Invalid map preview bounds")
        for year, frame in tile["frames"].items():
            if not frame["sources"] or not 0 < frame["clear"] <= 1:
                raise ValueError(f"Missing frame provenance or observed area in {year}")
            for name in (frame["image"], frame["forest_image"]):
                with Image.open(required_file(snapshot, name)) as image:
                    if image.mode != "RGBA" or image.width < 10 or image.height < 10:
                        raise ValueError(f"Invalid map preview {name}")
                    image.verify()
    polygons = read_json(required_file(snapshot, manifest["loss_geojson"]))["features"]
    vector_pixels, vector_counts = Counter(), Counter()
    for feature in polygons:
        details = feature["properties"]
        year, pixels = details["year"], round(details["area"] * 100)
        if year not in range(2019, 2026) or pixels < 10 or not shape(feature["geometry"]).is_valid:
            raise ValueError(f"Invalid candidate polygon {details['id']}")
        vector_pixels[year] += pixels
        vector_counts[year] += 1
    with required_file(snapshot, "annual.csv").open() as stream:
        annual = list(csv.DictReader(stream))
    if sorted(int(row["year"]) for row in annual) != list(range(2019, 2026)):
        raise ValueError("Annual statistics do not contain the seven possible loss years")
    for row in annual:
        year = int(row["year"])
        if (int(row["patches"]) != vector_counts[year]
                or round(float(row["area_ha"]) * 100) != vector_pixels[year]):
            raise ValueError(f"CSV and vector totals differ in {year}")
    reference = manifest["forest_reference"]
    required_file(snapshot, "worldcover-2021.json")
    raster_names = (manifest["forest_raster"], manifest["forest_raster_latest"],
                    manifest["loss_year_raster"], manifest["loss_raster"], reference["raster"])
    raster_pixels, pixels = Counter(), Counter()
    with ExitStack() as stack:
        baseline, recent, dated, binary, tree_reference = [
            stack.enter_context(rasterio.open(required_file(snapshot, name))) for name in raster_names
        ]
        if (baseline.crs.to_epsg() != 32642 or baseline.res != (10, 10)
                or any((src.crs, src.transform, src.shape) != (baseline.crs, baseline.transform, baseline.shape)
                       for src in (recent, dated, binary, tree_reference))):
            raise ValueError("Geospatial outputs must share a 10 m UTM 42N grid")
        if [src.nodata for src in (baseline, recent, dated, binary, tree_reference)] != [255, 255, 65535, 255, 255]:
            raise ValueError("Unexpected GeoTIFF no-data values")
        for _, window in baseline.block_windows():
            start, end, loss_year, loss, worldcover = [src.read(1, window=window)
                                                       for src in (baseline, recent, dated, binary, tree_reference)]
            paired = (start < 2) & (end < 2)
            if not (np.array_equal(paired, loss_year != 65535) and np.array_equal(paired, loss != 255)
                    and np.array_equal(loss_year[paired] > 0, loss[paired] == 1)
                    and not ((loss == 1) & (start != 1)).any()):
                raise ValueError("Loss and endpoint raster masks disagree")
            pixels.update(paired=int(paired.sum()), baseline=int((start < 2).sum()), recent=int((end < 2).sum()),
                          reference=int((worldcover < 2).sum()), trees=int((worldcover == 1).sum()))
            years, counts = np.unique(loss_year[paired & (loss_year > 0)], return_counts=True)
            raster_pixels.update(dict(zip(map(int, years), map(int, counts))))
    if (vector_pixels != raster_pixels or pixels["paired"] != round(manifest["area_ha"] * 100)
            or pixels["baseline"] != manifest["coverage_by_year"]["2018"]["usable_pixels"]
            or pixels["recent"] != manifest["coverage_by_year"]["2025"]["usable_pixels"]
            or pixels["reference"] != round(reference["district_area_ha"] * 100)
            or pixels["trees"] != round(reference["tree_cover_ha"] * 100)):
        raise ValueError("Manifest totals differ from the verified observation and tree-cover rasters")
    print(f"Verified {len(polygons):,} candidate polygons and {pixels['paired'] / 100:,.2f} paired ha", flush=True)
    return manifest


def exchange(current, candidate):
    """Keep a data directory continuously available while swapping all files."""
    if not current.is_dir() or not candidate.is_dir() or current.stat().st_dev != candidate.stat().st_dev:
        raise OSError("Atomic publication requires two directories on the same filesystem")
    libc = ctypes.CDLL(None, use_errno=True)
    renameat2 = libc.renameat2
    renameat2.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    renameat2.restype = ctypes.c_int
    if renameat2(AT_FDCWD, os.fsencode(current), AT_FDCWD, os.fsencode(candidate), RENAME_EXCHANGE) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))



def verify_http(public, manifest):
    with urlopen(PUBLIC_URL + "manifest.json", timeout=10) as response:
        if response.read() != (public / "manifest.json").read_bytes():
            raise ValueError("The local dashboard is not serving the new manifest")
    names = (manifest["forest_reference"]["raster"], manifest["loss_year_raster"], manifest["loss_geojson"])
    for name in names:
        with urlopen(Request(PUBLIC_URL + name, method="HEAD"), timeout=10) as response:
            if int(response.headers.get("Content-Length", 0)) != (public / name).stat().st_size:
                raise ValueError(f"The local dashboard is not serving the new {name}")


def is_collecting(worker):
    try:
        pid = int((worker / "collect.pid").read_text())
        actual = Path(f"/proc/{pid}")
        return (actual / "cwd").resolve() == worker and b"district_collect.py" in (actual / "cmdline").read_bytes()
    except (OSError, ValueError):
        return False


def collection_state(worker):
    summaries = {}
    for year in YEARS:
        summary = worker / "staged" / str(year) / "summary.json"
        if summary.is_file():
            summaries[year] = read_json(summary)
    return summaries


def start_collection(worker, years, limit):
    command = [sys.executable, "-u", "district_collect.py", "--input", "cache/district", "--output", "staged",
               "--max-scenes", str(limit), "--years", *map(str, years)]
    with (worker / "collect-followup.log").open("a") as log:
        process = subprocess.Popen(command, cwd=worker, stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True)
    (worker / "collect.pid").write_text(f"{process.pid}\n")
    print(f"Started collector PID {process.pid} for {years} with up to {limit} scenes per summer", flush=True)


def make_snapshot(worker, public, summaries):
    run = worker / "publication" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run.mkdir(parents=True)
    published = run / "candidate"
    args = [sys.executable, "-u", "district_publish.py", "--aoi", "cache/district/aoi.geojson",
            "--cache", "staged/composites", "--cache", "cache/district", "--model", "inputs/forest-model.joblib",
            "--model-manifest", "inputs/pilot-model-manifest.json", "--reference", "reference/worldcover-2021.json",
            "--output", str(published)]
    with (run / "publish.log").open("w") as log:
        subprocess.run(args, cwd=worker, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, check=True)
    previous = read_json(required_file(public, "manifest.json"))
    current = verify(published, previous)
    reference_cache = worker / "reference" / "hansen"
    if reference_cache.is_dir():
        score_path = published / "hansen-agreement.json"
        try:
            compare = [sys.executable, "-u", "district_hansen.py", "--loss", str(published / current["loss_raster"]),
                       "--cache", str(reference_cache), "--output", str(score_path)]
            with (run / "hansen.log").open("w") as log:
                subprocess.run(compare, cwd=worker, stdin=subprocess.DEVNULL, stdout=log,
                               stderr=subprocess.STDOUT, check=True, timeout=120)
            current["hansen"] = [read_json(score_path)]
            current["hansen_comparison"] = score_path.name
            current["hansen_report"] = score_path.name
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print(f"Hansen comparison unavailable for this snapshot. {error}", flush=True)
    sample_script = worker / "validation_sample.py"
    if sample_script.is_file():
        sample = published / "validation-points.csv"
        private = run / "private"
        private.mkdir(mode=0o700)
        key = private / "validation-key.csv"
        command = [sys.executable, "-u", str(sample_script), "--data", str(published),
                   "--sample", str(sample), "--key", str(key)]
        try:
            with (run / "validation-sample.log").open("w") as log:
                subprocess.run(command, cwd=worker, stdin=subprocess.DEVNULL, stdout=log,
                               stderr=subprocess.STDOUT, check=True, timeout=60)
            key.chmod(0o600)
            with sample.open() as stream:
                reader = csv.DictReader(stream)
                points = list(reader)
            if "predicted_loss" in (reader.fieldnames or []) or len({point["id"] for point in points}) != 80:
                raise ValueError("Unexpected blinded sample format")
            current["validation_sample"] = sample.name
            current["validation_sample_points"] = len(points)
            current["validation_sample_generated_from"] = current["generated_at"]
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            sample.unlink(missing_ok=True)
            print(f"Blinded validation sample unavailable for this snapshot. {error}", flush=True)
    current["worker_collection"] = summaries
    save_json(published / "manifest.json", current)
    exchange(public, published)
    try:
        verify_http(public, current)
    except (OSError, ValueError):
        exchange(public, published)
        raise
    previous_path = run / "previous-publication"
    published.rename(previous_path)
    print(f"Published {current['mode']} with {current['paired_2018_2025_pct']:.3f}% paired coverage; "
          f"previous publication retained at {previous_path}", flush=True)


def run(worker, public, deadline):
    store = worker / "overnight-state.json"
    state = read_json(store) if store.is_file() else dict(retried=[], supplemental=[], attempted={})
    while True:
        summaries = collection_state(worker)
        running = is_collecting(worker)
        reached_deadline = datetime.now(timezone.utc) >= deadline
        finished_years = set(summaries)
        available_pair = {2018, 2025} <= finished_years
        missing = [year for year in YEARS if year not in summaries]
        signature = ",".join(f"{year}:{item['valid_pixels']}:{item.get('max_scenes', 10)}"
                             for year, item in sorted(summaries.items()))
        previous = read_json(required_file(public, "manifest.json"))
        previous_summaries = {int(year): summary for year, summary in previous.get("worker_collection", {}).items()}
        milestone = (not previous_summaries or (2022 in summaries and 2022 not in previous_summaries)
                     or (not missing and len(previous_summaries) < len(YEARS))
                     or not running or reached_deadline)
        if (available_pair and milestone and summaries != previous_summaries
                and state["attempted"].get(signature, 0) < 2):
            state["attempted"][signature] = state["attempted"].get(signature, 0) + 1
            save_json(store, state)
            try:
                make_snapshot(worker, public, summaries)
            except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
                print(f"Snapshot held. Existing district publication remains in place. {error}", flush=True)
        if reached_deadline:
            print(f"Deadline reached; completed summers {sorted(finished_years)}", flush=True)
            return
        missing_attempt = [year for year in missing if year not in state["retried"]]
        deeper = [year for year in YEARS if year in summaries and summaries[year]["coverage_pct"] < 98.5
                  and summaries[year].get("max_scenes", 10) < 22 and year not in state["supplemental"]]
        if not running and missing_attempt:
            start_collection(worker, missing_attempt, 10)
            state["retried"].extend(missing_attempt)
            save_json(store, state)
        elif not running and deeper:
            start_collection(worker, deeper, 22)
            state["supplemental"].extend(deeper)
            save_json(store, state)
        elif not running and (not available_pair or summaries == previous_summaries
                              or state["attempted"].get(signature, 0) >= 2):
            print(f"Publisher finished with summaries for {sorted(finished_years)}", flush=True)
            return
        time.sleep(45)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deadline", required=True, type=datetime.fromisoformat)
    args = parser.parse_args()
    if args.deadline.tzinfo is None:
        parser.error("The deadline must include a UTC offset")
    worker = Path(__file__).resolve().parent
    public = worker.parents[1] / "web" / "data" / "forest" / "district"
    with (worker / "overnight.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        print(f"District publication monitor started with deadline {args.deadline.isoformat()}", flush=True)
        run(worker, public, args.deadline)


if __name__ == "__main__":
    main()
