# Near-event training inputs

`disfor-near-firms.json.gz` contains the 876 usable observations prepared from [DISFOR](https://huggingface.co/datasets/JR-DIGITAL/DISFOR) by Joanneum Research DIGITAL. E.N.V.I.S. selected dated records, computed before/after spectral features and matched them to the [NASA FIRMS VIIRS archive](https://firms.modaps.eosdis.nasa.gov/data/). The derived DISFOR file follows [EUPL 1.2](LICENSE-DISFOR.txt). It contains the fields needed to reproduce country splits, group events and refit the model.

`bostanliq-fire-checks.json` contains the two documented Bo‘stonliq case checks, with the reference sources, Sentinel-2 observation dates and FIRMS matches. The independent observations added for training are in the [evaluation report](../../artifacts/forest-cause-mountain-report.json).

Run `python -m ml.train_mountain_causes` from the repository root to reproduce the comparison.
