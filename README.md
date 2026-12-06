# E.N.V.I.S. · Uzbekistan Land Observatory

**E.N.V.I.S. helps forestry inspectors in Bo‘stonliq decide where to investigate possible forest loss by comparing Sentinel‑2 observations from 2018 to 2025 and mapping changes in hectares.** It also helps farmers compare crops and planting areas against an irrigation budget before committing land, water and money.

**UZSPACE Hackathon 2026 · Challenge 4 · Deforestation Detection**

[Live dashboard](https://space.muhammadsodiq.com/) · [Bo‘stonliq forest comparison](https://space.muhammadsodiq.com/?view=forest&area=district&before=2018&after=2025) · [Crop and water demo](https://space.muhammadsodiq.com/?view=crops&crop=wheat&layer=budget&maxwater=350&minoutput=3000) · [Pitch deck (PowerPoint)](docs/presentation/E.N.V.I.S.-Pitch.pptx) · [MVP video (YouTube)](https://youtu.be/-6Im79d_H30)

## Why this matters

Forest disturbance in mountain catchments can increase erosion and sediment reaching streams. A ranger or water manager can use the forest map to choose which areas to inspect first, especially near protected areas and the Chorvoq reservoir. Agriculture accounts for about 90% of Uzbekistan’s water consumption. The crop map addresses irrigation demand directly by showing where the same water budget and output target can support different planting options. [Watershed research](https://research.fs.usda.gov/treesearch/42701) · [World Bank irrigation overview](https://www.worldbank.org/en/news/press-release/2025/05/21/uzbekistan-to-modernize-its-irrigation-infrastructure-with-world-bank-support)

## Live demo in two minutes

| Step | Open | What to show |
| --- | --- | --- |
| 1 | [Forest loss · 2018 to 2025](https://space.muhammadsodiq.com/?view=forest&area=district&before=2018&after=2025) | Swipe between the same location in both years. Red polygons appear on the later side. Select a patch to see its coordinates, area, candidate year, model class and the satellite signals behind the score. |
| 2 | [Candidate BOS-02159](https://space.muhammadsodiq.com/?view=forest&area=district&before=2018&after=2025&candidate=BOS-02159) | A **Fire** model example with a dated optical change window and a NASA FIRMS VIIRS detection on 2 July 2025, 214 m from the sample. Try [Logging](https://space.muhammadsodiq.com/?view=forest&area=district&before=2018&after=2025&candidate=BOS-00041) and [Natural change](https://space.muhammadsodiq.com/?view=forest&area=district&before=2018&after=2025&candidate=BOS-01520) to see how the spectral inputs differ. |
| 3 | [Crop screening · Wheat](https://space.muhammadsodiq.com/?view=crops&crop=wheat&layer=budget&maxwater=350&minoutput=3000) | Set **350 mm** of net irrigation and an output target of **3,000 kg of dry matter per hectare of grid cell**. Green cells meet both modeled targets. Switch to sorghum or select a location and open **Compare crops at this site**. |
| 4 | [Forest and GIS context](https://space.muhammadsodiq.com/?view=forest&area=district&before=2018&after=2025) | Select 2022 in the year controls. Toggle **Roads and protected areas** or open **Terrain slope**. Export the selected period as GeoJSON, or download the annual district and protected-area tables. |

The crop screen covers **25 crops**. It uses FAO/IIASA GAEZ scenarios to compare rainfed and irrigated suitability, seasonal net irrigation and modeled output. Uzbekistan’s official 2024 harvest totals provide historical context by region. The Bo‘stonliq crop activity layer uses seasonal Sentinel‑2 observations to distinguish visible activity, no detected seasonal signal and insufficient observations within mapped cropland. [Crop screening method](docs/crop-method.md) · [Official harvest data](docs/crop-production.md)

## Challenge deliverables

| Deliverable | E.N.V.I.S. output |
| --- | --- |
| **Forest and non-forest mapping** | 10 m GeoTIFFs for [2018](web/data/forest/district/forest-2018.tif) and [2025](web/data/forest/district/forest-2025.tif), plus the [2021 ESA WorldCover tree reference](web/data/forest/district/worldcover-2021.tif). |
| **Forest change map** | [NDVI loss raster](web/data/forest/district/ndvi-loss.tif), [candidate year raster](web/data/forest/district/loss-year.tif) and interactive swipe. The analysis includes all eight July–August seasons, including 2022, over the Bo‘stonliq district. |
| **Loss polygons and cause data** | [District GeoJSON](web/data/forest/district/loss.geojson) with patch ID, candidate year, area and GIS context. The [cause data](web/data/forest/context/district-cause-estimates.json) joins on patch ID and provides model class, sampling location, observation window and contributing features. |
| **District and protected-area reporting** | [Annual district CSV](web/data/forest/district/annual.csv) and [annual area by protected boundary](web/data/forest/context/protected-area-annual.csv). Area is reported in hectares. |
| **Accuracy and repeatability** | [Hansen agreement report](web/data/forest/district/hansen-agreement.json), [80 blinded review points](web/data/forest/district/validation-points.csv), and an [independent image review protocol](docs/reference-validation.md). The protocol defines which dated image pairs qualify for Precision, Recall and F1. |
| **Monitoring extensions** | Recent Sentinel‑2 acquisitions, repeated-clear-observation change screening in the pilot, and [Telegram alerts](scripts/telegram_bot.py) for opted-in subscribers. The repository also includes Sentinel‑1 pilot products and [dated optical and thermal case review](docs/firms-spectral-followup.md). |

The published district release covers **5,218.72 km²**. Clear observations were available for **97.20%** of the district at both the 2018 and 2025 endpoints, and **97.36%** in 2022. Candidate mapping uses a baseline tree mask, a **0.18 NDVI decline threshold**, at least two clear observations per eligible pixel, and a **0.10 ha minimum patch area**. Area and dates refer to the published method and observation coverage. [District release manifest](web/data/forest/district/manifest.json)

## AI models we trained

| Model | Training inputs | Where the result is used |
| --- | --- | --- |
| **Tree-cover and annual change models** | CPU-trained on Sentinel‑2 July–August reflectance and reference land-cover labels. Geographic blocks keep nearby pixels and all years at a location together during evaluation. | Tree cover and change layers. The [held-out audit](ml/artifacts/holdout-audit.json) reports F1 of **0.542** for tree cover and **0.612** for change on the reference-tree subset, measuring agreement with mapped labels. |
| **Seasonal cause classifier** | A CPU-trained Random Forest using seasonal Sentinel‑2 spectral changes from labeled disturbance examples. Inputs include NBR and NDMI. | Scores fire, logging and natural degradation from paired summer observations. |
| **Dated cause classifier** | A CPU-trained Random Forest using shorter Sentinel‑2 change windows and nearby NASA FIRMS VIIRS evidence. Training and evaluation use labeled [DISFOR](https://huggingface.co/datasets/JR-DIGITAL/DISFOR) disturbance events grouped by geography. | Scores the same three classes when a shorter observation window is available. The dashboard shows the observation window and contributing features for each estimate. |

The live Bo‘stonliq map shows the published DISFOR-based release of **1,702 dated** and **5,845 seasonal** cause estimates. Open the [Fire example](https://space.muhammadsodiq.com/?view=forest&area=district&before=2018&after=2025&candidate=BOS-02159) to see the class, the Sentinel‑2 observation window, ΔNBR, and the nearby NASA FIRMS VIIRS detection. The displayed score is an uncalibrated model score. [Published district estimates](web/data/forest/context/district-cause-estimates.json) · [District scoring code](ml/score_district_causes.py) · [Independent reference validation](docs/reference-validation.md)

### Cross-continent Random Forest experiment

We refit the seasonal classifier on Mac CPU using **913 European plots** and **53 additional Sentinel‑2 samples representing 47 independent events** in the United States, Australia, and New Zealand. Inputs were before, after, and change values for NDVI, NBR, and NDMI. We held out each of eight outside-Europe regions in turn and compared both models on the same 47 events. Accuracy increased from **31.9% to 48.9%** and macro F1 from **30.8% to 42.5%**. Most of the gain came from natural degradation. Both confirmed Bo‘stonliq fires were misclassified in the local check, so the live map uses the published release above. [Training and evaluation](ml/README.md#cross-continent-cause-classifier) · [Trained weights](ml/artifacts/forest-cause-cross-continent.joblib) · [Evaluation report](ml/artifacts/forest-cause-cross-continent-report.json)

### Near-event Extra Trees model

Adding independently sourced logging and natural-disturbance observations increased macro F1 from **58.2% to 64.3%** on the same 368 held-out DISFOR events in 19 European countries. The model uses near-event Sentinel-2 burn and moisture signals plus NASA FIRMS evidence. See the [trainer, data sources and per-class results](ml/README.md#near-event-mountain-cause-classifier), the [fitted model](ml/artifacts/forest-cause-mountain-firms.joblib) and the [evaluation report](ml/artifacts/forest-cause-mountain-report.json). The published dashboard uses the earlier Random Forest estimates.

## Data and processing

| Product | Source | Scale or coverage |
| --- | --- | --- |
| Forest change and crop activity | Sentinel‑2 L2A, cloud and shadow masking, seasonal composites and spectral indices | 10 m analysis grid in Bo‘stonliq |
| Forest reference | ESA WorldCover 2021, Hansen Global Forest Change and Landsat review imagery | Reference layers for tree cover, product agreement and independent review |
| Fire context | NASA FIRMS active fire and MODIS burned-area observations | Dated context for selected forest-change cases |
| Terrain and boundaries | Copernicus DEM GLO-30 and OpenStreetMap | Slope, aspect, elevation, major roads and protected areas |
| Crop suitability and irrigation | FAO/IIASA GAEZ v5 and Uzbekistan SIAT | 25 crop scenarios on a 5 arc-minute historical climate grid, plus official regional harvests |
| Vegetation monitoring | NASA MODIS MOD13A1 and MOD09A1 | 500 m annual, monthly and eight-day products with observations by region |
| Vegetation outlook | MODIS seasonal history with held-out evaluation | One-, two- and three-month estimates and historical error by horizon |

The data pipeline prepares quality-masked observations, publishes map overlays and download files, and stores release metadata alongside the data. The browser displays the layers in MapLibre. Sentinel‑2 acquisition and MODIS archive checks run every six hours on the deployed server. [Implementation scope](docs/implementation.md) · [Forecast evaluation](docs/ndvi-outlook-audit.md)

## Team

| Member | Role and contribution |
| --- | --- |
| Sherzod Raxmonov | UI/UX Designer and QA Tester |
| Muxammadsodiq Maxammadov | ML and Geospatial Engineering. Processed satellite data, trained models and integrated the outputs into the dashboard. |
| Asilbek G'ofurov | Project Manager |

## AI assistance

Codex assisted with implementation and documentation. Claude Code drafted the pitch presentation. The technical work covers the Sentinel-2 processing workflow, model training and evaluation, and dashboard integration. Evaluation uses the published satellite artifacts and reference checks.

## Run locally

The dashboard serves the versioned data included in this repository. Python 3 starts the local server.

```sh
git clone https://github.com/muxamadsodiq/envis.git
cd envis
python3 deploy/serve.py --port 5175
```

Open [localhost:5175](http://127.0.0.1:5175/). For processing and training, see the [ML setup](ml/README.md). The dashboard lives in [web](web), processing in [scripts](scripts), training and evaluation in [ml](ml), server tasks in [deploy](deploy), and checks in [tests](tests).

The project code is released under the [MIT License](LICENSE). Source datasets retain their respective terms and attributions.
