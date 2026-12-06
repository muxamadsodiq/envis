# Sentinel-2 forest-change baseline

For the trained cause classifiers and cross-continent results, see [Cross-continent cause classifier](#cross-continent-cause-classifier).

The CPU baseline trains a tree-cover classifier and an adjacent-summer tree-change classifier. Both use calibrated Sentinel-2 July–August reflectance from the existing Bo‘stonliq cache. The feature bands are B04, B08, B11, B12, B03 and B02. NDVI, NBR and NDMI are calculated from those bands. The loss classifier uses before, after and after-minus-before features for each pair.

The cover target is class 10 in ESA WorldCover 2021 v200. The loss target is a tree-to-non-tree class transition between annual 10 m Esri/Impact Observatory maps. Stable-tree pixels form the negative class. Cloud and unclassified pixels are excluded. Both references use Sentinel-2, so held-out scores measure agreement with mapped weak labels. The loss scores apply to pixels mapped as trees before the change. Annual classification and seasonal differences can produce apparent changes. Validation of permanent loss and causes requires independent imagery review.

Spatial splits use 2 km blocks in a common projected CRS with 100 m excluded from each side of each boundary. Every year at a location stays in the same split. Training normalizes features using training data. Validation chooses the checkpoint and operating threshold. Test blocks measure the selected model. The measured class prevalences, confusion matrices and year-by-year results are in [the model report](../web/data/model-report.json).

The cached Bo‘stonliq district footprint is partial. The original pilot is a separate cache. Nationwide evaluation requires consistent annual composites for the larger footprint and held-out regions beyond Bo‘stonliq. The model does not infer cause or certify forest-loss hectares.

## Train locally

Run from the project root with Python 3.12. The cache path below is relative to the sibling Falakus project. Prepared samples and training outputs stay in the ignored cache and runs directories.

```sh
uv venv --python 3.12 ml/.venv
uv pip install --python ml/.venv/bin/python -r ml/requirements.txt

ml/.venv/bin/python -m ml.data --task cover \
  --composites ../falakus-forest/cache/district --scope 'Bo‘stonliq district (cached coverage)' \
  --output ml/cache/cover.npz
ml/.venv/bin/python -m ml.data --task loss \
  --composites ../falakus-forest/cache/district --scope 'Bo‘stonliq district (cached coverage)' \
  --output ml/cache/loss-impact.npz

ml/.venv/bin/python -m ml.train --dataset ml/cache/cover.npz \
  --output ml/runs/cover --batch-size 2048 --epochs 24
ml/.venv/bin/python -m ml.train --dataset ml/cache/loss-impact.npz \
  --output ml/runs/loss --batch-size 2048 --epochs 24

ml/.venv/bin/python -m ml.report --cover ml/runs/cover/metrics.json \
  --loss ml/runs/loss/metrics.json
```

Input files are named `tile-YYYY.npz` in a common 10 m projected metric grid, defaulting to EPSG:32642. Each file supplies six reflectance arrays in the band order above scaled by 10,000 with `-32768` for nodata, a mask of the area, clear-acquisition counts, an affine transform and JSON scene provenance. At least two different clear dates are required in every sampled summer. Use `--crs` when building inputs on a different common metric grid. Optional `--loss-reference hansen` builds Hansen calendar-year loss labels against land with at least 20% mapped canopy in 2000 and no recorded loss. The cached district produced zero eligible 2019–2025 positives for that reference, so that training run has no metrics.

Use a new output directory for a new run. To continue, pass `--resume OUTPUT_DIR/latest.pt` and increase `--epochs` to the new total. Batch size and learning rate stay the same on resume. The dataset checksum ties the checkpoint to the exact prepared samples. A rebuilt or expanded dataset starts a new training run.

## Resume on RTX PRO 6000 Blackwell

Use a Linux GPU host with an NVIDIA driver for the chosen CUDA runtime. An example is the published PyTorch 2.10.0 CUDA 12.8 wheel. RTX PRO 6000 Blackwell has CUDA compute capability 12.0. The preflight runs a small BF16 matrix operation on the selected GPU. A completed epoch writes an atomic checkpoint with the model state, optimizer state, and best validation epoch. Put the run output on storage that persists across sessions.

```sh
python3.12 -m venv ml/.venv
ml/.venv/bin/pip install 'torch==2.10.0' --index-url https://download.pytorch.org/whl/cu128
ml/.venv/bin/pip install -r ml/requirements.txt
FOREST_PYTHON=ml/.venv/bin/python ml/run_rtx.sh \
  ml/cache/loss-impact.npz ml/runs/loss-rtx 40 ml/artifacts/loss-resume.pt
```

Transfer the matching prepared dataset and trusted checkpoint together. On rerun with the same GPU output directory, omit the last argument so the runner finds its own `latest.pt`. CPU resume was exercised on the prepared data. CUDA execution requires the GPU host.

## Portable inference

The model JSON files contain the input feature order, training normalization, dense layers and validation threshold. The inference path uses NumPy and Rasterio. Cover uses `--current` alone. For loss, pass aligned annual composites and interpret scores only where the previous summer had tree cover.

```sh
ml/.venv/bin/python -m ml.infer --model ml/artifacts/loss.json \
  --previous ../falakus-forest/cache/pilot/576000_4592640-2021.npz \
  --current ../falakus-forest/cache/pilot/576000_4592640-2022.npz \
  --output ml/runs/pilot-loss-scores-2022.tif

ml/.venv/bin/python -m unittest discover -s ml/tests
```

The score GeoTIFF preserves the source grid and writes nodata where imagery support is insufficient. Thresholds tuned for weak labels do not give calibrated probabilities of confirmed forest loss. A manually reviewed point report can be attached with `ml.report --manual-report` and remains separate from the model metrics.

Sources: [ESA WorldCover data](https://esa-worldcover.org/en/data-access), [Esri annual land cover series](https://livingatlas.arcgis.com/landcover/), [Hansen GFC 2025 v1.13](https://storage.googleapis.com/earthenginepartners-hansen/GFC-2025-v1.13/download.html), [NVIDIA CUDA compute capability](https://developer.nvidia.com/cuda/gpus), [PyTorch release matrix](https://pytorch.org/get-started/previous-versions/).

## Bounded Modal runner

`ml.modal_rtx` uses the official Modal SDK. The default plan is local. It prints the exact mounted input and output paths. The runner configures one RTX PRO 6000 and one input per container, no retained warm capacity or automatic retries, a 90-second startup timeout and a 120-second execution timeout. Every completed epoch is committed to the existing Volume. Use unique run IDs for independent jobs.

```sh
uv pip install --python ml/.venv/bin/python 'modal>=1.7,<2'
ml/.venv/bin/python -m ml.modal_rtx --volume foruzspase-training \
  --run-id bostanlik-v1 --task loss --epochs 40
```

The mounted input paths for this example are `inputs/bostanlik-v1/loss.npz` and optionally `inputs/bostanlik-v1/loss-resume.pt`. An existing checkpoint under `runs/bostanlik-v1/loss/latest.pt` takes precedence. Before a launch, verify workspace authentication, payment status and the available compute budget, and stage the matching prepared dataset and checkpoint in the Volume. Use the provider workspace spend limit for account-level enforcement. The local estimate includes a reserve and excludes account-level storage and network charges. The current plan estimates USD 0.26 at the reviewed rate of USD 0.000942 per GPU-second. An authorized run requires `--launch --budget-usd AMOUNT`. [Modal GPU support](https://modal.com/docs/guide/gpu) · [Modal pricing](https://modal.com/pricing) · [Modal timeouts](https://modal.com/docs/guide/timeouts) · [Modal Volumes](https://modal.com/docs/guide/volumes)

## Compare algorithms

The included comparison uses the exact same training, validation and test blocks, and uses validation F1 to select the model's threshold. The gradient-boosted classifier uses fixed hyperparameters and the same positive-class weight as PyTorch. The 0.18 NDVI-drop rule in the loss report uses the same test samples.

```sh
uv pip install --python ml/.venv/bin/python 'scikit-learn>=1.4,<2'
ml/.venv/bin/python -m ml.compare --dataset ml/cache/cover.npz \
  --output ml/runs/cover/boosted-comparison.json
ml/.venv/bin/python -m ml.compare --dataset ml/cache/loss-impact.npz \
  --output ml/runs/loss/boosted-comparison.json
ml/.venv/bin/python -m ml.report --cover ml/runs/cover/metrics.json \
  --loss ml/runs/loss/metrics.json \
  --cover-comparison ml/runs/cover/boosted-comparison.json \
  --loss-comparison ml/runs/loss/boosted-comparison.json
```

## Held-out agreement audit

[The reproducible audit](artifacts/holdout-audit.json) uses the frozen model weights, published thresholds and original prepared test records. It reproduces both confusion matrices. Each of 5,000 bootstrap replicates samples whole 2 km blocks with replacement and retains all years in every selected block. Grouping the same blocks into 4 km cells provides a second check on spatial sensitivity. The 95% intervals describe weak-label agreement over the existing test blocks. They omit mapped-label error, remaining spatial dependence and uncertainty outside the partial Bo‘stonliq footprint. [Land-change validation guidance](https://doi.org/10.1016/j.rse.2014.02.015)

| Diagnostic | F1 | 95% interval from 2 km blocks |
|---|---:|---:|
| Tree cover | 0.542 | 0.433–0.620 |
| Loss scores on the reference-tree test subset | 0.612 | 0.476–0.773 |
| Loss with the published previous-summer cover gate | 0.536 | 0.372–0.660 |

Tree pixels account for 3.65% of the cover test records. Always predicting non-tree gives 96.35% accuracy. The tree-cover model has 96.33% accuracy, 78.67% balanced accuracy and 56.59% average precision. That class imbalance makes precision, recall and average precision useful for judging tree detection. [Precision–recall evaluation of imbalanced classifiers](https://doi.org/10.1371/journal.pone.0118432)

One spatial block contains 39.0% of the loss reference positives. The 2025 records account for 495 of 970 positives. Omitting 2025 from the test calculation lowers F1 to 0.463. In 2024 the loss model recovered 5 of 75 positives, and with the published gate it recovered 2 of 75. The 2022 test slice had 228 negative references, leaving recall and average precision undefined.

The deployed-gate diagnostic applies the published previous-summer cover threshold followed by the fixed loss threshold. It tests the same district samples as the loss head, so it measures the effect of the gate within the reference-tree subset. Loss recall changes from 74.85% to 56.70%, with 176 additional false negatives. The dashboard layer depicts continuous scores over its separate pilot footprint. A subsequent gate experiment can select alternatives on validation blocks and verify the chosen rule on separately held-out geography.

The challenge's Hansen cross-check and independent 50-point Precision, Recall and F1 are separate evaluations. Independent manual review remains at 0 of 50 points.

```sh
ml/.venv/bin/python -m ml.audit_holdout
```

## Cross-continent cause classifier

The seasonal Random Forest scores `fire`, `logging` and `natural_degradation`. It uses each of NDVI, NBR and NDMI before and after the event, plus the three differences. The model uses 120 trees with maximum depth 9. The training dataset adds 53 accepted samples in 47 outside-Europe events to 913 [DISFOR](https://huggingface.co/datasets/JR-DIGITAL/DISFOR) plots. Multiple sample points from one event share its training weight and get one evaluation vote.

The European-only baseline and combined model were tested on the same 47 reference events. Each fold held out an entire region and removed outside-Europe training events within 100 km of a test point. The outside-Europe training weight was tuned using spatial splits within the training folds. After evaluation, the published artifact was fitted on all accepted samples. [Trainer](fit_cross_continent.py) · [Model artifact](artifacts/forest-cause-cross-continent.joblib) · [Fold predictions and per-class metrics](artifacts/forest-cause-cross-continent-report.json)

| Class | Reference events | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: |
| Fire | 11 | 25.0% | 27.3% | 26.1% |
| Logging | 13 | 40.0% | 30.8% | 34.8% |
| Natural degradation | 23 | 64.0% | 69.6% | 66.7% |

The new model correctly classified 23 of 47 test events, up from 15 of 47 for the baseline. These results measure agreement with the mapped reference events in this sample. The reference areas can include other changes within a satellite pixel. In the Bo‘stonliq check, the two known fires both received the natural-degradation class. The dashboard serves separate DISFOR-based district predictions, including a dated workflow with FIRMS evidence. [Dashboard cause data](../web/data/forest/context/district-cause-estimates.json)

Training sources include the US [MTBS wildfire perimeters](https://mtbs.gov/product-descriptions), [completed US Forest Service timber harvests](https://services1.arcgis.com/gGHDlz6USftL5Pau/ArcGIS/rest/services/StaticSnapshotForMobile_PastTimberHarvestActivityUSFS/FeatureServer/0), and [US Forest Service forest-damage surveys](https://apps.fs.usda.gov/arcx/rest/services/EDW/EDW_InsectandDiseaseSurvey_01/MapServer/1). Australian records come from [NSW Fire History](https://portal.spatial.nsw.gov.au/server/rest/services/Hosted/NSWFireHistory/FeatureServer/0) and Victoria’s [Harvested Logging Coupes](https://discover.data.vic.gov.au/dataset/harvested-logging-coupes-one-layer-per-logging-season). The New Zealand points are mapped landslides from [Cyclone Gabrielle](https://doi.org/10.17605/OSF.IO/QBMD9).

To refit the model, prepare the European seasonal table with `python -m ml.prepare_cause_data DISFOR_DIRECTORY`. Pair the outside-Europe source records with Sentinel‑2 Level-2A measurements from the local summers bracketing each event. Each input point needs at least two clear dates per window. Use `ml.cause_features.event_features` to build the nine values. Pass each collection as a JSON array of `ready` records carrying `site`, `features`, and `dates`. Run `python -m ml.fit_cross_continent --help` for inputs and output options. The published artifact used scikit-learn 1.9.1, joblib 1.6.0 and NumPy 2.5.5.

## Near-event mountain cause classifier

The CPU experiment uses an Extra Trees classifier with 96 trees, a maximum depth of 10 and class balancing. It compares near-event Sentinel‑2 NBR and NDMI values and changes with NASA FIRMS evidence. An external observation enters the comparison after at least two clear Sentinel‑2 acquisitions on each side of the event on the same tile and relative orbit. The FIRMS variant requires an archive check within 500 m and 10 days of the recorded interval.

The two training variants were compared on the same 368 DISFOR events from 19 European countries. Each fold held out a country and excluded training observations within 50 km of the test points and from the same event. The augmented fit adds 25 observations representing nine logging and five natural-disturbance events. Samples within an event share one vote.

| Class | Held-out events | Baseline F1 | Augmented precision | Augmented recall | Augmented F1 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fire | 23 | 83.6% | 88.5% | 100.0% | 93.9% |
| Logging | 133 | 38.6% | 38.5% | 48.9% | 43.0% |
| Natural degradation | 212 | 52.3% | 62.4% | 50.9% | 56.1% |
| Macro F1 | 368 | 58.2% | | | 64.3% |

Accuracy increased from 48.9% to 53.3% on this test. The fit predicted fire on both documented Bo‘stonliq fire cases. The district still needs independent labels for all three classes to measure local accuracy. The existing web map serves its earlier Random Forest estimates.

[Extra Trees with FIRMS](artifacts/forest-cause-mountain-firms.joblib) · [Spectral-only comparison model](artifacts/forest-cause-mountain-spectral.joblib) · [Full evaluation and augmentation data](artifacts/forest-cause-mountain-report.json)

The additional observations draw on [British Columbia forest opening records](https://delivery.maps.gov.bc.ca/arcgis/rest/services/whse/bcgw_pub_whse_forest_vegetation/MapServer/26), [Victoria harvest records](https://maps.ffm.vic.gov.au/arcgis/rest/services/FPSP_Disturbance/MapServer/3), [GFZ landslide inventories](https://doi.org/10.5880/GFZ.1.4.2023.005), [Cyclone Gabrielle landslides](https://doi.org/10.17605/OSF.IO/QBMD9) and [Rio Grande do Sul landslide mapping](https://hsig.sema.rs.gov.br/arcgis/rest/services/1_RSAGUAS/Mapa_basico_SIGRSAGUA/MapServer/16).

Run from the repository root with scikit-learn 1.9.1, NumPy 2.5.5 and joblib 1.6.0.

```sh
python -m ml.train_mountain_causes
```

The command uses the [prepared DISFOR/FIRMS table and fire checks](data/mountain-causes) plus the additional observations saved in the evaluation report. It writes the refitted models and metrics to `run/mountain-cause-reproduction/`.

### Expanded seasonal cross-continent experiment

The seasonal Random Forest was also evaluated on 62 independent events across North America, Oceania and South America. On this separate benchmark, macro F1 increased from **30.9% to 35.4%** and accuracy from **30.6% to 37.1%**. The two local fire checks were misclassified by the seasonal fit. [Expanded model](artifacts/forest-cause-cross-continent-expanded.joblib) · [Expanded report](artifacts/forest-cause-cross-continent-expanded-report.json)
