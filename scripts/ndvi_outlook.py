"""Evaluate one- to three-month regional NDVI outlooks with date-ordered splits."""
import argparse
from collections import defaultdict
from datetime import date, datetime, timezone
import json
from math import ceil, isfinite
from pathlib import Path
from statistics import mean, median

MIN_COVERAGE = 0.50
MIN_REFERENCE_YEARS = 3
NATIONAL = "UZ"
METHODS = ("seasonal_median", "damped_recent_anomaly")


def month_index(iso_month):
    year, month = map(int, iso_month[:7].split("-"))
    return year * 12 + month - 1


def month_label(index):
    year, month = divmod(index, 12)
    return f"{year:04}-{month + 1:02}"


def collect(monthly):
    series = defaultdict(dict)
    names = {NATIONAL: "Uzbekistan"}
    for row in sorted(monthly, key=lambda candidate: candidate["month"]):
        index = month_index(row["month"])
        ended = date.fromisoformat(row["endDate"])
        for area in [{"code": NATIONAL, "name": names[NATIONAL], **row}, *row["regions"]]:
            code = area["code"]
            names[code] = area["name"]
            value = area.get("meanNdvi")
            coverage = area.get("coverage")
            if value is not None and isfinite(value) and coverage is not None and coverage >= MIN_COVERAGE:
                series[code][index] = value, ended, coverage
    return names, series


def seasonal_median(history, target):
    reference = [value for index, (value, *_) in history.items() if index < target and index % 12 == target % 12]
    return median(reference[-5:]) if len(reference) >= MIN_REFERENCE_YEARS else None


def estimates(series, target, cutoff, known_on):
    history = {index: observation for index, observation in series.items()
               if index <= cutoff and observation[1] <= known_on}
    baseline = seasonal_median(history, target)
    if baseline is None:
        return None
    residuals = []
    for index, (value, *_) in list(history.items())[-3:]:
        reference = seasonal_median(history, index)
        if reference is not None:
            residuals.append(value - reference)
    adjustment = median(residuals) * 0.65 ** (target - cutoff) if residuals else 0
    return dict(seasonal_median=baseline, damped_recent_anomaly=min(1, max(-0.2, baseline + adjustment)))


def roll(series, start_year, end_year):
    records = defaultdict(list)
    for target, (actual, *_) in series.items():
        if not start_year <= target // 12 <= end_year:
            continue
        for horizon in (1, 2, 3):
            cutoff = target - horizon
            known_on = date.fromisoformat(month_label(cutoff + 1) + "-01")
            predictions = estimates(series, target, cutoff, known_on)
            if predictions is not None:
                records[horizon].append((target, actual, predictions))
    return records


def absolute_error(records, method):
    return [abs(actual - predictions[method]) for _, actual, predictions in records]


def choose_method(development):
    all_records = [record for area in development.values() for records in area.values() for record in records]
    candidate_mae = {method: round(mean(absolute_error(all_records, method)), 5)
                     for method in METHODS} if all_records else {}
    selected = min(candidate_mae, key=candidate_mae.get) if candidate_mae else METHODS[0]
    return selected, dict(n=len(all_records), mae=candidate_mae)


def interval_radius(records, method):
    scores = sorted(absolute_error(records, method))
    if len(scores) < 6:
        return None
    index = min(len(scores) - 1, ceil((len(scores) + 1) * 0.8) - 1)
    return scores[index]


def test_scores(records, radius, method):
    if not records:
        return dict(n=0, mae=None, seasonalMae=None, intervalCoverage=None)
    errors = absolute_error(records, method)
    return dict(n=len(records), mae=round(mean(errors), 4),
                seasonalMae=round(mean(absolute_error(records, METHODS[0])), 4),
                intervalCoverage=round(mean(error <= radius for error in errors), 3) if radius is not None else None)


def build(manifest, issued):
    names, series = collect(manifest["monthly"])
    core = series[NATIONAL]
    if not core:
        raise ValueError("No national observation meets the outlook coverage threshold")
    last = max(core)
    selected, development = choose_method({code: roll(values, 2022, 2023) for code, values in series.items()})
    periods = [month_label(last + horizon) for horizon in (1, 2, 3)]
    areas = {}
    for code, name in names.items():
        values = series[code]
        calibration = roll(values, 2024, 2024)
        test = roll(values, 2025, issued.year)
        outlook, scores = {}, {}
        for horizon, period in enumerate(periods, 1):
            radius = interval_radius(calibration[horizon], selected)
            scores[str(horizon)] = test_scores(test[horizon], radius, selected)
            target = last + horizon
            predictions = estimates(values, target, last, issued)
            if predictions is None:
                continue
            point = predictions[selected]
            outlook[period] = dict(
                ndvi=round(point, 4), seasonalNdvi=round(predictions[METHODS[0]], 4),
                delta=round(point - predictions[METHODS[0]], 4),
                lower=round(max(-0.2, point - radius), 4) if radius is not None else None,
                upper=round(min(1, point + radius), 4) if radius is not None else None,
                horizon=horizon,
            )
        history = [[month_label(index), values[index][0] if index in values else None] for index in range(last - 8, last + 1)]
        latest = max(values) if values else None
        areas[code] = dict(name=name, outlook=outlook, evaluation=scores, history=history,
                           latestMonth=month_label(latest) if latest is not None else None)
    return dict(
        source=manifest["source"], issuedDate=issued.isoformat(), observedThrough=core[last][1].isoformat(),
        latestMonth=month_label(last), minimumCoverage=MIN_COVERAGE, periods=periods, model=selected, areas=areas,
        development=development,
        method="Rolling monthly forecasts use only prior quality-screened observations. The median of up to five prior observations of the same month is the benchmark. The second model adds a damped recent NDVI anomaly.",
        evaluation="Model selected on 2022–2023 rolling predictions. A nominal 80% empirical error range uses 2024 data. The held-out evaluation starts in 2025 and ends at the latest eligible observation.",
        limits="Regional means use the clear pixels available each month. At least half the area must be clear. Ranges describe past errors in this NDVI series.",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("web/data/vegetation.json"))
    parser.add_argument("--output", type=Path, default=Path("web/data/ndvi-outlook.json"))
    parser.add_argument("--as-of", type=date.fromisoformat, default=datetime.now(timezone.utc).date())
    args = parser.parse_args()
    manifest = json.loads(args.input.read_text())
    manifest["monthly"] = [row for row in manifest["monthly"] if date.fromisoformat(row["endDate"]) <= args.as_of]
    report = build(manifest, args.as_of)
    temporary = args.output.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, separators=(",", ":")) + "\n")
    temporary.replace(args.output)
    print(report["model"], report["latestMonth"], report["periods"])
