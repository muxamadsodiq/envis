# Optional FIRMS active-fire context audit

This audit uses NASA FIRMS official yearly country point CSVs for Uzbekistan, 2018–2025. The dashboard shows the nearest eligible detection when the FIRMS index and district release share a generation. [Archived audit](http://84.13.144.171/data/forest/context/firms-fire/edb03fef601dfdd1/report.html)

The frozen district generation is `2026-12-05T19:39:12.054296+00:00`, candidate SHA-256 `edb03fef601dfdd117cf0509586ba5c4ee8cfe49eee25038251266d72f399252`. Files are under `web/data/forest/context/firms-fire/edb03fef601dfdd1/`: `report.html`, `summary.json`, `hotspots.geojson`, and `verification.json`.

## Official data and provenance

The [NASA FIRMS archive page](https://firms.modaps.eosdis.nasa.gov/download/) links its public [yearly country service](https://firms.modaps.eosdis.nasa.gov/country/). Its [official file index](https://firms.modaps.eosdis.nasa.gov/data/country/yearly_summary_files.txt) listed all 24 files requested: eight years each for `modis`, `viirs-snpp` and `viirs-jpss1` (NOAA-20). The URL structure is `https://firms.modaps.eosdis.nasa.gov/data/country/{sensor}/{year}/{sensor}_{year}_Uzbekistan.csv`. No account, email submission, API key or third-party mirror was used.

All 24 files were retrieved from NASA, totaling 22,458,105 bytes and 283,528 point records. Every file matched its size in the frozen official index; locally calculated SHA-256 checksums, URLs and official update timestamps are recorded in the summary. NASA's index gives byte sizes, not cryptographic hashes. There were zero malformed rows and zero exact duplicate rows. Versions actually present were MODIS `6.03` / `61.03` and VIIRS `2`; the older archive must not be described as uniformly MODIS Collection 6.1.

The NASA [attribute README](https://firms.modaps.eosdis.nasa.gov/data/country/AttributesReadme.txt) identifies WGS84 coordinates, standard/NRT version distinctions, attribution and data-use guidance. [NASA alert notes](https://firms.modaps.eosdis.nasa.gov/alerts/notes.php) explain UTC acquisition times, detection-confidence limitations and reasons fires can be missed. Type 0 is an inferred presumed vegetation hotspot, not proof of forest burning. The full raw country files and frozen district inputs remain in the project's isolated `run/firms-context/` cache; only district-context points and compact provenance are in the optional public artifact.

## Predeclared conservative screen

Accept standard-processed rows with inferred type 0, MODIS confidence ≥80 or VIIRS nominal/high confidence, valid acquisition UTC/date/location/scan/track, and finite nonnegative FRP. Excluded district-context rows remain in the GeoJSON with explicit reasons. UTC HHMM strings retain leading zeros; years are validated against the file year.

The spatial screen measures point-centroid to candidate-polygon distance in UTM 42N, EPSG:32642. Its radius is half the reported scan/track diagonal: `500 × sqrt(scan_km² + track_km²)` metres. This circle is a deliberately broad proximity screen. Pixel orientation and geolocation error are unavailable, so it is not an actual footprint, burned perimeter, or proof of overlap. Centroids inside the candidate are reported separately.

Each association has one of four temporal relations:

- Between summer windows: September 1 of the preceding year through June 30 of the candidate year.
- During candidate summer: July 1–August 31, overlapping the composite window; exact before/after timing remains unknown.
- After candidate summer, same year: September–December; these later detections cannot corroborate a preceding summer change.
- Outside the comparison interval: retained visibly to avoid conflating same-place detections from another year.

The model year is the first persistent summer under its own method, not an independently measured event date. This audit does not assess a local, dated dNBR pair and never assigns a fire cause. Active-fire hotspots are distinct from the separately archived MCD64A1 burned-area evidence.

## Observed results and limitations

There are 1,315 district/proximity detections across all qualities; 1,046 pass the screen, of which 967 have centroids inside the district. These are detection counts, not independent fire events. One event can create several pixels and repeated observations across satellites.

Across all years there are 2,888 screened candidate–hotspot spatial associations. Of these, 687 fall between the preceding summer and the end of the assigned summer: 520 between summer windows and 167 during the candidate summer. They concern 227 distinct detections and 371 of 11,557 candidate polygons. **Only five of those polygons contain a hotspot centroid; the other associations depend on the coarse-pixel proximity screen. All 11,557 candidate causes remain unknown.** Separately, 337 candidates have same-calendar-year proximity, including detections after the summer; that count is not a causation metric.

This is a detection-only country archive, without observation or clear-sky masks. Per-file first/last detection dates describe recorded country detections, not complete temporal coverage. Missing detections cannot demonstrate no fire. NOAA-20 begins during 2018; NOAA-21 is outside the listed yearly country service used here. Country clipping can omit foreign-centre pixels whose footprints extend into the district. Small/cool fires, clouds, smoke, canopy and timing between overpasses can hide events. No burned hectares, accuracy, responsible party or logging allegation is inferred.

## Reproduction and verification

```sh
ml/.venv/bin/python -m scripts.firms_context \
  --manifest web/data/forest/district/manifest.json \
  --candidates web/data/forest/district/loss.geojson \
  --cache run/firms-context \
  --output web/data/forest/context/firms-fire --map-index
ml/.venv/bin/python -m unittest tests.test_firms_context
```

After a new district generation, use its separately frozen inputs and output key; the existing snapshot refuses mismatched inputs. For this archived run, reproduce with `run/firms-context/edb03fef601dfdd1/district-manifest.json` and `district-candidates.geojson` as inputs. Cached source files avoid repeated country downloads. Output paths use the candidate hash, and summaries also bind the full district manifest hash and generation.

Six focused tests cover time parsing, year validity, confidence/type/NRT filters, temporal boundaries, and missing/corrupt country-file handling. All 34 current app tests passed. Artifact verification independently checked the 24 raw source hashes/sizes, 1,315 coordinates and UTC times against original rows, all 2,888 distances and temporal associations, five centroid-inside candidates, unknown causes, relative links, mobile overflow and public privacy. `verification.json` records final hashes. No live browser render was performed; HTML structure and links were checked.
