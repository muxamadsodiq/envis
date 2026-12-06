"""Prepare a compact DISFOR event feature table on the data server."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import polars as pl
from shapely import from_wkb

from ml.cause_features import AGENTS, BANDS, adjacent_summers, event_features, near_event, summers

SOURCE = "https://huggingface.co/datasets/JR-DIGITAL/DISFOR"


def group_sites(sites):
    """Merge spatial blocks whenever a documented event cluster crosses them."""
    parent = {}

    def root(block):
        while block in parent:
            block = parent[block]
        return block

    by_cluster = {}
    for site in sites:
        block = site["block"]
        cluster = site["cluster"]
        if cluster is not None:
            anchor = by_cluster.setdefault(cluster, block)
            source, destination = root(block), root(anchor)
            if source != destination:
                parent[source] = destination
    return [":".join(map(str, root(site["block"]))) for site in sites]


def prepare(directory, nearby=False, adjacent=False):
    samples = pl.read_parquet(directory / "samples.parquet")
    metadata = {row["sample_id"]: row for row in samples.iter_rows(named=True)
                if str(row["confidence"]).lower() == "high"}
    labels = pl.read_parquet(directory / "labels.parquet").sort(["sample_id", "start"])
    labels_by_sample = defaultdict(list)
    for row in labels.iter_rows(named=True):
        if row["sample_id"] in metadata and row["start"] is not None:
            labels_by_sample[row["sample_id"]].append(row)

    selected = {}
    for sample_id, rows in labels_by_sample.items():
        for row in rows:
            cause = AGENTS.get(row["label"])
            year = row["start"].year
            if cause is None or year not in range(2017, 2024):
                continue
            # Avoid assigning a single cause to plots with a competing change
            # between the two observation seasons, including salvage.
            day = row["start"].date()
            windows = near_event(day) if nearby else adjacent_summers(day) if adjacent else summers(year)
            if windows is None:
                continue
            before, after = windows
            competing = any(
                before[0] <= other["start"].date() <= after[1]
                and other["label"] >= 200 and AGENTS.get(other["label"]) != cause
                for other in rows
            )
            if not competing:
                selected[sample_id] = row
                break

    pixels = pl.scan_parquet(directory / "pixel_data.parquet").filter(
        pl.col("sample_id").is_in(list(selected)), pl.col("SCL").is_in([4, 5, 6])
    )
    if not nearby:
        pixels = pixels.filter(pl.col("timestamps").dt.month().is_between(7, 8))
    pixels = pixels.select("sample_id", "timestamps", "SCL", *BANDS).collect()
    observations = defaultdict(list)
    for sample_id, stamp, scl, *bands in pixels.iter_rows():
        observations[sample_id].append((stamp, scl, [value * 0.0001 for value in bands]))

    features = []
    omitted = Counter()
    for sample_id, label in selected.items():
        year = label["start"].year
        cause = AGENTS[label["label"]]
        day = label["start"].date()
        result = event_features(observations[sample_id], year, event_day=day if nearby else None,
                                windows=adjacent_summers(day) if adjacent else None)
        if result is None:
            omitted[cause] += 1
            continue
        values, dates = result
        site = metadata[sample_id]
        point = from_wkb(site["geometry"])
        cluster = site["cluster_id"]
        features.append({
            "id": str(sample_id), "label": cause, "source_agent": label["label"],
            "event_year": year, "event_date": day.isoformat(), "longitude": point.x, "latitude": point.y,
            "cluster": str(cluster) if cluster is not None else None,
            "block": (int(point.x // 2), int(point.y // 2)),
            "sample_campaign": site["dataset"], "source_detail": site["source_description"],
            "dates": dates, "features": values,
        })
    for site, group in zip(features, group_sites(features), strict=True):
        site["group"] = group
    return {
        "source": SOURCE, "license": "EUPL-1.2", "features": features,
        "high_confidence_only": True, "omitted_for_clear_dates": dict(omitted),
        "plot_counts": dict(Counter(row["label"] for row in features)),
        "spatial_groups": len({row["group"] for row in features}),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--near-event", action="store_true")
    parser.add_argument("--adjacent-summers", action="store_true")
    args = parser.parse_args()
    result = prepare(args.directory, args.near_event, args.adjacent_summers)
    name = "disfor-near-features.json" if args.near_event else (
        "disfor-adjacent-features.json" if args.adjacent_summers else "disfor-features.json")
    output = args.directory / name
    output.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    print(output, result["plot_counts"], result["spatial_groups"], flush=True)
