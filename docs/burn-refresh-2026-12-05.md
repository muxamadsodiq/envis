# Cached MODIS refresh for supplemented district release

The new audited district generation is `2026-12-05T21:46:17.099886+00:00`, candidate SHA-256 `93a3d265ca93a4c8eab76829a7efdaa0883898f14624cc589c5f294650256a6b`. The source manifest and candidate bytes were captured from the public service with matching manifest checks before and after the geometry download.

Named local outputs are under `run/burn-corroboration/93a3d265ca93a4c8/`: `summary.json`, `burn-cells.geojson`, `verification.json`, and the exact `source-manifest.json` / `source-candidates.geojson` snapshots. No deployment, public latest-pointer change, district change or existing archive edit was performed. Only the summary and cell file are intended as the context product; source snapshots remain local provenance.

The refresh re-decoded all 78 existing MCD64A1.061 cached subsets, re-applied quality filtering, and verified every product's three array hashes against the earlier observation audit. It made no satellite-network requests. It independently recomputed positive-area, same-calendar-year intersections for all 7,547 new candidate polygons.

Results: 10 accepted MODIS cell/date observations, 16 overlapping candidates and 7,531 without accepted overlap. Every cause is unknown. All 16 overlap candidates have missing current-version compatible temporal/spectral evidence. No exact normalized geometry/year/burn-cell/date match existed with the preceding generation. Candidate IDs were not used to inherit evidence; no prior dNBR or cause was promoted, including where supplemental endpoint inputs could have changed.

The original MODIS observation retrieval timestamp remains `2026-12-05T18:26:32.527814+00:00`. The separate new `createdAt` is the geometry-refresh time. Six absent catalog months remain explicitly frozen to that retrieval: September 2023; July 2024; May, August, September and October 2025. This refresh did not check current mirror availability. Missing products, unobserved pixels, filtering and small burns mean an absence of overlap cannot establish no fire. Cell counts are not independent fire events, burn perimeters or hectares.

Verification independently checked all 78 product array identities, all 10 native cell QA/date/uncertainty values, and every candidate's same-year positive-area overlaps. Seven targeted tests passed. The resulting cell file exactly matches the previously verified observation cells; only the candidate associations and generation binding changed.

Hashes:

- Summary: `6d5e9c8ea9298db22545eaa04cddc1e88b5f9ad2d238922a8b3d0a1d106bc358`
- Cells: `02cf45e45e63a91a966fcd8da4d1359d92fa15de6f0444423e469c4d3715185e`
- District manifest: `51731e2b742d2a8da8f50f3eb6f5bb47fdbaf514fba710d63fb1b3ee0ebb2199`

Reproduce into a new output directory, preserving the existing result:

```sh
ml/.venv/bin/python -m scripts.refresh_cached_burn_context \
  --prior-summary web/data/context/burn-corroboration/edb03fef601dfdd1/summary.json \
  --prior-manifest run/burn-corroboration/edb03fef601dfdd1/source-manifest.json \
  --prior-candidates run/burn-corroboration/edb03fef601dfdd1/source-candidates.geojson \
  --manifest run/burn-corroboration/93a3d265ca93a4c8/source-manifest.json \
  --candidates run/burn-corroboration/93a3d265ca93a4c8/source-candidates.geojson \
  --cache run/burn-corroboration/cache \
  --output run/burn-corroboration/93a3d265ca93a4c8-reproduction
```

The script refuses an existing result, unchanged generation, changed district boundary, missing cache product, mismatched cache hashes or mismatched previous candidate provenance. Tests cover geometry normalization versus actual shape change and the missing-cache prohibition on network fallback. Scientific definitions and limitations remain in `docs/burn-corroboration.md`; its historical counts refer to its explicitly named older release.
