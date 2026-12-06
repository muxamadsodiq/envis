"""Match dated training and review sites to NASA FIRMS VIIRS country archives."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, timedelta
from io import TextIOWrapper
import json
import math
from pathlib import Path
from urllib.request import urlopen

from shapely.geometry import Point, shape
from shapely.strtree import STRtree

BASE = "https://firms.modaps.eosdis.nasa.gov/data/country/"
COUNTRIES = ("https://raw.githubusercontent.com/nvkelso/natural-earth-vector/"
             "master/geojson/ne_110m_admin_0_countries.geojson")
SENSORS = ("viirs-snpp", "viirs-jpss1")
MAX_DAYS = 10
MAX_METRES = 500
COUNTRY_NAMES = {"Czechia": ("Czechia", "Czech_Republic"),
                 "United Kingdom": ("United_Kingdom", "UnitedKingdom")}


def archive_name(sensor, year, country, names):
    alternatives = COUNTRY_NAMES.get(country, (country.replace(" ", "_"),))
    return next((f"{sensor}_{year}_{name}.csv" for name in alternatives
                 if f"{sensor}_{year}_{name}.csv" in names), None)


def match_rows(rows, folder):
    with urlopen(COUNTRIES, timeout=20) as response:
        nations = json.load(response)["features"]
    boundaries = [shape(nation["geometry"]) for nation in nations]
    index = STRtree(boundaries)
    with urlopen(BASE + "yearly_summary_files.txt", timeout=20) as response:
        names = {item["filename"] for item in csv.DictReader(TextIOWrapper(response))}
    by_file = defaultdict(list)
    for row in rows:
        lon, lat = row.get("longitude", row.get("lon")), row.get("latitude", row.get("lat"))
        point = Point(lon, lat)
        day = date.fromisoformat(row["event_date"])
        nearest = index.query(point, predicate="intersects")
        if not len(nearest):
            nearest = [index.nearest(point)]
        country = nations[nearest[0]]["properties"]["ADMIN"]
        row["firms_country"] = country
        for year in range((day - timedelta(days=MAX_DAYS)).year, (day + timedelta(days=MAX_DAYS)).year + 1):
            for sensor in SENSORS:
                filename = archive_name(sensor, year, country, names)
                if filename:
                    by_file[(sensor, year, filename)].append((row["id"], lon, lat, day))

    def process(item):
        (sensor, year, filename), sites = item
        file = folder / filename
        try:
            if not file.exists():
                with urlopen(f"{BASE}{sensor}/{year}/{filename}", timeout=30) as response:
                    payload = response.read()
                if not payload.startswith(b"latitude,"):
                    return None
                file.write_bytes(payload)
        except OSError as error:
            print(filename, type(error).__name__, flush=True)
            return None
        lookup = defaultdict(list)
        for row_id, lon, lat, day in sites:
            for offset in range(-MAX_DAYS, MAX_DAYS + 1):
                lookup[(day + timedelta(days=offset)).isoformat()].append((row_id, lon, lat, offset))
        matches = {}
        with file.open(newline="") as stream:
            for fire in csv.DictReader(stream):
                nearby = lookup.get(fire["acq_date"], ())
                if not nearby or fire.get("type") != "0" or fire.get("confidence", "").lower() not in {"n", "h"}:
                    continue
                x, y = float(fire["longitude"]), float(fire["latitude"])
                for row_id, lon, lat, offset in nearby:
                    metres = 111_195 * math.hypot((lon - x) * math.cos(math.radians(lat)), lat - y)
                    prior = matches.get(row_id, {}).get("distance_m", MAX_METRES)
                    if metres <= MAX_METRES and metres <= prior:
                        matches[row_id] = {
                            "distance_m": round(metres, 2), "date": fire["acq_date"], "day_offset": offset,
                            "source": filename, "longitude": x, "latitude": y,
                        }
        return [site[0] for site in sites], matches

    covered, matches = set(), {}
    with ThreadPoolExecutor(max_workers=10) as workers:
        for result in workers.map(process, by_file.items()):
            if result is None:
                continue
            ids, found = result
            covered.update(ids)
            for key, match in found.items():
                if match["distance_m"] < matches.get(key, {}).get("distance_m", math.inf):
                    matches[key] = match
    for row in rows:
        row["firms_match"] = matches.get(row["id"])
        row["firms_available"] = row["id"] in covered
    print("matched", len(matches), "with country archive", len(covered), "of", len(rows),
          dict(Counter(row.get("label", "local") for row in rows if row["firms_match"])), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("cache", type=Path)
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    data = json.loads(args.input.read_text())
    match_rows(data if isinstance(data, list) else data["features"], args.cache)
    args.output.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
