"""Audit frozen model agreement on the original spatial holdout records."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from ml.infer import predict_scores
from ml.train import fraction, metrics, write_json

SEED = 42


def agreement_by_group(labels, predicted, groups):
    """Return each projected group's TN, FP, FN and TP counts."""
    unique, indices = np.unique(groups, return_inverse=True, axis=0)
    counts = np.zeros((len(unique), 4), dtype="int64")
    cell = 2 * labels.astype("uint8") + predicted
    np.add.at(counts, (indices, cell), 1)
    return counts


def threshold_statistics(counts):
    tn, fp, fn, tp = counts.T
    positives, negatives = tp + fn, tn + fp
    both_classes = (positives > 0) & (negatives > 0)

    def rate(numerator, denominator):
        return np.divide(numerator, denominator, out=np.full(denominator.shape, np.nan),
                         where=both_classes & (denominator > 0))

    precision = rate(tp, tp + fp)
    recall = rate(tp, positives)
    return dict(precision=precision, recall=recall, f1=rate(2 * tp, 2 * tp + fp + fn),
                balanced_accuracy=(recall + rate(tn, negatives)) / 2)


def bootstrap_intervals(block_counts, draws, seed):
    """Resample equally by block and pool all observations in selected blocks."""
    size = len(block_counts)
    if size < 2:
        return None
    rng = np.random.default_rng(seed)
    repeat_counts = rng.multinomial(size, np.full(size, 1 / size), size=draws)
    estimates = threshold_statistics(repeat_counts @ block_counts)
    intervals = {}
    for name, values in estimates.items():
        defined = values[np.isfinite(values)]
        interval = np.quantile(defined, (.025, .975)).round(6).tolist() if defined.size else None
        intervals[name] = dict(interval=interval, defined_replicates=int(defined.size))
    return intervals


def summarize_subset(labels, scores, groups, threshold):
    summary = metrics(labels, scores, threshold)
    counts = agreement_by_group(labels, scores >= threshold, groups)
    positive_counts = counts[:, 2:].sum(axis=1)
    prevalence = fraction(summary["positives"], summary["n"])
    accuracy = fraction(summary["negatives"], summary["n"])
    specificity = fraction(summary["tn"], summary["negatives"])
    recall = summary["recall"]
    balanced = round((recall + specificity) / 2, 6) if recall is not None and specificity is not None else None
    largest_share = fraction(int(positive_counts.max()), summary["positives"]) if summary["positives"] else None
    return dict(**summary, positive_prevalence=prevalence, always_negative_accuracy=accuracy,
                prevalence_ap_baseline=prevalence, balanced_accuracy=balanced,
                spatial_blocks=int(len(counts)), positive_blocks=int(np.count_nonzero(positive_counts)),
                largest_positive_block_share=largest_share)


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def audit_model(task, paths, reference, draws, cover_paths=None):
    dataset_path, model_path = paths
    dataset_digest = sha256(dataset_path)
    if dataset_digest != reference["dataset_sha256"]:
        raise ValueError(f"{task}: audit must use the prepared dataset from the reported model")
    model = json.loads(model_path.read_text())
    if model["task"] != task or model["threshold"] != reference["threshold"]:
        raise ValueError(f"{task}: model artifact differs from the reported operating point")
    with np.load(dataset_path, allow_pickle=False) as data:
        metadata = json.loads(str(data["metadata"]))
        if model["features"] != metadata["features"]:
            raise ValueError(f"{task}: feature ordering differs from the prepared dataset")
        test = data["split"] == 2
        features = data["x"][test]
        labels, groups, years = data["y"][test], data["group"][test], data["year"][test]
    scores = predict_scores(model, features)
    threshold = model["threshold"]
    summary = summarize_subset(labels, scores, groups, threshold)
    if any(summary[key] != reference["test"][key] for key in ("n", "tp", "fp", "fn", "tn")):
        raise ValueError(f"{task}: portable model does not reproduce the reported test confusion matrix")
    predicted = scores >= threshold
    blocks = {}
    for factor in (1, 2):
        counts = agreement_by_group(labels, predicted, groups // factor)
        blocks[str(2000 * factor)] = dict(spatial_blocks=int(len(counts)),
                                          positive_blocks=int(np.count_nonzero(counts[:, 2:].sum(axis=1))),
                                          intervals=bootstrap_intervals(counts, draws, SEED))
    fine_counts = agreement_by_group(labels, predicted, groups)
    left_out_f1 = threshold_statistics(fine_counts.sum(axis=0) - fine_counts)["f1"]
    defined_f1 = left_out_f1[np.isfinite(left_out_f1)]
    block_omission_range = ([round(float(defined_f1.min()), 6), round(float(defined_f1.max()), 6)]
                            if defined_f1.size else None)
    by_year = {str(year): summarize_subset(labels[years == year], scores[years == year],
                                          groups[years == year], threshold) for year in np.unique(years)}
    without_year = {}
    if len(by_year) > 1:
        for year in np.unique(years):
            keep = years != year
            score = metrics(labels[keep], scores[keep], threshold)
            without_year[str(year)] = {key: score[key] for key in ("n", "positives", "precision", "recall", "f1",
                                                                  "average_precision")}
    result = dict(reference=reference["reference"], model_sha256=sha256(model_path), dataset_sha256=dataset_digest,
                  threshold=threshold, aggregate=summary, support_by_year=by_year, leaving_out_year=without_year,
                  leaving_out_one_2km_block_f1_range=block_omission_range, spatial_resampling=blocks)
    if cover_paths is not None:
        cover_dataset, cover_model = cover_paths
        cover = json.loads(cover_model.read_text())
        with np.load(cover_dataset, allow_pickle=False) as reference_cover:
            cover_crs = json.loads(str(reference_cover["metadata"]))["crs"]
            cover_used = reference_cover["group"][reference_cover["split"] != 2]
        if cover_crs != metadata["crs"] or set(map(tuple, groups)) & set(map(tuple, cover_used)):
            raise ValueError("Deployed gate audit needs a common CRS and disjoint holdout groups")
        before_features = [f"before_{name}" for name in cover["features"]]
        if model["features"][:len(before_features)] != before_features:
            raise ValueError("Before-summer features do not match the deployed cover input")
        gate = predict_scores(cover, features[:, :len(before_features)]) >= cover["threshold"]
        gated_scores = np.where(gate, scores, -1)
        gated = summarize_subset(labels, gated_scores, groups, threshold)
        result["deployed_cover_gate"] = dict(
            interpretation="Thresholded diagnostic for the published cover-gated loss layer, "
                           "evaluated on the same partial district weak-label test records.",
            cover_threshold=cover["threshold"], loss_threshold=threshold,
            kept_samples=int(gate.sum()), kept_positives=int(labels[gate].sum()),
            additional_false_negatives=gated["fn"] - summary["fn"],
            aggregate=gated,
            support_by_year={str(year): summarize_subset(labels[years == year], gated_scores[years == year],
                                                         groups[years == year], threshold)
                             for year in np.unique(years)},
            intervals_2km=bootstrap_intervals(agreement_by_group(labels, gated_scores >= threshold, groups),
                                              draws, SEED),
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=Path("web/data/model-report.json"))
    parser.add_argument("--cover-dataset", type=Path, default=Path("ml/cache/cover.npz"))
    parser.add_argument("--loss-dataset", type=Path, default=Path("ml/cache/loss-impact.npz"))
    parser.add_argument("--artifacts", type=Path, default=Path("ml/artifacts"))
    parser.add_argument("--output", type=Path, default=Path("ml/artifacts/holdout-audit.json"))
    parser.add_argument("--draws", type=int, default=5000)
    args = parser.parse_args()
    if args.draws < 1 or args.output.resolve() == args.report.resolve():
        parser.error("Use at least one draw and provide a separate audit output from the model report")
    report = json.loads(args.report.read_text())
    audit = dict(
        scope=report["scope"],
        metric_interpretation="Agreement with mapped weak labels on the original test blocks.",
        resampling_method="95% percentile intervals, resampling whole fixed 2 km blocks or grouped 4 km cells. "
                          "All samples and years in each selected cluster are retained. "
                          "Replicates with undefined metrics are excluded from that metric's interval.",
        resampling_limit="Existing blocks represent partial Bo‘stonliq coverage. "
                         "Remaining spatial dependence and mapped-label errors are unmodelled.",
        draws=args.draws, seed=SEED, manualValidation=report["manualValidation"],
    )
    cover_paths = args.cover_dataset, args.artifacts / "cover.json"
    loss_paths = args.loss_dataset, args.artifacts / "loss.json"
    audit["cover"] = audit_model("cover", cover_paths, report["cover"], args.draws)
    audit["loss"] = audit_model("loss", loss_paths, report["loss"], args.draws, cover_paths=cover_paths)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, audit)


if __name__ == "__main__":
    main()
