"""Select compact calibrated candidates, then evaluate once on a fresh geographic holdout."""

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

import numpy as np

from ml.audit_holdout import agreement_by_group, threshold_statistics
from ml.data import FEATURES, TEMPORAL_FEATURES
from ml.infer import predict_scores
from ml.train import check_split_groups, metrics, ranking_curve, write_json

SEED = 20261206
CANDIDATES = (
    ("spectral-15", False, 120, 15, .07, 2),
    ("texture-15", True, 120, 15, .07, 2),
    ("texture-31", True, 150, 31, .06, 3),
)


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def read_dataset(path, expected_split):
    with np.load(path, allow_pickle=False) as source:
        dataset = {key: source[key] for key in ("x", "y", "group", "split", "year")}
        metadata = json.loads(str(source["metadata"]))
    if set(dataset["split"]) != expected_split:
        raise ValueError(f"{path}: expected only the configured split(s) {sorted(expected_split)}")
    return dataset, metadata


def logits(score):
    value = np.clip(score, 1e-6, 1 - 1e-6)
    return (np.log(value) - np.log1p(-value)).reshape(-1, 1)


def scored(labels, score, threshold):
    result = metrics(labels, score, threshold)
    error = float(np.square(score - labels).mean())
    prevalence = float(labels.mean())
    bins = np.minimum(np.floor(10 * score).astype("int64"), 9)
    residual_sums = np.bincount(bins, weights=score - labels, minlength=10)
    return dict(**result, brier=round(error, 6), prevalence_only_brier=round(prevalence * (1 - prevalence), 6),
                mean_score=round(float(score.mean()), 6), weak_label_prevalence=round(prevalence, 6),
                calibration_error_10_bins=round(float(np.abs(residual_sums).sum() / labels.size), 6))


def require_classes(labels, split):
    if not 0 < labels.sum() < labels.size:
        raise ValueError(f"{split} needs both reference classes")


def split_validation(groups):
    unique, inverse = np.unique(groups, axis=0, return_inverse=True)
    if len(unique) < 4:
        raise ValueError("Need at least four validation blocks for separate calibration and selection")
    sampled = np.random.default_rng(SEED).permutation(len(unique))
    calibration = np.isin(inverse, sampled[:len(unique) // 2])
    return calibration, ~calibration


def calibration_score(model, features):
    raw = model["classifier"].predict_proba(features[:, :model["width"]])[:, 1]
    return raw, model["calibrator"].predict_proba(logits(raw))[:, 1]


def fit(args):
    import joblib
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from threadpoolctl import threadpool_limits

    dataset, metadata = read_dataset(args.dataset, {0, 1})
    check_split_groups(dataset)
    task, feature_names = metadata["task"], metadata["features"]
    if task == "loss" and np.max(dataset["year"]) > 2023:
        raise ValueError("This experiment reserves 2024 and 2025 change years for fresh evaluation")
    spectral = FEATURES if task == "cover" else TEMPORAL_FEATURES
    if tuple(feature_names[:len(spectral)]) != spectral or len(feature_names) <= len(spectral):
        raise ValueError("Expected the original spectral feature prefix followed by neighborhood features")
    x, y, group = (dataset[name] for name in ("x", "y", "group"))
    learning = dataset["split"] == 0
    validation = ~learning
    calibration, selection = split_validation(group[validation])
    fitting_x, fitting_y = x[learning], y[learning]
    valid_x, valid_y = x[validation], y[validation]
    for labels, name in ((fitting_y, "train"), (valid_y[calibration], "calibration"), (valid_y[selection], "selection")):
        require_classes(labels, name)
    args.output.mkdir(parents=True, exist_ok=False)
    sample_weight = np.where(fitting_y, np.sqrt((fitting_y.size - fitting_y.sum()) / fitting_y.sum()), 1)
    records, selected, ordering = {}, None, None
    with threadpool_limits(limits=4):
        for name, texture, iterations, leaves, rate, regularizer in CANDIDATES:
            started = perf_counter()
            width = x.shape[1] if texture else len(spectral)
            config = dict(max_iter=iterations, max_leaf_nodes=leaves, learning_rate=rate,
                          l2_regularization=regularizer, early_stopping=False, random_state=SEED)
            classifier = HistGradientBoostingClassifier(**config)
            classifier.fit(fitting_x[:, :width], fitting_y, sample_weight=sample_weight)
            raw = classifier.predict_proba(valid_x[:, :width])[:, 1]
            calibrator = LogisticRegression(C=10, random_state=SEED).fit(logits(raw[calibration]), valid_y[calibration])
            score = calibrator.predict_proba(logits(raw[selection]))[:, 1]
            thresholds, _, f1s, ap = ranking_curve(valid_y[selection], score)
            best = int(f1s.argmax())
            threshold = float(thresholds[best])
            record = dict(parameters=config, n_features=width, validation=scored(valid_y[selection], score, threshold),
                          raw_validation_brier=round(float(np.square(raw[selection] - valid_y[selection]).mean()), 6),
                          model_fit_seconds=round(perf_counter() - started, 3),
                          sigmoid_slope=float(calibrator.coef_[0, 0]), threshold=threshold)
            records[name] = record
            selection_key = (ap, float(f1s[best]), -width, -leaves)
            if ordering is None or selection_key > ordering:
                ordering = selection_key
                selected = dict(task=task, name=name, features=feature_names[:width], width=width,
                                classifier=classifier, calibrator=calibrator, threshold=threshold)
            print(f'{task} {name}: AP={ap:.4f}, F1={f1s[best]:.4f}, {record["model_fit_seconds"]:.3f}s', flush=True)

    path = args.output / "candidate.joblib"
    joblib.dump(selected, path, compress=3)
    split_groups = dict(train=group[learning], calibration=group[validation][calibration],
                        selection=group[validation][selection])
    result = dict(task=task, scope=metadata["scope"], crs=metadata["crs"], reference=metadata["reference"],
                  reference_key=metadata["reference_key"], feature_order=feature_names,
                  development_years=np.unique(dataset["year"]).astype(int).tolist(),
                  development_sha256=sha256(args.dataset),
                  frozen_at=datetime.now(timezone.utc).isoformat(),
                  selection_rule="Maximize AP on selection blocks, then F1 and smaller feature/leaf counts. "
                                 "The operating threshold maximizes F1 on those same selection blocks.",
                  calibration_method="Unweighted sigmoid fit on spatial blocks disjoint from fitting and selection blocks",
                  seed=SEED, candidates=records, winner=selected["name"], chosen_model_sha256=sha256(path),
                  chosen_model_bytes=path.stat().st_size,
                  groups={key: np.unique(value, axis=0).tolist() for key, value in split_groups.items()})
    write_json(args.output / "selection.json", result)


def paired_f1_change(labels, candidate, baseline, groups, draws=5000):
    first, second = [agreement_by_group(labels, predicted, groups) for predicted in (candidate, baseline)]
    n = len(first)
    if n < 2:
        return None
    weights = np.random.default_rng(SEED).multinomial(n, np.full(n, 1 / n), size=draws)
    differences = threshold_statistics(weights @ first)["f1"] - threshold_statistics(weights @ second)["f1"]
    defined = differences[np.isfinite(differences)]
    return dict(spatial_blocks=n, defined_replicates=int(defined.size),
                interval=np.quantile(defined, (.025, .975)).round(6).tolist() if defined.size else None)


def load_frozen(directory):
    import joblib

    selection = json.loads((directory / "selection.json").read_text())
    path = directory / "candidate.joblib"
    if sha256(path) != selection["chosen_model_sha256"]:
        raise ValueError("Candidate weights differ from the frozen selection")
    return joblib.load(path), selection


def compare_gates(args, test, metadata, models, new_groups):
    cover_candidate, cover_selection = load_frozen(args.cover_frozen)
    cover_published = json.loads(args.published_cover.read_text())
    cover_used = {tuple(group) for fold in cover_selection["groups"].values() for group in fold}
    with np.load(args.prior_cover_dataset, allow_pickle=False) as earlier:
        cover_used.update(map(tuple, earlier["group"]))
    if cover_used & new_groups or cover_selection["crs"] != metadata["crs"]:
        raise ValueError("Cover gates require matching CRS and separate evaluation blocks")
    # The loss feature vectors already contain both before-summer feature families.
    gates = {}
    for name, cover in (("candidate", cover_candidate), ("published", cover_published)):
        columns = [metadata["features"].index(f"before_{feature}") for feature in cover["features"]]
        before = test["x"][:, columns]
        score = calibration_score(cover, before)[1] if name == "candidate" else predict_scores(cover, before)
        gates[name] = score >= cover["threshold"]
    output = {}
    predictions = {}
    for name, (score, threshold) in models.items():
        adjusted = np.where(gates[name], score, 0)
        predictions[name] = adjusted >= threshold
        output[name] = dict(kept=int(gates[name].sum()), kept_positives=int(test["y"][gates[name]].sum()),
                            metrics=metrics(test["y"], adjusted, threshold))
    output["paired_f1_difference_2km_percentile_interval"] = paired_f1_change(
        test["y"], predictions["candidate"], predictions["published"], test["group"])
    return output


def evaluate(args):
    from threadpoolctl import threadpool_limits

    if args.output.exists():
        raise ValueError("The external check has already been recorded at this path")
    model, selection = load_frozen(args.frozen)
    test, metadata = read_dataset(args.holdout, {2})
    if metadata["crs"] != selection["crs"] or metadata["reference_key"] != selection["reference_key"]:
        raise ValueError("Expected matching CRS and weak-reference definition")
    if metadata["features"] != selection["feature_order"]:
        raise ValueError("Holdout feature ordering differs from the prepared training design")
    earlier_groups = {tuple(group) for fold in selection["groups"].values() for group in fold}
    with np.load(args.prior_dataset, allow_pickle=False) as earlier:
        earlier_groups.update(map(tuple, earlier["group"]))
    new_groups = set(map(tuple, test["group"]))
    if earlier_groups & new_groups:
        raise ValueError("External evaluation shares earlier spatial groups")
    if model["task"] != metadata["task"] or (model["task"] == "loss" and np.min(test["year"]) < 2024):
        raise ValueError("Expected fresh holdout for the declared task and years")
    x, y = test["x"], test["y"]
    require_classes(y, "external holdout")
    legacy = json.loads(args.published.read_text())
    spectral_width = len(legacy["features"])
    if legacy["task"] != model["task"] or metadata["features"][:spectral_width] != legacy["features"]:
        raise ValueError("Published baseline does not accept the held-out spectral features")

    started = perf_counter()
    with threadpool_limits(limits=4):
        raw, calibrated = calibration_score(model, x)
    candidate_seconds = perf_counter() - started
    started = perf_counter()
    legacy_score = predict_scores(legacy, x[:, :spectral_width])
    baseline_seconds = perf_counter() - started
    models = {"candidate": (calibrated, model["threshold"]), "published": (legacy_score, legacy["threshold"])}
    by_year = {}
    for year in np.unique(test["year"]):
        subset = test["year"] == year
        by_year[int(year)] = {name: scored(y[subset], score[subset], threshold)
                             for name, (score, threshold) in models.items()}

    delta = paired_f1_change(y, calibrated >= model["threshold"], legacy_score >= legacy["threshold"], test["group"])
    result = dict(
        task=model["task"], scope=metadata["scope"], reference=metadata["reference"],
        holdout_sha256=sha256(args.holdout), published_sha256=sha256(args.published),
        evaluated_at=datetime.now(timezone.utc).isoformat(), holdout_spatial_blocks=len(new_groups),
        disjoint_from_development_and_original_blocks=True, published_model_bytes=args.published.stat().st_size,
        selection={key: value for key, value in selection.items() if key != "groups"},
        holdout_tiles=metadata["tiles"], holdout_scene_ids=metadata["sentinel_scene_ids"],
        aggregate={name: scored(y, score, threshold) for name, (score, threshold) in models.items()},
        candidate_unadjusted_brier=round(float(np.square(raw - y).mean()), 6),
        holdout_model_seconds=dict(candidate=round(candidate_seconds, 4), published=round(baseline_seconds, 4)),
        paired_f1_difference_2km_percentile_interval=delta, by_year=by_year,
        interpretation="External agreement with mapped weak labels, conditional on the declared target sampling. "
                       "Calibration and absolute metrics do not establish independent forest-loss accuracy.",
    )
    gate_paths = (args.cover_frozen, args.published_cover, args.prior_cover_dataset)
    if any(gate_paths):
        if not all(gate_paths) or model["task"] != "loss":
            raise ValueError("Gate comparison needs both cover models and the prior cover dataset")
        with threadpool_limits(limits=4):
            result["cover_gated_comparison"] = compare_gates(args, test, metadata, models, new_groups)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, result)
    print(json.dumps(result["aggregate"], indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="stage", required=True)
    fitting = sub.add_parser("fit")
    fitting.add_argument("--dataset", type=Path, required=True)
    fitting.add_argument("--output", type=Path, required=True)
    external = sub.add_parser("evaluate")
    for name in ("holdout", "frozen", "published", "prior-dataset", "output"):
        external.add_argument(f"--{name}", type=Path, required=True)
    for name in ("cover-frozen", "published-cover", "prior-cover-dataset"):
        external.add_argument(f"--{name}", type=Path)
    args = parser.parse_args()
    (fit if args.stage == "fit" else evaluate)(args)


if __name__ == "__main__":
    main()
