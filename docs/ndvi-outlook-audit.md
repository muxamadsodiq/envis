# NDVI outlook audit

The issued December 5, 2026 outlook uses a seasonal median with a damped recent anomaly. Its evaluation contains eligible observations through November 16, 2026. The audit reproduced all 45 published area-by-horizon metric records. Both trained ridge candidates failed the development gate, so the issued forecast and interval method remain in use.

## Development and freeze

Each candidate fit a separate pooled ridge model for each horizon, using an intercept and recent local NDVI anomalies to correct the seasonal median. The seasonal variant added target-month sine and cosine terms and their interactions with the recent median anomaly. The regional fits use equally weighted eligible regional observations. The national aggregate was excluded from those fits because it overlaps the regions.

The 2022 folds trained on eligible earlier observations from 2021. The 2023 folds trained on eligible observations from 2021–2022. Each validation year starts at the first forecast origin of that year. The comparison uses the same regions, origins, target months, and horizons for all models. The source code fixes the standardized ridge penalty at 0.1. A candidate needed at least a 1% improvement over the issued method in mean annual development MAE and no annual degradation above 5%. The source cohort, results, and selection are recorded in a plan before reading holdout outcomes.

| Development targets | Regional predictions | Issued method MAE | Recent ridge MAE | Seasonal ridge MAE |
| --- | ---: | ---: | ---: | ---: |
| 2022 | 322 | 0.01580 | 0.02669 | 0.02462 |
| 2023 | 364 | 0.01854 | 0.01882 | 0.01848 |
| Equal-year mean | | 0.01717 | 0.02275 | 0.02155 |

The ridge candidates increased mean annual development MAE by 32.5% and 25.5%, respectively. The holdout stage evaluated the issued method and its existing seasonal benchmark only.

## Held-out performance

Targets are the 2025–2026 rows eligible at the issue date. Regional metrics pool the published first-level regions by eligible target and keep the national aggregate separate. Bias is forecast minus observed NDVI. Interval coverage is the fraction of scored observations inside the nominal-80% empirical range. Interval width is the average full width after applying the published physical bounds.

| Area | Lead | Predictions | Issued MAE | Issued RMSE | Issued bias | Seasonal MAE | Interval coverage | Mean width |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Regions | 1 month | 177 | 0.0226 | 0.0326 | −0.0091 | 0.0307 | 78.0% | 0.0707 |
| Regions | 2 months | 177 | 0.0258 | 0.0367 | −0.0154 | 0.0307 | 70.6% | 0.0722 |
| Regions | 3 months | 177 | 0.0279 | 0.0385 | −0.0196 | 0.0307 | 67.8% | 0.0708 |
| National | 1 month | 14 | 0.0133 | 0.0191 | −0.0083 | 0.0218 | 57.1% | 0.0219 |
| National | 2 months | 14 | 0.0175 | 0.0220 | −0.0127 | 0.0218 | 42.9% | 0.0247 |
| National | 3 months | 14 | 0.0195 | 0.0238 | −0.0160 | 0.0218 | 42.9% | 0.0261 |

Regional coverage for one, two, and three months fell from 83.6%, 86.3%, and 87.7% in 2025 to 74.0%, 59.6%, and 53.8% in 2026. For the three-month regional lead, 2026 MAE was 0.0358 and mean bias was −0.0338. The national two- and three-month ranges covered 3 of 9 eligible targets in 2026. The issued method reduced MAE versus the seasonal median at all three leads. Its longer-lead and national ranges undercovered in this holdout.

The original 2024 interval calibration includes eight area–horizon forecast origins before January 1, 2024, the effective model-selection freeze date. Removing these origins leaves the empirical radii, held-out coverage, and interval widths unchanged for the scored observations. The 2024 calibration counts for evaluated regions span 7–11 observations per horizon before this adjustment. National calibration uses 10 observations per horizon. This limits precision about future forecast coverage. Temporal and regional dependence also reduce the effective number of independent observations. [Split conformal prediction under non-exchangeable data](https://jmlr.org/papers/v25/23-1553.html)

## Observation support

- The evaluation covers 20 of 23 source month labels from January 2025 through November 2026. August–October 2025 are absent from the monthly manifest for this issue. Thirteen first-level regions contributed eligible holdout targets. Tashkent City contributed none. The national evaluation covers 14 monthly targets. The 177 regional results per lead share these same seasons and weather patterns across areas.
- The source represents one selected 16-day, nominal 500 m Terra NDVI composite per month label. Means change when clouds, snow, and quality screening change the set of usable pixels. Each time-series observation requires at least 50% valid-area coverage. Evaluated targets also require enough prior same-month observations to form the seasonal median. [NASA MOD13A1.061](https://doi.org/10.5067/MODIS/MOD13A1.061)
- The rolling evaluation uses composite end dates to simulate availability. It omits provider delays and historical download or ingestion times. The outlook estimates regional mean NDVI in this observation stream. Each interval summarizes prior local forecast errors.

## Reproduction

Run the following commands from the project root. Development writes the plan without using post-2023 observations. Evaluation checks the pre-2024 data hash and reads the issued outlook only after the plan exists. Output files go under `run/ndvi-outlook-experiment`.

```sh
ml/.venv/bin/python scripts/ndvi_outlook_experiment.py develop
ml/.venv/bin/python scripts/ndvi_outlook_experiment.py evaluate
```
