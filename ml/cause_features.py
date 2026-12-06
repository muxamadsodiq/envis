"""Shared event features for the server preparation and local CPU experiment."""

from datetime import date, timedelta

import numpy as np

CLASSES = ("fire", "logging", "natural_degradation")
AGENTS = {
    211: "logging",
    231: "natural_degradation",
    232: "natural_degradation",
    241: "natural_degradation",
    242: "fire",
    243: "natural_degradation",
    244: "natural_degradation",
    245: "natural_degradation",
}
BANDS = ("B04", "B08", "B11", "B12")
FEATURES = tuple(f"{period}_{index}" for period in ("before", "after", "drop")
                 for index in ("ndvi", "ndmi", "nbr"))


def summers(year):
    return [(date(y, 7, 1), date(y, 8, 31)) for y in (year - 1, year + 1)]

def near_event(day):
    return [(day - timedelta(days=45), day - timedelta(days=1)),
            (day + timedelta(days=1), day + timedelta(days=45))]

def adjacent_summers(day):
    """Return consecutive summers that fall fully on either side of a date."""
    if day < date(day.year, 7, 1):
        return [summers(day.year)[0], (date(day.year, 7, 1), date(day.year, 8, 31))]
    if day > date(day.year, 8, 31):
        return [(date(day.year, 7, 1), date(day.year, 8, 31)), summers(day.year)[1]]
    return None


def reflectance_features(before, after):
    indices = []
    for red, nir, swir1, swir2 in (before, after):
        others = np.array([red, swir1, swir2])
        indices.append((nir - others) / (nir + others))
    before_index, after_index = indices
    return dict(zip(FEATURES, np.concatenate((before_index, after_index, before_index - after_index)).tolist()))


def event_features(observations, year, *, event_day=None, windows=None):
    """Use medians of at least two distinct clear dates in each summer."""
    reflectance = []
    inputs = []
    for start, end in windows or (near_event(event_day) if event_day else summers(year)):
        by_date = {}
        for day, scl, values in observations:
            values = np.asarray(values, dtype=float)
            if (start <= day <= end and scl in (4, 5, 6) and np.isfinite(values).all()
                    and ((0 < values) & (values <= 1)).all()):
                by_date.setdefault(day, []).append(values)
        if len(by_date) < 2:
            return None
        reflectance.append(np.median(
            [np.median(series, axis=0) for series in by_date.values()], axis=0
        ))
        inputs.append(sorted(day.isoformat() for day in by_date))
    return reflectance_features(*reflectance), inputs
