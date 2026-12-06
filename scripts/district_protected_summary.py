"""Summarize dated forest candidate area inside mapped protected boundaries."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from shapely import STRtree, union_all

from scripts.district_gis import geometries, write_atomic


def zone_totals(patches, zones, years):
    """Measure intersection area in the existing metre-based district grid."""
    shapes = [geometry for _, geometry in patches]
    tree = STRtree(shapes)
    union = union_all([zone for _, zone in zones])
    inside = {}
    totals = {}
    for identifier, zone in [*zones, ("any-protected", union)]:
        by_year = {year: [0, 0.0] for year in years}
        for index in tree.query(zone, predicate="intersects"):
            year, candidate = patches[index]
            area = candidate.area if zone.covers(candidate) else zone.intersection(candidate).area
            if area > 0:
                by_year[year][0] += 1
                by_year[year][1] += area
                if identifier == "any-protected":
                    inside[index] = area
        totals[identifier] = by_year
    outside = {year: [0, 0.0] for year in years}
    for index, (year, candidate) in enumerate(patches):
        remainder = candidate.area - inside.get(index, 0.0)
        if remainder > 1e-6:
            outside[year][0] += 1
            outside[year][1] += remainder
    totals["outside-protected"] = outside
    return {key: {year: {"patches": count, "areaHa": round(area / 10_000, 3)}
                  for year, (count, area) in rows.items()} for key, rows in totals.items()}


def publish(district, context):
    manifest_path = district / "manifest.json"
    before = manifest_path.read_bytes()
    manifest = json.loads(before)
    candidates = district / manifest["loss_geojson"]
    protected = context / "protected-areas.geojson"
    patch_shapes, patches = geometries(candidates)
    zone_shapes, zones = geometries(protected)
    years = sorted(manifest["years"])[1:]
    named = {record["properties"]["osmId"]: record["properties"] for record in zones}
    summary = zone_totals([(f["properties"]["year"], g) for f, g in zip(patches, patch_shapes)],
                          [(f["properties"]["osmId"], g) for f, g in zip(zones, zone_shapes)], years)
    hashes = [sha256(path.read_bytes()).hexdigest() for path in (candidates, protected)]
    if manifest_path.read_bytes() != before:
        raise RuntimeError("District publication changed during the analysis")
    titles = {"any-protected": "All mapped protected areas (union)",
              "outside-protected": "Outside mapped protected areas"}
    rows = []
    for identifier, annual in summary.items():
        zone = named.get(identifier, {})
        name = titles.get(identifier) or zone.get("nameEn") or zone.get("nameUz") or zone.get("name") or identifier
        rows.extend({"year": year, "zoneId": identifier, "zone": name, **value} for year, value in annual.items())
    result = {"districtGeneration": manifest["generated_at"], "candidateSha256": hashes[0], "zoneSha256": hashes[1],
              "source": "OpenStreetMap protected-area boundaries", "sourceUrl": "https://www.openstreetmap.org/copyright",
              "method": "Candidate area is clipped in UTM 42N. A crossing can add one patch to more than one zone. Use the union to count overlapping protected areas once. Figures include original candidates before water screening.",
              "rows": rows}
    csv_path = context / "protected-area-annual.csv"
    temporary = csv_path.with_suffix(f".{uuid4().hex}.tmp")
    with temporary.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=["year", "zoneId", "zone", "patches", "areaHa"])
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(csv_path)
    write_atomic(context / "protected-area-annual.json", result, indent=2)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district", type=Path, default=Path("web/data/forest/district"))
    parser.add_argument("--context", type=Path, default=Path("web/data/forest/context"))
    args = parser.parse_args()
    report = publish(args.district, args.context)
    print(f"{len(report['rows'])} zone/year rows for {report['districtGeneration']}")
