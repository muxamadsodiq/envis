# Bo‘stonliq district weak-label experiment

The issued loss model scored higher on ranking and thresholded agreement in fresh district geography. It remains in place. The new candidate improved precision and Brier score while losing substantial recall.

The district-wide frame uses the 133 collector tiles with calibrated annual Sentinel-2 composites for 2018–2025. The experiment reserves new geography and the 2024–2025 target years for evaluation. The older labeled datasets, their spatial groups, the original raw imagery footprint, the pilot imagery, and the three earlier transfer tiles are excluded from the new sampling. The freeze uses only file availability, district geometry, and the earlier split records.

## Frozen sampling design

| Cohort | Tiles | Tile footprint inside the district | Loss target years |
| --- | ---: | ---: | --- |
| District sampling frame | 133 | 5,218.72 km² | All cached summers, 2018–2025 |
| New development geography | 48 | 1,418.87 km² | 2019–2023 |
| New joint geographic and temporal holdout | 18 | 886.38 km² | 2024–2025 |

The 66 unused tiles remain after removing every tile that intersects the 2 km groups of the excluded geography. Holdout candidates require at least one quarter of a tile inside the district. Candidates are ordered by northing, then easting, and divided into three equal-count geographic strata. Six tiles per stratum are chosen by SHA-256 rank with the fixed `district-weak-label-20261206:` seed. Development samples skip any 2 km group intersecting a holdout tile. The sample lattice takes every fourth 10 m cell in each dimension and excludes the 100 m margins of each 2 km group. The footprints above describe eligible geography before these sampling and quality filters.

| Stratum | Fixed holdout tiles |
| --- | --- |
| First | `568320_4608000`, `560640_4600320`, `591360_4623360`, `606720_4638720`, `552960_4600320`, `568320_4600320` |
| Second | `637440_4638720`, `622080_4638720`, `629760_4646400`, `637440_4646400`, `629760_4638720`, `637440_4654080` |
| Third | `668160_4661760`, `668160_4669440`, `637440_4661760`, `683520_4669440`, `614400_4661760`, `645120_4661760` |

## Imagery, labels, and training

The experiment pins only the selected 342 source composites from the existing district cache and uses their original calibrated bands. Adjacent summers each require two clear acquisition dates. The weak target is a mapped tree-to-known-non-tree transition between annual Esri and Impact Observatory land-cover products. A mapped tree in both years supplies a stable-tree reference. Coverage and label eligibility determine which samples can enter the experiment. The datasets record the original cached file hashes, source scene provenance, reference raster URLs, and projected pixel coordinates. [Earth Search Sentinel-2 L2A](https://github.com/Element84/earth-search/blob/main/docs/collections/sentinel-2-l2a.md) · [Esri annual land-cover series and 2025 release](https://www.esri.com/about/newsroom/arcnews/latest-land-cover-data-release-shows-more-change-over-time)

The existing CPU retrainer compares its three fixed histogram gradient-boosting configurations. It separates training, sigmoid calibration, and model selection by 2 km group. Average precision determines the winner, with the existing F1 and complexity tie-breaks, and the selection split fixes the operating threshold. The holdout extraction checks the frozen selection against the exact development dataset and geographic plan. The candidate and issued loss head then score identical test samples with their respective preselected thresholds.

The land-cover product and the classifier’s inputs both derive from Sentinel-2. The resulting scores measure agreement with the mapped reference tree transitions on the sampled population. The two-year temporal span, uneven tile support, and potential label errors limit inference about change elsewhere in the district.

## Holdout results

Development yielded 33,582 matched samples with 2,600 mapped positives (7.7%) in 60 spatial groups across 17 of 48 tiles. The configuration with 15 leaves and texture features led the development selection with average precision 0.3530 and F1 0.4270. Its 0.22375 threshold was frozen before holdout extraction. The issued threshold was 0.45924.

The holdout contains 15,061 matched samples and 3,972 mapped positives, spanning 94 spatial groups across 16 of 18 tiles. The two tiles without eligible paired reference-tree records were `668160_4661760` and `683520_4669440`. The largest group accounts for 7.4% of mapped positives. The reported cohort represents the subset with usable matched observations in the independent footprint.

| Evaluation year | Matched samples | Mapped positives | Average precision, candidate / issued | F1, candidate / issued | Recall, candidate / issued |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2024 | 7,356 | 1,241 | 0.250 / 0.275 | 0.322 / 0.317 | 0.365 / 0.489 |
| 2025 | 7,705 | 2,731 | 0.554 / 0.607 | 0.385 / 0.563 | 0.281 / 0.813 |
| Both years | 15,061 | 3,972 | 0.389 / 0.521 | 0.359 / 0.483 | 0.307 / 0.712 |

Across both years, precision was 0.431 for the candidate and 0.365 for the issued model. Brier scores were 0.19390 and 0.22330, compared with 0.19418 for the holdout-prevalence reference. The candidate mean score was 0.167 and the issued mean score was 0.467, with weak-label prevalence 0.264. The paired 95% whole-group bootstrap interval for candidate-minus-issued F1 is −0.216 to −0.058 using 5,000 resamples across the 94 spatial groups. These resamples retain paired observations over both years within each group. Spatial dependence across groups and weak reference errors remain possible.

Applying the same issued previous-summer cover gate to both scores retained 12,135 samples and 2,441 mapped positives. When gate failures count as negative predictions, candidate F1 was 0.214 and issued F1 was 0.310. The paired group interval for the difference was −0.156 to −0.051.

The candidate learned exclusively from loss targets dated 2019–2023. The prior dataset linked to the issued model report by SHA-256 contains 2,264 training records from 2024 and 2,835 from 2025, plus 369 and 669 validation records, respectively. The geographic holdout is fresh for both artifacts. The time holdout applies to the candidate. The comparison combines differences in training geography, exposure to test-year conditions, and model configuration.

## Audit files

The experiment files are under `run/district-ml-20261206`. `split.json` locks geography and years. `development.npz` and `holdout.npz` contain the compact feature data. `frozen/selection.json` binds the candidate weights and threshold to the development dataset hash. `scores.npz` records both per-sample probabilities, source tile indexes, projected pixel coordinates, and the fixed cover-gate flags. `evaluation.json` gives the aggregate and annual comparisons. `support-and-provenance.json` records support by tile and year, the SHA-256 fingerprints for all 342 locked composites and their scene metadata, and the source land-cover COG URLs and ETags. Scene provenance describes the acquisitions recorded by the cache. Hydrographic, seasonal, or human causes require independent evidence.

To rebuild the experiment, run `ml.district_experiment` in the order `plan`, `pin`, and `development`. Fit the candidate with `ml.retrain fit` on the extracted development dataset. Pass that selection file and development dataset to the `holdout` stage. The holdout dataset records the selection hash before extracting the reference targets.

Run the following commands to reproduce the comparison using the retained model and datasets.

```sh
experiment=run/district-ml-20261206
ml/.venv/bin/python -m ml.retrain evaluate \
  --holdout "$experiment/holdout.npz" --frozen "$experiment/frozen" \
  --published ml/artifacts/loss.json --prior-dataset ml/cache/loss-impact.npz \
  --output "$experiment/evaluation-recheck.json"
ml/.venv/bin/python -m ml.district_experiment scores \
  --plan "$experiment/split.json" --holdout-data "$experiment/holdout.npz" \
  --selection "$experiment/frozen/selection.json" --issued-cover ml/artifacts/cover.json \
  --output "$experiment/scores-recheck.npz"
```
