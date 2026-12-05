# Run 022: statewide-run-018, building-scale wildfire exposure on pinned layers

**Date:** 2026-10-21. EC2 us-west-2, warm cache
**Tag:** `statewide-run-018`
**Portfolio:** the SPI portfolio on the run host, reused unchanged (`REUSE_PORTFOLIO=1`): **26,285 facilities**. It was pulled for the dev#389 verification run on 2026-10-19
**Scenario:** SSP3-7.0
**Code:** `aa58dcb` (main), via `scripts/run_statewide_release_ec2.sh 018`; `PARALLELISM=4`, `WORKERS=10`, `PIN_LAYERS=1`
**Input layers:** `input-layers-2026-10-16` (SABL, SGMA, i07, NFHL, FHSZ), recorded in `input_layers_manifest.json`
**Wall clock:** 38 minutes (05:35:40 to 06:13:28 UTC)
**Outputs:** `statewide_results_20261021_061301.tar.gz` (226 MB), 289,135 summary rows and 594,085 hazard-metric rows; log `statewide_run018_20261021T053540Z_aa58dcb.log`

> **Correction (2026-12-03): cooling degree days.** In this run, as in every
> statewide run before it, `extreme_heat::cdd_65f` was counted on the daily
> maximum, not the daily mean the methods memo defines. The values are about
> three times the convention, and 6,978 of the 26,285 buildings (26.5%) carry a
> current-horizon heat category that only `cdd_65f` holds up (818, 3.1%, at
> service life). The other hazards and the other heat indicators are not
> affected. See `docs/methods/degree_days.md`, "Correction"; the statewide run
> that follows this one is the first with the corrected indicator.
>
> **Further corrections (2026-12-03).** The same review found five more
> defects in this run, each documented where it lives: drought's Hargreaves PET
> used a drifting day of year (`drought_spei.md`); wildfire read the fire
> hazard zones at the substitute cell for 1,121 off-grid buildings
> (`off_grid_facilities.md`); the sea-level table was a draft that did not
> match OPC 2024 (`sea_level_rise.md`); and the groundwater band was described
> as corroborated when that step never ran (`water_supply_drought.md`). The
> ensemble agreement flag in this run used a share-of-models rule, not the
> memo's (`ensemble_handling.md`). Its wildfire compound fire-weather days rest
> on a fuel-dryness test that rounding decided; most of this run's
> climate-driven wildfire `high` comes from it (`wildfire_methodology.md`,
> correction 2026-12-03).
>
> **Superseded by statewide-run-019** ([run 023 memo](023_statewide_run_019.md)),
> the first run with all six corrections.

This run **supersedes statewide-run-017** as the statewide artifact. It is the first statewide run that:

| Change | PR |
|---|---|
| Reads sha256-pinned snapshots of the five live input layers, with the manifest in the outputs | dev#389 (dev#277) |
| Scores building-scale wildfire exposure, `near_field_exposure_500m` (0–30 / 30–100 / 100–500 m, weights 0.5 / 0.3 / 0.2, bands 0.20 / 0.50), in place of the 0–20 km rings | dev#390 (dev#375) |
| Counts land under overlapping FHSZ polygons once, under its worst class | dev#397 |
| Retries transient USGS NSHM failures and keeps the NSHM cache whole across workers | dev#398 |
| Calls the USGS ASCE 7-22 service at its new address (`ws/building-codes/asce7-22/calculate`); same responses | dev#399 |

Because the layers are pinned, the difference from run-017 is the wildfire change plus a known
portfolio change (below). Nothing moved because a live layer moved underneath the run.

## The run was clean

- 26,285 facilities; **0 skipped, 0 failures**; no SABL server errors.
- Model counts unchanged: 14 GCMs for drought, heat and cold; `10 (reduced: wspeed)` for high wind;
  `8 (reduced: wspeed, hursmin)` for wildfire compound; 13 for water-supply B2 where scored by runoff.
- The manifest lists the five pinned layers and the sha256 of each cache, all matching the lock.

### Two earlier attempts

- **First attempt** (2026-10-19): 35 near-field scores came out above 1, up to
  1.96, on a measure defined in [0, 1]. The SRA and LRA polygons in the FHSZ layer overlap in places
  (1,178 pairs, about 65 km²), and the ring routine counted that land twice. Fixed in dev#397. The fix
  changes 168 near-field scores by more than 0.001 and **no category**.
- **Second attempt** (2026-10-20, `fe367df`): the wildfire values matched the prediction for the fix
  exactly. One facility, SPI-137-3484 (Vallejo), lost its earthquake assessment to a single HTTP 502
  from the USGS designmaps service. Nothing retried it. The NSHM cache was also dropping entries,
  because each assessment worker wrote its own copy over the file, so every run sent some facilities
  back to the service. Fixed in dev#398.

Neither attempt was published. This run, the third, differs from the second only at SPI-137-3484,
now earthquake `high` at 0.82 g as in run-017, and in the service address recorded in the
earthquake provenance (dev#399).

## What moved from run-017

| hazard | change |
|---|---|
| **wildfire** | 2,953 facilities change service-life category and 7,994 current category, all down (below) |
| landslides | 2 facilities, relocated by DGS (below) |
| earthquake | 2 facilities change value but not category, relocated by DGS (below) |
| the other eight | **row-identical** |

### Wildfire

| wildfire | low | medium | high |
|---|---:|---:|---:|
| current, run-017 | 3,754 | 8,199 | 14,332 |
| **current, run-018** | **8,785** | **9,531** | **7,969** |
| service life, run-017 | 441 | 4,136 | 21,708 |
| **service life, run-018** | **1,388 (5.3%)** | **5,918 (22.5%)** | **18,979 (72.2%)** |

- **No facility moves up.** Service life: 2,006 high → medium, 723 high → low, 224 medium → low.
  Current: 3,400 high → low, 2,963 high → medium, 1,631 medium → low.
- **The change is the removal of the km rings.** In run-017 the rings set 8,321 wildfire categories.
  The 0–500 m score now sets 33 alone, all of them current-period categories at a zone edge, and ties
  7,322. It never sets a service-life category on its own: wherever it is the highest of the three
  indicators, the compound fire-weather term ties it.
- **Governing metric** (service life): `compound_fire_weather_days` 17,650, `fhsz_class` 8,602,
  `near_field_exposure_500m` 33.
- **Agreement across models:** likely 16,918, robust 5,270, contested 4,097.
- **Geography:** the largest downgrades are in San Diego (490 facilities), San Luis Obispo (478),
  Los Angeles (341), Santa Barbara (253) and Alameda (246). These are coastal and urban buildings
  that the rings had scored on fire-prone land kilometres away. Every county still has `high`
  facilities; compound fire weather keeps the Sierra and the far north `high` throughout.
- The measured effect matches the table in `docs/methods/wildfire_methodology.md`, which dev#397
  updated to these numbers.

### Portfolio: 15 facilities relocated by DGS

The portfolio on the run host was pulled for the dev#389 verification run, after run-017. In that pull
DGS gave 15 buildings at two state camps their own coordinates instead of a shared camp point:
9 in Humboldt (`SPI-467-*`) and 6 in Solano (`SPI-459-*`), moved 20–344 m. As a result:

- 2 Humboldt facilities change landslide category: SPI-467-33914 low → medium, SPI-467-33917 low → high;
- 2 Humboldt facilities' earthquake PGA moves from 0.84 to 0.85 g, still `high`;
- all 9 Humboldt facilities' wildfire governing metric changes, as it does statewide, with no
  category change.

No other facility's coordinate changed. The SPI list itself is not yet pinned: a run's manifest should
record a snapshot hash of the portfolio too (follow-up to dev#277).

## The governing metric

All **274,240** scored categories are reproduced by their governing indicator, the same
count as run-017. Roles across the 594,085 indicator rows: governing 274,240,
co-governing 158,610, contributing 77,955, reported (not scored) 83,280. Against run-017,
co-governing fell by 3,570 and contributing rose by the same amount: the near-field score ties less
often than the rings did.

## Limitations carried forward

- **The near-field score inherits FHSZ.** It measures fire-prone land near the building, not fuel,
  defensible space or building hardening, and has no terrain or wind
  (`wildfire_methodology.md`, *Honest limitations of the near-field score*).
- **Reduced ensembles:** high wind 10 models, wildfire compound 8. The compound term now sets most
  wildfire categories, so the reduced-ensemble caveat carries more weight than it did.
- **Hargreaves is the conservative PET** for drought; Penman-Monteith is reported, not scored.
- **Water supply** is scored for 43% of facilities, every `NA` with a reason.
- **The SPI portfolio and the CDEC context feed are not pinned.**
- **Software versions are not pinned:** the dependency files set minimums only.

## Status

statewide-run-018 is the current statewide artifact. **Runs 015, 016 and 017 are superseded for
wildfire**; their other columns match this run except for the 15 relocated facilities above (and,
for 015 and 016, drought). Publication follows proposal 0011: a private GitHub Release now; the
Zenodo DOI after the DGS notice period and the M2 flip. Run-017 was never published to Zenodo, so
**run-018 becomes the first version of the Zenodo concept record**.
