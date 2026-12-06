# Bo‘stonliq burned-area corroboration

This separate context product does not edit `forest/district/loss.geojson`, its presumed causes, or the older pilot burned-area file. The dashboard must match `latest.json.districtGeneration` to the displayed district manifest's `generated_at` before using the lookup. The summary additionally binds the exact candidate and manifest bytes by SHA-256. Candidate IDs are not stable across district releases.

## Current evidence

These counts describe district generation `2026-12-05T18:20:11.626424+00:00`, candidate SHA-256 prefix `71bfa4dc87bed495`. They must not be carried forward to a new district generation without recomputing the overlaps.

The check queried every calendar month in 2019–2025. The Planetary Computer mirror returned 78 NASA MCD64A1.061 monthly products, all successfully read. Six months were absent from its catalog: September 2023; July 2024; May, August, September and October 2025. These are archive availability gaps, not statements that no fire occurred.

Ten accepted MODIS cell/date observations intersect the district. Seventeen of the 11,726 current candidate polygons have positive-area, same-calendar-year overlap. All seventeen remain `overlap_only`, with presumed cause `unknown`; the remaining 11,709 are `unknown`. There are **zero corroborated “possible fire” candidates** in this release.

The relevant MODIS dates are 29 June 2025 with reported uncertainty of two days, and 2 July with one day. The contributing 2025 seasonal composite includes 1 July observations. That prevents a strict temporal bracket around the burn-date uncertainty. Measured seven-year endpoint dNBR is retained descriptively, but cannot satisfy the fire-corroboration gate here.

## Source and quality decisions

Source: [NASA MCD64A1.061](https://doi.org/10.5067/MODIS/MCD64A1.061), accessed through the Planetary Computer `modis-64A1-061` collection. The [official Collection 6.1 guide](https://lpdaac.usgs.gov/documents/1006/MCD64_User_Guide_V61.pdf), section 3.1.2, defines the quality fields used here.

Accepted detections require a valid calendar burn day, the land and sufficient-data flags, no shortened mapping period, and no special-condition code. Contextually relabeled cells remain eligible and are explicitly flagged. Reported date uncertainty is retained. Missing values are not converted into detections. The output uses transformed native cell polygons clipped to the district, not expanded longitude/latitude bounding boxes.

The nominal 500 m product has approximately 463 m cells on its native sinusoidal grid. A cell overlap does not establish that its entire footprint burned, or that a small forest-loss patch caused or resulted from that event. Cell counts are neither fires nor hectares. Monthly coverage metrics count native pixel centres and are not district-wide area-coverage estimates. Failed reads, missing products, quality filtering and small burns all limit negative conclusions.

## dNBR and cause gate

`burn_dnbr.py` reads one calibrated 2018/2025 composite pair at a time from the authorized project cache. It requires identical grids and district masks, calibration provenance, and at least two clear dates per endpoint. NBR uses B08 and B12; dNBR is NBR2018 minus NBR2025. B12 is native 20 m, resampled onto the 10 m working grid.

The descriptive `endpointMedianDnbr` and `endpointValidPixels` cover jointly valid pixels within the candidate–MODIS intersection. They are not burn severity or event-specific before/after measurements. The stricter `medianDnbr`, `validPixels` and `coverageFraction` additionally require the reported burn date plus/minus uncertainty to fall strictly between the latest contributing before-date and earliest contributing after-date. This is a conservative screening margin, not a calibrated probability interval.

A candidate can become `corroborated` / `possible fire` only with positive-area same-year overlap, compatible dNBR at least 0.18, at least ten jointly valid pixel centres, and at least 50% coverage of the overlap's pixel centres. These are exploratory thresholds without local validation. Even a qualifying record would support a possible cause only; it would not establish causation, identify a responsible party, or imply logging. All other presumed causes stay unknown.

## Reproduce and refresh

From the `foruzspase` project root:

```sh
ml/.venv/bin/python -m scripts.burn_corroboration
ml/.venv/bin/python -m unittest discover -s tests -p 'test_burn*.py'
```

The retrieval writes only `run/burn-corroboration/`; its AOI-keyed cache stores cropped arrays and hashes without signed asset URLs. Dependencies are NumPy, Rasterio, Shapely and Requests. `burn_dnbr.py --help` lists the separate evidence, cell, candidate, composite-cache and output paths. Run it with one process against the authorized composite cache; it rejects a candidate-file hash mismatch. Its output records exact scene IDs, dates and input block hashes.

After a district release, rerun the retrieval using the new manifest and candidates (existing MODIS subsets are reused), then rerun dNBR and publish a new versioned context directory. Do not merely change the generation field on old evidence. Publish `latest.json` last, after checking the source hashes and generation. The current context URLs live under `data/context/burn-corroboration/<candidate-hash-prefix>/`, outside the district publisher's directory.
