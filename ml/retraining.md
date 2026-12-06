# Mac CPU retraining experiment

This experiment keeps the issued PyTorch weights and dashboard separate from new candidates. The targets remain ESA WorldCover 2021 tree cover and Esri/Impact Observatory annual tree-to-non-tree transitions. All performance and calibration estimates measure agreement with mapped labels. Independent review of before-and-after imagery is still required.

## Frozen protocol

Development uses the older partial Bo‘stonliq cache. Original training blocks fit the classifier. Original validation blocks are assigned deterministically to disjoint spatial groups for sigmoid calibration and model selection. Original test blocks are excluded. Change records dated 2024 or 2025 are excluded from training, calibration and selection.

The three histogram-boosted candidates use either the original spectral features or those features with 50 m neighborhood means and standard deviations for NDVI, NBR and NDMI. For loss, neighborhood features are measured before and after and differenced. Invalid neighbors are omitted. The widest models use 15 cover features or 45 loss features. The positive class uses square-root inverse-frequency weighting during fitting. The unweighted sigmoid calibrates estimated probabilities against weak labels on separate spatial blocks. Selection maximizes average precision with a fixed F1 tie-breaker, and the operating threshold maximizes F1 on the selection groups.

The new geographic evaluation was specified before label extraction or candidate fitting. It uses three Sentinel-2 tiles in northern Bo‘stonliq that were absent from both earlier local caches, `583680_4608000`, `606720_4615680` and `614400_4623360`. Cover uses 2021. Change uses 2023 and 2024 as before summers for the 2024 and 2025 target years. The external evaluation checks for shared 2 km groups against every original and development block. It scores only the frozen winner and the issued PyTorch baseline on the same new records. Source imagery is from [Earth Search Sentinel-2 Collection 1 Level-2A](https://github.com/Element84/earth-search/blob/main/docs/collections/sentinel-2-l2a.md). Calibration follows the separation described in the [scikit-learn calibration guide](https://scikit-learn.org/stable/modules/calibration.html).

## Commands

Run from the project root. The optional retraining tests and candidate tooling use the same scikit-learn environment as the earlier boosted comparison.

```sh
uv pip install --python ml/.venv/bin/python 'scikit-learn>=1.4,<2'
PYTHONPATH=../falakus-forest ../falakus-forest/.venv/bin/python -m ml.retrain_holdout

ml/.venv/bin/python -m ml.data --task cover \
  --composites ../falakus-forest/cache/district --scope 'Partial Bo‘stonliq district development only' \
  --output ml/cache/retrain-cover-development.npz --partition development --context-features
ml/.venv/bin/python -m ml.data --task loss \
  --composites ../falakus-forest/cache/district --scope 'Partial Bo‘stonliq district development 2019–2023' \
  --output ml/cache/retrain-loss-development.npz --partition development --context-features --last-label-year 2023

ml/.venv/bin/python -m ml.retrain fit --dataset ml/cache/retrain-cover-development.npz \
  --output ml/runs/retrain-20261206/cover
ml/.venv/bin/python -m ml.retrain fit --dataset ml/cache/retrain-loss-development.npz \
  --output ml/runs/retrain-20261206/loss
```

Record and keep both selection files before building external labels. The exact source snapshot for this run is `ml/cache/retrain-holdout-frozen`. It includes eight composites gathered on the Mac and four completed composites transferred read-only from the existing Ubuntu district cache. All twelve use the same Sentinel-2 reflectance band order, 10 m grid and two-clear-date minimum.

```sh
for task in cover loss; do
  ml/.venv/bin/python -m ml.data --task "$task" \
    --composites ml/cache/retrain-holdout-frozen --scope 'Three new northern Bo‘stonliq holdout tiles' \
    --output "ml/cache/retrain-${task}-external.npz" --partition external --context-features
done

ml/.venv/bin/python -m ml.retrain evaluate --holdout ml/cache/retrain-cover-external.npz \
  --frozen ml/runs/retrain-20261206/cover --published ml/artifacts/cover.json \
  --prior-dataset ml/cache/cover.npz --output ml/runs/retrain-20261206/cover-external.json
ml/.venv/bin/python -m ml.retrain evaluate --holdout ml/cache/retrain-loss-external.npz \
  --frozen ml/runs/retrain-20261206/loss --published ml/artifacts/loss.json \
  --prior-dataset ml/cache/loss-impact.npz --output ml/runs/retrain-20261206/loss-external.json \
  --cover-frozen ml/runs/retrain-20261206/cover --published-cover ml/artifacts/cover.json \
  --prior-cover-dataset ml/cache/cover.npz
```

## Development results on the Mac

| Task | Candidate | Selection AP | F1 | Brier before → after calibration | Fit and calibration |
|---|---|---:|---:|---:|---:|
| Cover | Spectral, 15 leaves | 0.459 | 0.472 | 0.0476 → 0.0268 | 0.53 s |
| Cover | Texture, 15 leaves | 0.513 | 0.518 | 0.0415 → 0.0248 | 0.62 s |
| Cover | Texture, 31 leaves | 0.540 | 0.532 | 0.0392 → 0.0241 | 0.88 s |
| Loss | Spectral, 15 leaves | 0.364 | 0.541 | 0.2320 → 0.2146 | 0.93 s |
| Loss | Texture, 15 leaves | 0.351 | 0.519 | 0.2384 → 0.2237 | 1.50 s |
| Loss | Texture, 31 leaves | 0.335 | 0.518 | 0.2515 → 0.2293 | 1.57 s |

The frozen cover candidate uses 15 features and is 259,753 bytes. The frozen loss candidate uses 27 features and is 113,103 bytes. Loss calibration and selection used five spatial blocks each, with 441 records and 140 positives in selection. That narrow spatial support limits what development scores can say about a new region. The six fits and calibration passes used about six seconds on the Mac. The separate Sentinel-2 acquisition is the slower step.

## Fresh cover check

The three northern 2021 tiles supplied 87,170 observations in 64 spatial blocks, including 6,657 mapped tree pixels.

| Model | Precision | Recall | F1 | AP | Brier |
|---|---:|---:|---:|---:|---:|
| Published PyTorch | 0.835 | 0.632 | 0.719 | 0.835 | 0.0270 |
| Frozen calibrated texture model | 0.877 | 0.599 | 0.712 | 0.855 | 0.0342 |

The paired 2 km block-resampling interval for the F1 change was −0.0347 to +0.0141. The texture candidate improved ranking and precision. Its frozen threshold lost recall and F1. The classifier's raw external Brier was 0.0249 before sigmoid calibration, and 0.0342 afterward. The local sigmoid underpredicted the external mapped-tree prevalence, assigning mean score 0.040 at prevalence 0.076. The external results support keeping the issued model at its existing operating point. The screening protocol kept the calibrated scores frozen.

## Fresh loss check

The new spatial cohort contains 7,179 adjacent-summer records in 18 spatial blocks. Three tiles were screened. One western tile contributed 7,178 eligible records, the central tile contributed one 2025 positive, and the eastern tile supplied no records after the reference-tree and imagery filters. This concentration limits geographic interpretation of the loss check. Of 947 reference positives, 434 are in 2024 and 513 in 2025. The metrics measure weak-label agreement among pixels mapped as trees before each transition.

| Model | Precision | Recall | F1 | AP | Brier |
|---|---:|---:|---:|---:|---:|
| Published PyTorch | 0.204 | 0.562 | 0.299 | 0.266 | 0.2103 |
| Frozen calibrated spectral model | 0.175 | 0.602 | 0.271 | 0.206 | 0.1327 |

The paired 2 km block-resampling interval for the F1 difference was −0.0568 to −0.0025. Gating each loss score by its respective previous-cover model gave F1 0.259 for the candidate pair and 0.283 for the published pair. The candidate was lower in F1 in both years. In 2024 it scored 0.179 versus 0.234, and in 2025 it scored 0.298 versus 0.323. Higher 2025 recall came with lower precision. The candidate lowered Brier error, while a constant score at the observed external weak-label prevalence yields 0.1145 and the candidate still overpredicted that prevalence. The frozen loss model does not warrant promotion.

The source snapshots contain July–August observations. Usable coverage in each evaluated tile-year falls between 95.5% and 99.8%. The median valid pixel has four to five clear dates except for one 2023 northern tile with seven. The image date ranges and providers differ by tile and year. The [machine-readable results](artifacts/retraining-evaluation.json) retain all twelve tile-year inventories, SHA-256 values, label counts, calibration diagnostics, per-year metrics, and paired spatial intervals.

Scoring the complete cover cohort took 0.117 seconds for the calibrated candidate and 0.009 seconds for PyTorch. On the loss cohort it took 0.026 and 0.001 seconds, respectively. These times exclude composite acquisition and feature preparation. Training and inference used the Mac CPU. The issued weights, audit and publication were preserved, and independent manual validation remains pending.
