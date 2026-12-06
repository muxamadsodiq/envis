# E.N.V.I.S. · Uzbekistan Land Observatory

## Submission scope

1. Compare real quality-masked Uzbekistan NDVI for 2018–2025, using consistent seasonal windows. Show country-scale resolution, acquisition dates, valid coverage and missing data. NDVI is vegetation activity.
2. Show all eight Bo‘stonliq summers from Sentinel-2 on the 10 m analysis grid, along with the Chimgan–Chorvoq pilot. Publish the forest-cover and candidate-loss downloads, clear-observation coverage, annual candidate areas within mapped protected boundaries, and dated evidence on potential causes.
3. Run a small CPU baseline and retain a portable inference artifact. Measure agreement with reference products on held-out spatial groups. Use the archived imagery at 80 blinded coordinates to organize independent review. Report manually reviewed reference results separately when 50 qualifying points have been reviewed.
4. Use Sentinel-1 VV only with a matched acquisition geometry and record the exact acquisitions. Radar can corroborate a change signal when optical data are missing. It does not measure NDVI.
5. Show crop screening against climate, soil, terrain and dependable irrigation. Regional crop statistics provide context. Farm-level traffic-light results require the farmer's inputs.
6. Alert on new eligible evidence with event-level deduplication. Use a dry run until a specific recipient ID is configured.

## Execution

The public dashboard runs from the versioned data in this repository. Regenerating the district composites and certain training inputs uses the earlier Falakus forest preprocessing package (`forest`) and its calibrated caches. The collector and publishing scripts document that dependency.

The application and jobs live in `~/foruzspase` on the assigned Ubuntu host. Local source and lightweight artifacts are mirrored for testing. Use CPU for preprocessing, first training, and serving. GPU training is optional and uses the same data splits and checkpoint format. Modal's current RTX PRO 6000 price is approximately $3.03/hour for GPU time alone. Budget GPU, CPU, and memory together and use a single bounded invocation. The budget available for this work is at most $26 after the requested $4 reserve.

The new deployment serves public map data only. Private bot and compute credentials are kept outside the web root. Readouts show source, scope, status and quality of evidence in each feature.
