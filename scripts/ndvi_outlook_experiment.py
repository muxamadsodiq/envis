"""Freeze a regional NDVI ridge experiment, then audit the published outlook."""

import argparse
from collections import defaultdict
from datetime import date
from hashlib import sha256
import json
from math import cos, pi, sin, sqrt
from pathlib import Path
from statistics import mean, median
from typing import NamedTuple

import numpy as np

from ndvi_outlook import (
    NATIONAL, choose_method, collect, estimates, interval_radius,
    month_label, roll, seasonal_median, test_scores,
)


HORIZONS = (1, 2, 3)
DEV_YEARS = (2022, 2023)
FREEZE_DATE = date(2024, 1, 1)
RIDGE = 0.1
CANDIDATES = {'recent_ridge': (0, 1), 'seasonal_ridge': (0, 1, 2, 3, 4, 5)}
MIN_GAIN = 0.01
MAX_YEAR_LOSS = 0.05


class Example(NamedTuple):
    area: str
    target: int
    horizon: int
    origin: date
    observed: date
    actual: float
    baseline: dict
    features: tuple


def examples(series, first_year, last_year):
    rows = []
    for area, observations in series.items():
        for target, (actual, observed, _) in observations.items():
            if not first_year <= target // 12 <= last_year:
                continue
            for horizon in HORIZONS:
                cutoff = target - horizon
                origin = date.fromisoformat(month_label(cutoff + 1) + '-01')
                baseline = estimates(observations, target, cutoff, origin)
                if baseline is None:
                    continue
                history = {i: observation for i, observation in observations.items()
                           if i <= cutoff and observation[1] <= origin}
                residuals = [value - reference for i, (value, *_) in list(history.items())[-3:]
                             if (reference := seasonal_median(history, i)) is not None]
                recent = median(residuals) if residuals else 0.0
                latest_change = residuals[-1] - recent if residuals else 0.0
                phase = 2 * pi * (target % 12) / 12
                features = (recent, latest_change, sin(phase), cos(phase), recent * sin(phase), recent * cos(phase))
                rows.append(Example(area, target, horizon, origin, observed, actual, baseline, features))
    return rows


def fit(rows, features):
    # Fit horizon-specific standardized ridge corrections to the seasonal median.
    # Exclude the national aggregate because its area overlaps the regional series.
    models = {}
    for horizon in HORIZONS:
        training = [row for row in rows if row.area != NATIONAL and row.horizon == horizon]
        if len(training) < 24:
            raise ValueError(f'Insufficient regional training data for horizon {horizon}')
        matrix = np.array([row.features for row in training])[:, features]
        target = np.array([row.actual - row.baseline['seasonal_median'] for row in training])
        center = matrix.mean(axis=0)
        scale = matrix.std(axis=0)
        scale[scale == 0] = 1
        standardized = (matrix - center) / scale
        gram = standardized.T @ standardized / len(target)
        coefficients = np.linalg.solve(gram + RIDGE * np.eye(len(features)), standardized.T @ target / len(target))
        models[str(horizon)] = dict(n=len(training), intercept=float(target.mean()),
                                    center=center.tolist(), scale=scale.tolist(), weights=coefficients.tolist())
    return models


def predict(row, features, models):
    model = models[str(row.horizon)]
    adjustment = model['intercept'] + sum(
        weight * (row.features[i] - center) / scale
        for i, weight, center, scale in zip(features, model['weights'], model['center'], model['scale'])
    )
    return min(1, max(-0.2, row.baseline['seasonal_median'] + adjustment))


def development_rows(monthly):
    return [row for row in monthly if row['month'][:7] < '2024-01'
            and date.fromisoformat(row['endDate']) <= FREEZE_DATE]


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def develop(monthly):
    development = development_rows(monthly)
    _, series = collect(development)
    baseline, published_development = choose_method({code: roll(values, *DEV_YEARS) for code, values in series.items()})
    rows = examples(series, DEV_YEARS[0] - 1, DEV_YEARS[-1])
    folds = {}
    for year in DEV_YEARS:
        first_origin = date(year, 1, 1)
        training = [row for row in rows if row.target // 12 < year and row.observed <= first_origin]
        validation = [row for row in rows if row.target // 12 == year and row.origin >= first_origin and row.area != NATIONAL]
        scores = {'baseline': mean(abs(row.actual - row.baseline[baseline]) for row in validation)}
        for name, features in CANDIDATES.items():
            models = fit(training, features)
            scores[name] = mean(abs(row.actual - predict(row, features, models)) for row in validation)
        folds[str(year)] = {'n': len(validation), 'mae': scores}

    annual_scores = [fold['mae'] for fold in folds.values()]
    averages = {candidate: mean(fold[candidate] for fold in annual_scores) for candidate in ['baseline', *CANDIDATES]}
    passed = [name for name in CANDIDATES
              if averages[name] <= averages['baseline'] * (1 - MIN_GAIN)
              and all(fold[name] <= fold['baseline'] * (1 + MAX_YEAR_LOSS) for fold in annual_scores)]
    candidate = min(passed, key=averages.get) if passed else None
    features = CANDIDATES[candidate] if candidate else ()
    return dict(
        version=1, baseline=baseline, publishedDevelopment=published_development,
        inputSha256=digest(development), freezeDate=FREEZE_DATE.isoformat(),
        selection=dict(folds=folds, averageAnnualMae=averages, ridge=RIDGE,
                       minimumAverageGain=MIN_GAIN, maximumAnnualLoss=MAX_YEAR_LOSS),
        candidate=candidate, features=list(features), models=fit(rows, features) if candidate else None,
    )


def radii(calibration, point):
    grouped = defaultdict(list)
    for row in calibration:
        grouped[(row.area, row.horizon)].append((row.target, row.actual, {'p': point(row)}))
    return {key: interval_radius(values, 'p') for key, values in grouped.items()}


def metrics(rows, point, bands):
    if not rows:
        return dict(n=0, months=0, mae=None, rmse=None, bias=None, intervalN=0, coverage=None, width=None)
    errors, hits, widths = [], [], []
    for row in rows:
        prediction = point(row)
        errors.append(prediction - row.actual)
        radius = bands.get((row.area, row.horizon))
        if radius is not None:
            low, high = max(-0.2, prediction - radius), min(1, prediction + radius)
            hits.append(low <= row.actual <= high)
            widths.append(high - low)
    return dict(n=len(rows), months=len({row.target for row in rows}), mae=mean(map(abs, errors)),
                rmse=sqrt(mean(error**2 for error in errors)), bias=mean(errors), intervalN=len(hits),
                coverage=mean(hits) if hits else None, width=mean(widths) if widths else None)


def audit_published(series, published, baseline, issued):
    differences = []
    for area, record in published['areas'].items():
        values = series.get(area, {})
        calibration = roll(values, 2024, 2024)
        heldout = roll(values, 2025, issued.year)
        for horizon in HORIZONS:
            score = test_scores(heldout[horizon], interval_radius(calibration[horizon], baseline), baseline)
            if score != record['evaluation'][str(horizon)]:
                differences.append(dict(area=area, horizon=horizon, rebuilt=score))
    return differences


def evaluate(monthly, plan, published):
    if plan['inputSha256'] != digest(development_rows(monthly)):
        raise ValueError('Development input changed after the model selection was frozen')
    if plan['baseline'] != published['model']:
        raise ValueError('Published outlook uses a different point baseline')
    issued = date.fromisoformat(published['issuedDate'])
    eligible = [row for row in monthly if date.fromisoformat(row['endDate']) <= issued]
    names, series = collect(eligible)
    rows = examples(series, 2024, issued.year)
    calibration = [row for row in rows if row.target // 12 == 2024]
    aligned = [row for row in calibration if row.origin >= FREEZE_DATE]
    heldout = [row for row in rows if row.target // 12 >= 2025]
    baseline = lambda row: row.baseline[plan['baseline']]
    methods = {
        'issued': (baseline, radii(calibration, baseline)),
        'aligned_calibration': (baseline, radii(aligned, baseline)),
        'seasonal_reference': (lambda row: row.baseline['seasonal_median'], {}),
    }
    if plan['candidate']:
        candidate = lambda row: predict(row, plan['features'], plan['models'])
        methods['candidate'] = (candidate, radii(aligned, candidate))

    scores = {}
    for group in ('ADM1', 'national'):
        population = [row for row in heldout if (row.area == NATIONAL) == (group == 'national')]
        scores[group] = {}
        for period in ['all', *map(str, range(2025, issued.year + 1))]:
            targets = [row for row in population if period == 'all' or str(row.target // 12) == period]
            scores[group][period] = {
                str(horizon): {name: metrics([row for row in targets if row.horizon == horizon], point, bands)
                               for name, (point, bands) in methods.items()}
                for horizon in HORIZONS
            }

    return dict(
        planSha256=digest(plan), issuedDate=published['issuedDate'], observedThrough=published['observedThrough'],
        model=plan['baseline'], candidate=plan['candidate'],
        publishedDifferences=audit_published(series, published, plan['baseline'], issued),
        earlyCalibrationRecordsRemoved=len(calibration) - len(aligned),
        targetMonthsByArea={code: sorted({month_label(row.target) for row in heldout if row.area == code})
                            for code in names},
        sourceTargetMonths=[row['month'] for row in eligible if row['month'][:7] >= '2025-01'],
        monthlySourceRows=len(eligible), scores=scores,
    )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('develop', 'evaluate'))
    parser.add_argument('--input', type=Path, default=Path('web/data/vegetation.json'))
    parser.add_argument('--published', type=Path, default=Path('web/data/ndvi-outlook.json'))
    parser.add_argument('--plan', type=Path, default=Path('run/ndvi-outlook-experiment/plan.json'))
    parser.add_argument('--report', type=Path, default=Path('run/ndvi-outlook-experiment/holdout.json'))
    args = parser.parse_args()
    monthly = json.loads(args.input.read_text())['monthly']
    if args.stage == 'develop':
        output = args.plan
        result = develop(monthly)
    else:
        output = args.report
        result = evaluate(monthly, json.loads(args.plan.read_text()), json.loads(args.published.read_text()))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    print(f'{args.stage}: {result["candidate"] or "candidate rejected in development"} · {output}')
