"""Fixed event grouping and spatial purge for the forest-cause comparison."""

from collections import Counter, defaultdict
import gzip
import json

import numpy as np
from sklearn.cluster import DBSCAN
from sklearn.ensemble import ExtraTreesClassifier

from ml.cause_features import CLASSES
from ml.train_causes import metrics


class CountryHoldout:
    """Keep the same event groups and distances in every model comparison."""

    def __init__(self, path):
        with gzip.open(path, 'rt', encoding='utf-8') as stream:
            dataset = json.load(stream)
        rows = [row for row in dataset["features"] if row["firms_available"] and row.get("firms_country")]
        country = np.array([row["firms_country"] for row in rows])
        label = np.array([row["label"] for row in rows])
        geometry = np.radians([(row["latitude"], row["longitude"]) for row in rows])
        lat_diff = geometry[:, 0, None] - geometry[:, 0]
        lon_diff = geometry[:, 1, None] - geometry[:, 1]
        distance = 12742 * np.arcsin(np.sqrt(np.clip(
            np.sin(lat_diff / 2) ** 2 + np.cos(geometry[:, 0, None]) * np.cos(geometry[:, 0]) * np.sin(lon_diff / 2) ** 2, 0, 1
        )))

        # Cluster identifiers are reused in the source campaigns. Split each raw
        # identifier into local components before computing event-level results.
        buckets = defaultdict(list)
        for i, row in enumerate(rows):
            key = (row["sample_campaign"], row["source_detail"], row["cluster"] or row["id"], row["event_year"], row["label"])
            buckets[key].append(i)
        event_ids = np.zeros(len(rows), dtype=int)
        next_id = 0
        for indices in buckets.values():
            cluster = DBSCAN(eps=50 / 6371, min_samples=1, metric="haversine").fit_predict(geometry[indices])
            event_ids[indices] = next_id + cluster
            next_id += int(cluster.max()) + 1

        group_sizes = Counter(event_ids)
        self.rows = rows
        self.country = country
        self.label = label
        self.geometry = geometry
        self.distance = distance
        self.event_ids = event_ids
        self.weight = np.array([1.0 / group_sizes[event] for event in event_ids])

    @staticmethod
    def estimator():
        return ExtraTreesClassifier(
            n_estimators=96, random_state=51, n_jobs=2, class_weight="balanced",
            min_samples_leaf=3, max_depth=10,
        )

    def purged(self, train, test):
        far = self.distance[np.ix_(train, test)].min(axis=1) > 50
        different = ~np.isin(self.event_ids[train], self.event_ids[test])
        return train[far & different]

    def event_scores(self, test, probabilities):
        grouped = defaultdict(list)
        for index, scores in zip(test, probabilities, strict=True):
            grouped[int(self.event_ids[index])].append((index, scores))
        truth, prediction = [], []
        for records in grouped.values():
            truth.append(str(self.label[records[0][0]]))
            averaged = np.mean([scores for _, scores in records], axis=0)
            prediction.append(CLASSES[int(np.argmax(averaged))])
        return metrics(truth, prediction)

    @staticmethod
    def macro_f1(scores):
        return float(np.mean([score["f1"] for score in scores.values() if score["f1"] is not None]))
