"""Apply dated and seasonal cause models to the versioned district loss layer."""

import argparse
from collections import Counter, defaultdict
from datetime import date
import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
from shapely.geometry import Point
from shapely.strtree import STRtree

from ml.cause_features import event_features, reflectance_features
from ml.collect_district_causes import sites_from_loss
from ml.train_causes import matrix


def scene_series(folder, sites):
    series = defaultdict(lambda: defaultdict(list))
    index = folder / "sites.json"
    if not index.is_file():
        return series
    archived = json.loads(index.read_text())["sites"]
    if archived != [list(site) for site in sites]:
        raise ValueError("Dated samples belong to a different candidate layer")
    for inventory in sorted(folder.glob("*/ready.json")):
        for name in json.loads(inventory.read_text()):
            with np.load(inventory.parent / name) as scene:
                day = date.fromisoformat(str(scene["date"]))
                orbit = str(scene["orbit"])
                if not orbit:
                    continue
                key = (str(scene["tile"]).lstrip("T"), orbit)
                for position, reflectance in zip(scene["positions"], scene["reflectance"], strict=True):
                    series[int(position)][key].append((day, 4, reflectance, name.removesuffix(".npz")))
    return series


def dated_break(series, year):
    """Propose a bracket using a sustained optical drop alone."""
    best = None
    for (tile, orbit), records in series.items():
        by_day = {row[0]: row for row in records}
        days = sorted(by_day)
        for before, after in zip(days[1:-2], days[2:-1]):
            span = (after - before).days
            if span < 2 or span > 25 or after > date(year, 8, 31):
                continue
            anchor = before + (after - before) // 2
            result = event_features([row[:3] for row in by_day.values()], year, event_day=anchor)
            if result is None:
                continue
            indices, dates = result
            if indices["drop_nbr"] < .10 or indices["drop_ndvi"] < .06:
                continue
            # The optical shift must persist across at least two measured
            # post-event acquisitions. FIRMS and model scores never choose dates.
            later = [by_day[date.fromisoformat(value)][2] for value in dates[1]]
            later = np.asarray(later)
            nbr = (later[:, 1] - later[:, 3]) / (later[:, 1] + later[:, 3])
            if int((nbr <= indices["before_nbr"] - .06).sum()) < 2:
                continue
            rank = indices["drop_nbr"] + .5 * indices["drop_ndvi"] - .002 * span
            if best is None or rank > best[0]:
                best = rank, indices, {
                    "date": anchor.isoformat(), "before": before.isoformat(), "after": after.isoformat(),
                    "tile": tile, "orbit": orbit, "counts": list(map(len, dates)),
                    "sceneBefore": by_day[before][3], "sceneAfter": by_day[after][3],
                }
    return None if best is None else best[1:]


def annual_pair(values, year):
    if str(year) in values:
        after = year
    else:
        later = [int(y) for y in values if int(y) > year]
        if not later:
            return None
        after = min(later)
    earlier = [int(y) for y in values if int(y) < year]
    if not earlier:
        return None
    before = max(earlier)
    return reflectance_features(values[str(before)], values[str(after)]), (before, after)


class Hotspots:
    def __init__(self, path):
        records = json.loads(path.read_text())["features"]
        self.rows = [row["properties"] for row in records if row["properties"]["accepted"]
                     and row["properties"]["instrument"] == "VIIRS"]
        self.index = STRtree([Point(r["longitude"], r["latitude"]) for r in self.rows])

    def find(self, lon, lat, day):
        anchor = date.fromisoformat(day)
        point = Point(lon, lat)
        candidates = []
        for i in self.index.query(point.buffer(.007)):
            fire = self.rows[i]
            if abs((date.fromisoformat(fire["date"]) - anchor).days) > 10:
                continue
            distance = 111_195 * np.hypot((fire["longitude"] - lon) * np.cos(np.radians(lat)), fire["latitude"] - lat)
            if distance <= 500:
                candidates.append((float(distance), str(fire["id"]), fire))
        if not candidates:
            return None
        distance, _, fire = min(candidates)
        return {"date": fire["date"], "distanceM": round(distance), "sensor": fire["sensor"]}


def path_contributions(model, values, winners):
    """Decompose the selected class score along the fitted tree paths."""
    values = np.asarray(values, dtype=np.float32)
    total = np.zeros(values.shape, dtype=np.float64)
    baseline = np.zeros(len(values), dtype=np.float64)
    for estimator in model.estimators_:
        tree = estimator.tree_
        counts = tree.value[:, 0, :]
        probability = counts / counts.sum(axis=1, keepdims=True)
        baseline += probability[0, winners]
        active = np.arange(len(values))
        nodes = np.zeros(len(values), dtype=np.intp)
        while len(active):
            split = tree.feature[nodes]
            keep = split >= 0
            active, nodes, split = active[keep], nodes[keep], split[keep]
            child = np.where(values[active, split] <= tree.threshold[nodes],
                             tree.children_left[nodes], tree.children_right[nodes])
            total[active, split] += probability[child, winners[active]] - probability[nodes, winners[active]]
            nodes = child
    return baseline / len(model.estimators_), total / len(model.estimators_)


def predictions(rows, model, names):
    if not rows:
        return
    values = matrix(rows, names)
    scores = model.predict_proba(values)
    winners = np.argmax(scores, axis=1)
    baseline, contributions = path_contributions(model, values, winners)
    for index, (row, probabilities) in enumerate(zip(rows, scores, strict=True)):
        rank = np.argsort(probabilities)
        row["result"]["cause"] = str(model.classes_[winners[index]])
        row["result"]["score"] = round(float(probabilities[winners[index]]), 3)
        row["result"]["margin"] = round(float(probabilities[rank[-1]] - probabilities[rank[-2]]), 3)
        terms = contributions[index]
        top = [i for i in np.argsort(-np.abs(terms))[:3] if abs(terms[i]) >= .005]
        row["result"]["explanation"] = [
            [names[i], round(float(values[index, i]), 3), round(float(terms[i]) * 100, 1)] for i in top
        ]
    np.testing.assert_allclose(baseline + contributions.sum(axis=1), scores[np.arange(len(rows)), winners],
                               atol=1e-9)


def examples(cases, features):
    properties = {f["properties"]["id"]: f["properties"] for f in features}
    picked = {}
    for cause in ("fire", "logging", "natural_degradation"):
        eligible = [(id, row) for id, row in cases.items() if row.get("cause") == cause and row.get("explanation")]
        if eligible:
            # Prefer dated examples with direct thermal evidence for fire and
            # positive optical evidence for the other classes.
            def rank(item):
                id, row = item
                optical = max((term[2] for term in row["explanation"] if term[0] != "firms_near_event"), default=0)
                thermal = any(term[0] == "firms_near_event" and term[1] == 1 and term[2] > 0
                              for term in row["explanation"])
                return (thermal if cause == "fire" else row["method"] == "dated",
                        properties[id]["area"] >= .3, optical, row["score"], properties[id]["area"])
            picked[cause] = max(eligible, key=rank)[0]
    return picked


def build(args):
    release = args.district / "loss.geojson"
    raw = release.read_bytes()
    features = json.loads(raw)["features"]
    manifest = json.loads((args.district / "manifest.json").read_text())
    generation = manifest.get("generated_at")
    composites = json.loads(args.composites.read_text())
    if composites["generation"] != generation:
        raise ValueError("Summer samples were prepared from another forest release")
    sites = sites_from_loss(features)
    series = scene_series(args.scenes, sites)
    hotspots = Hotspots(args.firms)
    recent, seasonal, by_id = [], [], {}
    for index, (id, year, lon, lat) in enumerate(sites):
        result = {"sample": [round(lon, 6), round(lat, 6)]}
        by_id[id] = result
        dated = dated_break(series.get(index, {}), year)
        if dated:
            values, bracket = dated
            match = hotspots.find(lon, lat, bracket["date"])
            result.update(method="dated", evidence=bracket, firms=match,
                          deltaNBR=round(values["drop_nbr"], 3), deltaNDVI=round(values["drop_ndvi"], 3))
            recent.append({"result": result, "features": values, "firms_match": match})
            continue
        season = annual_pair(composites["observations"].get(id, {}), year)
        if season:
            values, dates = season
            result.update(method="seasonal", evidence={"before": dates[0], "after": dates[1]},
                          deltaNBR=round(values["drop_nbr"], 3), deltaNDVI=round(values["drop_ndvi"], 3))
            seasonal.append({"result": result, "features": values})
        else:
            result.update(method="insufficient", reason="No valid paired observations at the sampled location")

    dated_model = joblib.load(args.near_model)
    seasonal_model = joblib.load(args.annual_model)
    predictions(recent, dated_model["model"], dated_model["features"])
    predictions(seasonal, seasonal_model["model"], seasonal_model["features"])
    assert len(by_id) == len(features)
    digest = hashlib.sha256(raw).hexdigest()
    return {
        "districtGeneration": generation, "candidateSha256": digest, "study": args.district.name,
        "counts": dict(Counter(row["method"] for row in by_id.values())),
        "causeCounts": dict(Counter(row["cause"] for row in by_id.values() if "cause" in row)),
        "cases": by_id, "examples": examples(by_id, features),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("district", "scenes", "composites", "firms", "near_model", "annual_model", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    result = build(args)
    temporary = args.output.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, separators=(",", ":")) + "\n")
    temporary.replace(args.output)
    print(result["counts"], result["causeCounts"])
