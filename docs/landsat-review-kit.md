# Archived blinded Landsat review kit

This is a dated independent-sensor review aid, not completed human reference validation, a high-resolution check, or an accuracy result. All labels remain blank. Do not join the matching prediction key until reviewers have locked their labels.

The supplemental district release at `2026-12-05T21:46:17.099886+00:00` has a new blinded sample. Its primary kit retrieved all 320 windows, with 46 points passing the four-date quality screen. The separate quality supplement retained all 262 passing primary windows and tested 52 fixed same-month alternatives for failed windows. Sixteen alternates passed, increasing quality-ready points to 59. Every point remains unlabelled. [Current primary kit](http://84.13.144.171/data/forest/context/landsat-review/20a33946f9d89977/index.html) · [Current quality supplement](http://84.13.144.171/data/forest/context/landsat-review/20a33946f9d89977-qa-alternate-v1/index.html)

## Frozen sample and viewing

- District generation: `2026-12-05T19:39:12.054296+00:00`.
- Exact original 80-point CSV SHA-256: `193b500ce6e1f15c7e47deaa8981e372918e8e2ff17c05e6b661637236071e20`.
- Artifact directory: `web/data/forest/context/landsat-review/193b500ce6e1f15c7/`.
- `index.html`: all 80 points in blinded ID order, without prediction strata.
- `batch-01.html` … `batch-08.html`: ten points per sheet. Print layout starts each point on a new page. Narrow screens stack dated cards.
- `manifest.json`: frozen generation, sample and selection fingerprints, all observation dates, public source asset URLs, QA outcomes, exact coordinates/grids and output checksums. No access tokens are stored.
- `blinded-points.csv`: unchanged original input; `review-labels.csv`: blank human worksheet.
- `thumbnails/`: one dated PNG per point/acquisition containing RGB and NIR/red/green panels.
- `chips/`: seven-band, native 30 m GeoTIFFs with raw blue, green, red, NIR, QA_PIXEL, QA_RADSAT and SR_QA_AEROSOL values. QA zero is valid; these files deliberately have no global nodata value.

The open yellow crosshair marks the exact coordinate. Each window is 31 × 31 native pixels, or 930 × 930 m. Enlarging the display by nearest neighbour adds no resolution. Source grid alignment is checked across dates and bands; unexpected grids fail instead of being silently resampled. Each thumbnail uses the same 0–0.35 reflectance range and gamma 1/1.8. Individual dated images are shown; these are not synthetic seasonal composites.

## Selection and quality rules fixed before pixel inspection

Use Landsat-8 Collection 2 Level 2 Tier 1 only, keeping the sensor consistent across years. For each exact point, select one covering acquisition in July and one in August of both 2018 and 2025, minimizing whole-scene cloud metadata, then date and scene ID. Scene cloud metadata does not measure local clarity. No source is replaced after seeing pixels. The frozen selection contains 320 point/date windows across ten scenes.

Reject fill, dilated cloud, cirrus, cloud, shadow and snow flags (QA_PIXEL bits 0–5), medium/high confidence pairs at offsets 8/10/12/14, all nonzero QA_RADSAT including terrain occlusion, high aerosol, zero optical DNs, or calibrated optical values outside [0,1]. Retain water. Invalid/interpolated aerosol retrieval flags are counted but not automatically rejected. QA is imperfect, especially in mountainous terrain. Explicit source scale/offset calibration is `DN × 0.0000275 − 0.2`.

The imagery-quality queue requires every central 3 × 3 pixel to pass the fixed rules and at least 80% of each entire chip to pass on all four dates. This queue means imagery is available for review, not that any land-cover state or change is confirmed. Missing/failed/poor-quality dates remain visible and unresolved.

## Defensible human-review subset

Review baseline and endpoint cover independently of model predictions. Use both dates in each year to assess seasonal consistency. Assign a confident reference only where an interpretable, coherent area spans several native pixels and the exact point is not a mixed edge, unresolved small patch, shadow or registration ambiguity. Record uncertainty rather than forcing a binary class. Distinguish baseline non-tree disagreement from later tree loss. Do not infer logging or a responsible party.

A 30 m Landsat pixel is 0.09 ha; a 0.1 ha candidate or isolated 10 m change cannot reliably be validated here. Even the central 3 × 3 clarity check (0.81 ha) does not establish homogeneous vegetation. A quality-selected subset changes sampling inclusion and must not be used as an unbiased district accuracy sample. Independent dated high-resolution imagery or field evidence is still required for the original high-resolution/50-point validation request. Human-reviewed labels may be useful for a separately disclosed, size-limited exploratory assessment.

## Reproduction and limits

Local frozen metadata and point snapshot are under `run/landsat-review/193b500ce6e1f15c7/`. The catalog search used the 80-point bounding box, `landsat-c2-l2`, `platform=landsat-8`, and July 1–August 31 of each year, with complete pagination verified. The public kit contains only selected public provenance, not the model key or private infrastructure details.

```sh
ml/.venv/bin/python -m scripts.landsat_review \
  --work run/landsat-review/193b500ce6e1f15c7 \
  --output web/data/forest/context/landsat-review/193b500ce6e1f15c7 \
  --workers 3
ml/.venv/bin/python -m unittest tests.test_landsat_review
```

The script opens public COGs with HTTP range windows, groups points by scene, caps concurrency at four and caches tiny native chips in the output directory. It never downloads whole scenes. Public anonymous storage signing is in memory only. An exact repeat reuses scientific chips, checks their scene/grid, and rebuilds display/manifest. A new sample or generation requires a fresh named snapshot rather than overwriting this archive. The Python environment needs NumPy, Rasterio, Requests, Shapely and Pillow.

Official sources: [USGS Collection 2 QA](https://www.usgs.gov/landsat-missions/landsat-collection-2-quality-assessment-bands), [USGS reflectance scaling](https://www.usgs.gov/faqs/how-do-i-use-a-scale-factor-landsat-level-2-science-products), [Planetary Computer Landsat C2 catalog](https://planetarycomputer.microsoft.com/dataset/landsat-c2-l2).

## Completed run

All 320 selected observations were available. The fixed imagery-quality screen passed 55 of 80 points and left 25 insufficient; all 80 reference labels remain blank. The approximately 6.9 MB archive has 320 scientific chips, 320 paired thumbnails, nine HTML sheets, two CSVs and two JSON files. `verification.json` records checks of every chip/thumbnail hash, coordinate and cross-date grid alignment, QA counts, HTML links and public-text privacy. Four focused unit tests and all 27 app tests passed. Public generation was still the archived generation when checked after completion. No archive deployment or Telegram messages were sent.
