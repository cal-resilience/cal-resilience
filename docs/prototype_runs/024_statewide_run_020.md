# Run 024: statewide-run-020, the mid-century horizon

**Date:** 2026-12-08 (UTC). EC2 us-west-2, warm cache
**Tag:** `statewide-run-020`
**Portfolio:** the SPI portfolio on the run host, reused unchanged (`REUSE_PORTFOLIO=1`): **26,285 facilities**, the same pull (2026-10-19) and the same coordinates as run-019
**Scenario:** SSP3-7.0
**Code:** `0789cfd` (main), via `scripts/run_statewide_release_ec2.sh 020`; `PARALLELISM=4`, `WORKERS=10`
**Input layers:** `input-layers-2026-10-16`, recorded in `input_layers_manifest.json`; identical to run-019's
**Wall clock:** 40 minutes (16:40:08 to 17:20:00 UTC)
**Outputs:** `statewide_results_20261208_171933.tar.gz` (227 MB), 289,135 summary rows and 594,085 hazard-metric rows; log `statewide_run020_20261208T164008Z_0789cfd.log`

This run **supersedes statewide-run-019** as the statewide artifact. It is the first to score
**mid-century (2031–2060)** beside 1961–1990 and 2070–2099 (#72; `ensemble_handling.md`,
"Horizons"; `sea_level_rise.md`, "Mid-century"). No method changed: the bands are the same at every
horizon, and sea-level rise reads the OPC 2024 High value for 2050 at mid-century.

## The run was clean

- 26,285 facilities; **0 skipped, 0 failures**; no errors in the log; no SPI sign corrections.
- Model counts unchanged: 14 GCMs for drought and heat; `10 (reduced: wspeed)` for high wind;
  `8 (reduced: wspeed, hursmin)` for wildfire compound; 13 for water supply where scored by runoff.

## Nothing moved from run-019

- **Summary:** all 28 existing columns are identical in all 289,135 rows. The six mid-century columns
  are appended after them.
- **Hazard metrics and water supply:** byte-identical.
- **GeoJSON:** every existing property and coordinate is identical; `mid_century_<hazard>` is added.
- **Indicators:** no value differs. 494 water-supply rows differ only in their import context, the
  live Lake Oroville storage reading from CDEC. It is not scored.

## Mid-century

Low / medium / high, number of facilities:

| | 1961–1990 | **2031–2060** | 2070–2099 |
|---|---|---|---|
| extreme heat | 14,005 / 6,409 / 5,871 | **5,687 / 7,413 / 13,185** | 284 / 7,540 / 18,461 |
| drought | 26,285 / 0 / 0 | **8,163 / 12,313 / 5,809** | 4,565 / 11,741 / 9,979 |
| wildfire | 18,073 / 1,550 / 6,662 | **8,319 / 11,304 / 6,662** | 2,129 / 16,574 / 7,582 |
| extreme cold | 11,102 / 11,794 / 3,389 | **18,025 / 6,179 / 2,081** | 22,629 / 2,101 / 1,555 |
| sea-level rise | 26,285 / 0 / 0 | **26,199 / 0 / 86** | 25,887 / 0 / 398 |
| high wind | 24,390 / 1,877 / 18 | **24,326 / 1,939 / 20** | 24,551 / 1,733 / 1 |

- **Extreme heat:** `high` more than doubles by mid-century, to 50.2%. The indicator that sets it often
  differs from 2070–2099: `days_above_95f` governs 8,167 of the 13,185 mid-century `high`,
  `days_above_threshold` 4,222 and `cdd_65f` 796. In Riverside, Yolo, Sacramento and Kern counties
  99% or more of facilities are already `high`; Los Angeles is at 40%.
- **Drought:** 22.1% `high`, concentrated in Riverside (1,298 facilities), Fresno (603), Kern (602),
  Kings (484, every facility) and San Bernardino (477).
- **Wildfire:** the `high` set does not change from 1961–1990. It comes from the fire hazard zone;
  no facility reaches the compound fire-weather `high` band (45 days) by mid-century. What changes is
  `medium`: 9,754 facilities rise to it, all set by `compound_fire_weather_days`.
- **Sea-level rise:** 86 facilities are exposed by 2050, against 398 by 2100: Solano 41, Monterey 27,
  Humboldt 6.
- **High wind has no steady trend.** For 54 facilities the mid-century category lies outside the other
  two, most of them moving across the 12 m/s band edge by about 0.1 m/s (12.0, 12.1, 11.9). One
  drought facility does the same.
- **The same at every horizon:** earthquake, flooding, landslides and tsunami by design. Water supply
  too: 8,137 facilities are set by a groundwater band that has no projection, and all 3,253 scored by
  runoff are `low` throughout.

**Agreement across models at mid-century** (robust / likely / contested): drought 3,102 / 19,809 /
3,374; extreme heat 19,262 / 7,023 / 0; extreme cold 23,344 / 2,941 / 0; wildfire 19,543 / 6,742 / 0;
high wind 26,002 / 283 / 0.

## Check on the mid-century scores

The category, likely range and agreement flag were recomputed outside the framework from the published
indicator values and bands for extreme heat, extreme cold, drought, high wind and wildfire. **All
131,425 rows match.**

A first run on 2026-12-07 (`6462172`, never published) left `mid_century_governing_*` blank in 312
sea-level-rise rows: facilities exposed by 2100 but not by 2050. #73 fixed it, and this run repeats the
first with those rows filled (`exposure_at_2050`, `not_exposed`). No category changed.

## Limitations carried forward

Those of the [run 023 memo](023_statewide_run_019.md): reduced ensembles for high wind and wildfire,
screening bands for compound fire weather, Hargreaves as the lower PET, water supply scored for 43% of
facilities, and unpinned portfolio, CDEC feed and software versions. The mid-century wildfire result
depends on the 22 / 45-day bands in particular.

## Status

statewide-run-020 is the current statewide artifact. Run-019's categories remain valid; run-020 adds to
them. Publication follows proposal 0011: the aggregates (`statewide-run-020-aggregates`) with the
public release, the per-building release after the DGS notice period, then Zenodo, where run-020
becomes the first version of the concept record.

Notice was given to DGS on 2026-12-13, when the repository went public and the aggregates were
published; the window runs to 2027-01-15. Withheld or aggregated: none so far.
