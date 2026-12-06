"""Combine weak-label run metrics and separate manual review status for the web app."""

import argparse
import json
from pathlib import Path

from ml.train import write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cover", type=Path, required=True)
    parser.add_argument("--loss", type=Path)
    parser.add_argument("--cover-comparison", type=Path)
    parser.add_argument("--loss-comparison", type=Path)
    parser.add_argument("--manual-report", type=Path)
    parser.add_argument("--output", type=Path, default=Path("web/data/model-report.json"))
    args = parser.parse_args()
    cover = json.loads(args.cover.read_text())
    loss = (json.loads(args.loss.read_text()) if args.loss else
            dict(status="pending", reference=None, test=None,
                 reason="No eligible Hansen 2019–2025 loss positives in the cached district samples."))
    for model, comparison in ((cover, args.cover_comparison), (loss, args.loss_comparison)):
        if comparison is not None:
            result = json.loads(comparison.read_text())
            if result["task"] != model.get("task") or result["dataset_sha256"] != model.get("dataset_sha256"):
                parser.error("Comparison must use the same model task and prepared dataset")
            model["boosted_comparison"] = result
    manual = (json.loads(args.manual_report.read_text()) if args.manual_report else
              dict(status="pending", reviewed=0, minimum=50))
    years = sorted(set(cover["imagery_years"]) | set(loss.get("imagery_years", [])))
    report = dict(
        status="trained", scope=cover["scope"], target_scope="Uzbekistan",
        years=years, target_years=list(range(2018, 2026)),
        cover=cover, loss=loss, manualValidation=manual,
        split="Projected 2 km blocks shared across years, with a 100 m exclusion on each side of every block edge.",
        explanation="Scores measure agreement with mapped weak labels on held-out spatial blocks.",
        limitations=[
            "ESA WorldCover uses Sentinel-2 among its inputs. Its tree-cover class includes mapped trees outside natural forests.",
            "The loss head evaluates adjacent summer pairs on pixels previously mapped as trees.",
            "Annual maps may show transient or classification changes. Model scores alone do not verify permanent forest loss or cause.",
            "The cached district footprint leaves Bo‘stonliq areas unobserved and does not establish performance across Uzbekistan.",
            "Independent accuracy requires reviewed before/after imagery and explicit reference labels for at least 50 points.",
        ],
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, report)


if __name__ == "__main__":
    main()
