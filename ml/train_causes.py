"""Fit a small cause classifier and report spatially held-out CPU metrics."""

import argparse
from collections import Counter
import json
from pathlib import Path
import platform
from time import perf_counter

import joblib
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import StratifiedGroupKFold

from ml.cause_features import CLASSES, FEATURES

SPECTRAL = tuple(name for name in FEATURES if name.endswith(("_nbr", "_ndmi")))
FIRE_SIGNAL = "firms_near_event"


def evidence_prediction(features, firms_match, model_prediction):
    if firms_match and features["drop_nbr"] >= 0.18:
        return "fire"
    return model_prediction


def metrics(expected, predicted, *, require_negatives=False):
    expected, predicted = np.asarray(expected), np.asarray(predicted)
    output = {}
    for cause in CLASSES:
        relevant, selected = expected == cause, predicted == cause
        actual, calls = int(relevant.sum()), int(selected.sum())
        correct = int((relevant & selected).sum())
        has_controls = not require_negatives or actual < len(expected)
        output[cause] = {
            "reference_count": actual, "prediction_count": calls, "true_positive": correct,
            "precision": correct / calls if actual and calls and has_controls else None,
            "recall": correct / actual if actual else None,
            "f1": 2 * correct / (actual + calls) if actual and has_controls else None,
        }
    return output


def matrix(rows, names=FEATURES):
    return np.array([[float(bool(row.get("firms_match"))) if name == FIRE_SIGNAL
                      else row["features"][name] for name in names] for row in rows])


def new_model():
    return RandomForestClassifier(
        n_estimators=120, max_depth=9, min_samples_leaf=4,
        class_weight="balanced", random_state=51, n_jobs=2,
    )


def fit(training, local, feature_names=FEATURES):
    start = perf_counter()
    rows = training["features"]
    values = matrix(rows, feature_names)
    labels = np.array([row["label"] for row in rows])
    groups = np.array([row["group"] for row in rows])
    event_keys = [(row["cluster"] or "plot-" + row["id"], row["event_year"], row["label"])
                  for row in rows]
    sizes = Counter(event_keys)
    weights = np.array([1 / sizes[key] for key in event_keys])
    estimates = np.empty((len(rows), len(CLASSES)))
    cv = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=51)
    split_report = []
    for train, test in cv.split(values, labels, groups):
        assert not (set(groups[train]) & set(groups[test]))
        model = new_model()
        model.fit(values[train], labels[train], sample_weight=weights[train])
        assert list(model.classes_) == list(CLASSES)
        estimates[test] = model.predict_proba(values[test])
        split_report.append(dict(sorted(Counter(labels[test]).items())))

    by_event = {}
    for key, probs, row in zip(event_keys, estimates, rows, strict=True):
        by_event.setdefault(key, []).append((probs, row))
    event_predictions = []
    evidence_predictions = []
    for event in by_event.values():
        prediction = CLASSES[np.argmax(np.mean([probs for probs, _ in event], axis=0))]
        event_predictions.append(prediction)
        corroborated = any(evidence_prediction(row["features"], row.get("firms_match"), prediction) == "fire"
                           for _, row in event)
        evidence_predictions.append("fire" if corroborated else prediction)
    cv_seconds = perf_counter() - start
    start = perf_counter()
    model = new_model()
    model.fit(values, labels, sample_weight=weights)
    fit_seconds = perf_counter() - start
    local_rows = [row for row in local if row.get("features")]
    if local_rows:
        for row, probs in zip(local_rows, model.predict_proba(matrix(local_rows, feature_names)), strict=True):
            row["prediction"] = CLASSES[np.argmax(probs)]
            row["model_scores"] = dict(zip(CLASSES, probs.round(5).tolist()))
            if FIRE_SIGNAL in feature_names:
                row["evidence_prediction"] = evidence_prediction(row["features"], row.get("firms_match"), row["prediction"])
    verified = [row for row in local_rows if row.get("reference_label") in CLASSES]
    return model, {
        "model": "RandomForestClassifier", "host": platform.platform(),
        "fit_seconds": fit_seconds, "validation_seconds": cv_seconds,
        "training_source": training["source"], "feature_names": feature_names,
        "training_plot_counts": dict(Counter(labels)),
        "training_event_counts": dict(Counter(key[2] for key in by_event)),
        "spatial_groups": len(set(groups)), "held_out_fold_plot_counts": split_report,
        "held_out_event_metrics": metrics([key[2] for key in by_event], event_predictions),
        **({"held_out_evidence_metrics": metrics([key[2] for key in by_event], evidence_predictions),
            "bostanliq_evidence_metrics": metrics([r["reference_label"] for r in verified],
                                                 [r["evidence_prediction"] for r in verified], require_negatives=True)}
           if FIRE_SIGNAL in feature_names else {}),
        "bostanliq_event_metrics": metrics([r["reference_label"] for r in verified],
                                         [r["prediction"] for r in verified], require_negatives=True),
        "bostanliq_cases": local,
        "bostanliq_limit": "A few positive reference events are a diagnostic, not district accuracy.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--near-event", action="store_true")
    args = parser.parse_args()
    directory = args.directory
    if args.near_event:
        training = json.loads((directory / "disfor-near-firms.json").read_text())
        local = json.loads((directory / "bostanliq-near-firms.json").read_text())
        training["features"] = [row for row in training["features"] if row["firms_available"]]
        _, optical = fit(training, [dict(row) for row in local], SPECTRAL)
        features = (*SPECTRAL, FIRE_SIGNAL)
        model, report = fit(training, local, features)
        report["spectral_only"] = optical
    else:
        training = json.loads((directory / "disfor-features.json").read_text())
        local = json.loads((directory / "bostanliq-features.json").read_text())
        features = FEATURES
        model, report = fit(training, local)
    suffix = "-near" if args.near_event else ""
    joblib.dump({"model": model, "features": features}, directory / f"forest-cause{suffix}.joblib", compress=3)
    (directory / f"cause-evaluation{suffix}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2), flush=True)
