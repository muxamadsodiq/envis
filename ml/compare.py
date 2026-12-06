"""Fit a gradient-boosted comparator on exactly the same spatial splits."""

import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from threadpoolctl import threadpool_limits

from ml.train import check_split_groups, metrics, ranking_curve, split_summary, write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.dataset.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    with np.load(args.dataset, allow_pickle=False) as data:
        dataset = {key: data[key] for key in ("x", "y", "split", "year", "group")}
        metadata = json.loads(str(data["metadata"]))
    check_split_groups(dataset)
    split_summary(dataset)
    x, y, fold = (dataset[key] for key in ("x", "y", "split"))
    train, validation, test = (fold == i for i in range(3))
    n = np.count_nonzero(y[train])
    weight = np.sqrt((train.sum() - n) / n)
    params = dict(max_iter=100, max_leaf_nodes=15, learning_rate=.08, l2_regularization=2,
                  early_stopping=False, random_state=42)
    started = perf_counter()
    with threadpool_limits(limits=4):
        model = HistGradientBoostingClassifier(**params)
        model.fit(x[train], y[train], sample_weight=np.where(y[train], weight, 1))
        valid_score = model.predict_proba(x[validation])[:, 1]
        thresholds, _, valid_f1, _ = ranking_curve(y[validation], valid_score)
        threshold = float(thresholds[valid_f1.argmax()])
        score = model.predict_proba(x[test])[:, 1]
    result = dict(
        model="HistGradientBoostingClassifier", task=metadata["task"], parameters=params, threshold=threshold,
        dataset_sha256=digest,
        threshold_selection="Maximum F1 on the same spatial validation fold",
        validation=metrics(y[validation], valid_score, threshold),
        test=metrics(y[test], score, threshold), seconds=round(perf_counter() - started, 3),
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
