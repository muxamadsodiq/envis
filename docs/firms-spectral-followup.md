# Five frozen FIRMS cases: dated spectral follow-up

Local verified report: `web/data/forest/context/firms-spectral-followup/edb03fef601dfdd1/report.html`. The directory also contains `evidence.json` and `BOS-00714-dated-panels.png`, about 116 KB total. No deployment was performed. The first FIRMS audit, MODIS burned-area and Landsat review archives were not edited.

The five exact centroid-inside cases and their ±21-day event windows were frozen before any new imagery read in `run/firms-spectral-followup/edb03fef601dfdd1/selection.json`. Windows were clipped to the event's meteorological season and calendar year. The hotspot dates fall in February, March, June and October; this is not the original July–August endpoint comparison. Selection binds district generation `2026-12-05T19:39:12.054296+00:00` and candidate SHA-256 `edb03fef601dfdd117cf0509586ba5c4ee8cfe49eee25038251266d72f399252`.

Catalogs and `scene-plan.json` preserve the same MGRS tile/relative orbit and two nearest distinct pre/post dates where available, selected before reading pixels. The chosen orbit has complete candidate coverage and the shortest nearest-pair time interval, with deterministic tile/orbit tie breaking. No scene windows, quality thresholds, controls or candidates were adjusted after outcomes. Failed cases remain in the report; insufficient support refers to these fixed scenes, not every possible source image.

## Results

- BOS-00032: October 2023 post-event scenes have cloud/cirrus at the candidate; no supported pair.
- BOS-00639: March 2025 pre-event scenes have cloud/cirrus at the candidate; no supported pair.
- BOS-00714: four supported spectral pairs around the June 30, 2025 20:31 UTC hotspot. The nearest bracket is June 29 06:17:57 UTC to July 1 06:17:53 UTC, approximately 48 hours.
- BOS-01899: selected February 2025 dates lack joint valid target support.
- BOS-11022: only three native 20 m candidate centres; the fixed minimum of ten fails before optical reads.

For BOS-00714, the nearest pair has all 30 target centres and 3,569 matched controls valid. Target NBR medians are 0.2265 before and −0.0662 after; median pixel dNBR is 0.2786. Control NBR medians are 0.1965 and 0.1872; median pixel dNBR is 0.0102. The difference of median pixel changes is 0.2683. Across all four frozen combinations it ranges from 0.2213 to 0.2858, including a Sentinel-2B to Sentinel-2B pair. Reused dates/pixels do not constitute independent replicates.

**Forest cover and cause remain unconfirmed.** Immediately before the hotspot, target median NDVI is 0.1691 and 29/30 centres are SCL 5 (not vegetated). The corresponding post-event NDVI median is 0.1754; this is not a demonstrated NDVI loss. Controls have NDVI 0.1780 before and 0.1707 after. Low baseline NDVI/SCL challenge an interpretation as forest burning, but do not alone establish actual land cover. The observed NBR change can be reported without claiming forest loss, fire causation, logging or independent accuracy. All five causes stay unknown.

## Scientific processing

NBR uses calibrated B8A and B12 on their aligned native 20 m grid: `(B8A − B12)/(B8A + B12)`. NDVI for matching uses B8A and red; red is bilinearly resampled from 10 m. Explicit per-asset scale and offset are applied; these sources use `0.0001` and `−0.1`. SCL 4/5 passes, with one-cell erosion to reduce cloud/shadow edges, finite physical reflectance bounds [0,1], and ratio denominators greater than 0.01. A supported pair requires at least 10 valid candidate centres, at least 70% candidate coverage and 50 valid matched controls. Reported coverages count native grid centres, not exact polygon area.

Controls are selected from each pre-image only, then persisted before reading post-images. The control pool is 500–1,500 m from the polygon, excluding mapped candidates buffered 40 m and accepted contemporaneous FIRMS proximity screens buffered an additional 100 m. Matching uses elevation ±50 m, slope ±5°, aspect ±45° if target median slope is ≥5°, pre-NBR ±0.10 and pre-NDVI ±0.15. Terrain uses the existing public Copernicus DEM-derived 30 m project raster, resampled nearest. For the selected supported pair, target/control median elevation is 744.0/735.6 m and slope is 3.8/2.0°. These observational controls can still differ in management, moisture, disturbance and other unobserved factors.

All calibrated scientific chips, terrain/control masks, source catalogs, frozen plans, raw source-pixel checks and full metric outputs are retained in the isolated run directory. The public compact copy contains exact scene IDs, UTC times, direct public asset URLs, calibration, quality counts, artifact hashes, all five outcomes and all four supported pair readings. The false-colour panels use B12/B8A/red with a fixed 0–0.6 stretch and gamma 1/1.8; nearest display enlargement adds no detail.

## Reproduction and verification

```sh
ml/.venv/bin/python -m scripts.firms_spectral_followup \
  --work run/firms-spectral-followup/edb03fef601dfdd1 \
  --candidates run/firms-context/edb03fef601dfdd1/district-candidates.geojson \
  --hotspots web/data/forest/context/firms-fire/edb03fef601dfdd1/hotspots.geojson \
  --terrain web/data/forest/context/terrain-30m.tif
ml/.venv/bin/python -m scripts.verify_firms_spectral \
  --work run/firms-spectral-followup/edb03fef601dfdd1
ml/.venv/bin/python -m scripts.firms_spectral_report \
  --work run/firms-spectral-followup/edb03fef601dfdd1 \
  --output web/data/forest/context/firms-spectral-followup/edb03fef601dfdd1
ml/.venv/bin/python -m unittest tests.test_firms_spectral_followup
```

Three focused unit tests cover NBR sign, cloud exclusion, target/control differences, missing data and minimum support; all 38 current app tests passed. Independent artifact verification recomputed 15 calibrated scene chips, eight pre-only control masks and 14 exact-dated pair metrics, checked all hashes, scene-grid phases and timestamp ordering, and directly re-read four source COG pixels for pre/post B8A/B12 calibration. The public figure was visually inspected; links, responsive table overflow and privacy were checked. No full browser render was available.

`firms_spectral_report.py` produces the compact local/public copy only when the verified summary hash matches. If re-running the science script changes its summary timestamp/hash, rerun artifact verification before rebuilding the report. Existing checksums deliberately prevent an unverified summary being copied.

Sources: [Earth Search Sentinel-2 Collection 1](https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a), [Copernicus processing/SCL](https://sentiwiki.copernicus.eu/web/s2-processing), [Copernicus products/radiometry](https://sentiwiki.copernicus.eu/web/s2-products), [Copernicus DEM](https://registry.opendata.aws/copernicus-dem/), and the separate official NASA FIRMS point audit.
