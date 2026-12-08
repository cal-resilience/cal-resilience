# Run 023: statewide-run-019, method corrections before the public release

**Date:** 2026-12-04. EC2 us-west-2, warm cache
**Tag:** `statewide-run-019`
**Portfolio:** the SPI portfolio on the run host, reused unchanged (`REUSE_PORTFOLIO=1`): **26,285 facilities**, the same pull (2026-10-19) and the same coordinates as run-018
**Scenario:** SSP3-7.0
**Code:** `7552d0a` (main), via `scripts/run_statewide_release_ec2.sh 019`; `PARALLELISM=4`, `WORKERS=10`, `PIN_LAYERS=1`
**Input layers:** `input-layers-2026-10-16`, recorded in `input_layers_manifest.json`; the five layer hashes are identical to run-018's
**Wall clock:** 37 minutes (22:42:05 to 23:19:05 UTC)
**Outputs:** `statewide_results_20261204_231839.tar.gz` (226 MB), 289,135 summary rows and 594,085 hazard-metric rows; log `statewide_run019_20261204T224205Z_7552d0a.log`

> **Superseded by statewide-run-020** ([run 024 memo](024_statewide_run_020.md)), which repeats
> these results unchanged and adds the mid-century horizon (2031–2060).

This run **supersedes statewide-run-018** as the statewide artifact. A review of the methods
against the code before the public release found six defects that change results. Run-019 is the
first statewide run with all six corrected:

| Correction | Hazard | Memo | PR |
|---|---|---|---|
| Cooling degree days counted on the daily mean, not the daily maximum; bands back to 1500 / 3000 | extreme heat | `degree_days.md` | #67 |
| Hargreaves PET on each day's own day of year (it had drifted about 0.75 day a year) | drought | `drought_spei.md` | #68 |
| Fire hazard zone and 0–500 m measure read at the building when the climate cell is substituted | wildfire | `off_grid_facilities.md` | #68 |
| OPC 2024 sea-level table (the code held a draft); High stays the scored scenario | sea-level rise | `sea_level_rise.md` | #68 |
| Ensemble agreement from the span of the p17 / p50 / p83 categories, as the memo defines it | all climate hazards | `ensemble_handling.md` | #68 |
| Fuel-dryness test with an exact sum over 180 days (rounding had decided it); bands 22 / 45 days | wildfire | `wildfire_methodology.md` | #69 |

A seventh change alters text, not scores: groundwater corroboration is switched off and every
water-supply record now says so (`water_supply_drought.md`, #68).

The input layers and the portfolio are the same as run-018's, so every difference below comes
from these corrections.

## The run was clean

- 26,285 facilities; **0 skipped, 0 failures**; no errors in the log; no SPI sign corrections.
- Model counts unchanged: 14 GCMs for drought, heat and cold; `10 (reduced: wspeed)` for high wind;
  `8 (reduced: wspeed, hursmin)` for wildfire compound; 13 for water-supply B2 where scored by runoff.
- 1,121 facilities sit on a cell with no climate data and use the nearest land cell (1.5 to 5.1 km),
  the same facilities as run-018.
- The post-run check found no change under `cal_resilience/` or `config/`.

## What moved from run-018

| hazard | change |
|---|---|
| **wildfire** | 13,402 facilities change service-life category (12,099 down, 1,303 up) and 9,567 current category |
| **drought** | 5,395 change service-life category (4,548 up, 847 down); current is `low` by construction |
| **extreme heat** | 6,960 change current category and 818 service-life, all down |
| **sea-level rise** | 157 change service-life category, high → low |
| the other seven | **row-identical** in category; agreement flags change (below) |

Low / medium / high, number of facilities:

| | run-018 | **run-019** |
|---|---|---|
| wildfire, current | 8,785 / 9,531 / 7,969 | **18,073 / 1,550 / 6,662** |
| wildfire, service life | 1,388 / 5,918 / 18,979 | **2,129 / 16,574 / 7,582** |
| drought, service life | 6,205 / 12,162 / 7,918 | **4,565 / 11,741 / 9,979** |
| extreme heat, current | 9,060 / 9,260 / 7,965 | **14,005 / 6,409 / 5,871** |
| extreme heat, service life | 284 / 6,722 / 19,279 | **284 / 7,540 / 18,461** |
| sea-level rise, service life | 25,730 / 0 / 555 | **25,887 / 0 / 398** |

### Wildfire

- **Service-life `high` falls from 72.2% to 28.8%.** The measurement behind the correction
  (`wildfire_methodology.md`, correction 2026-12-03) predicted 29.0% for the facilities on their own
  cell. Most of run-018's climate-driven `high` came from the rounding residue in the fuel-dryness
  test.
- **Governing metric** (service life): `compound_fire_weather_days` 15,944 (was 17,650),
  `fhsz_class` 10,263 (8,602), `near_field_exposure_500m` 78 (33). With the compound term mostly
  `medium`, `high` now comes mainly from the hazard zone and the near-field measure.
- **Geography:** Central Valley counties change most: Sutter, Yolo, Merced, Kings, Glenn and Modoc
  go from 92–100% `high` to 0–6%. Almost all of these buildings are outside the fire hazard
  zones (1,908 of 1,953 `non_classified`); the residue had pushed them to `high`.
- **1,303 facilities move up**, 1,287 of them set by compound fire weather: cells where the
  corrected test counts more fire-weather days than the coded one.
- **Off-grid facilities:** of the 1,121, the at-point hazard class changes value for 196 and the
  0–500 m score for 672, now read at the building rather than the substitute cell.
- **Agreement across models:** robust 13,160, likely 12,940, contested 185 (run-018: 5,270 /
  16,918 / 4,097).

### Drought

- **Service-life `high` rises from 30.1% to 38.0%.** Baseline values are unchanged (median 0.06, as
  the −1.5 cutoff requires); the change is in the projection.
- **Where:** up in the interior valleys and the North Bay, most in Fresno (438 facilities), San
  Joaquin (409), Napa (339), Kings (268), Butte (266) and Sonoma (237). Stanislaus, San Joaquin,
  Madera and Merced go from no `high` to 74–99%. Down along the southern coast: San Diego (252),
  Orange (150), Santa Barbara (134) and Los Angeles (123).
- **Why it is larger than the memo's sample suggested.** The drifting day of year moved peak
  radiation into autumn by late century, where it met cooler days, so projected PET was too low
  where summers are hot. The 45-cell sample in `drought_spei.md` found 5 cells changing category at
  end-century; statewide, 20.5% of facilities change.
- **Penman-Monteith** (reported, not scored) still reads higher than Hargreaves for 69% of
  facilities (median 0.263 against 0.235), so Hargreaves remains the lower of the two, by less than
  before.

### Extreme heat

- **Current:** 6,960 facilities move down; run-018's memo correction counted 6,978 whose current
  category only `cdd_65f` held up. The other 18 keep their category on the corrected values.
- **Service life:** 818 high → medium, the number the correction predicted.
- `cdd_65f` now governs no service-life category (826 in run-018). Napa (99% → 48% `high`) and
  Monterey (44% → 10%) change most.

### Sea-level rise

- 157 facilities move from `high` to `low` at service life, the number the correction predicted:
  they lie above the OPC 2024 High value for 2100. Contra Costa changes most (72 → 5 facilities).

### Ensemble agreement

The flag now follows the memo for every climate hazard, so its counts change without any category
changing: drought robust 4,761 / likely 16,209 / contested 5,315 (run-018: 1,790 / 18,003 / 6,492);
extreme heat 19,708 / 6,577 / 0; extreme cold 23,406 / 2,879 / 0; high wind 25,824 / 461 / 0.

## The governing metric

All **274,240** scored categories are reproduced by their governing indicator, the same count as
run-018. Roles across the 594,085 indicator rows: governing 274,240, co-governing 147,267,
contributing 89,298, reported (not scored) 83,280. Against run-018, co-governing fell by 11,343 and
contributing rose by the same amount: 9,407 in extreme heat (the corrected `cdd_65f` ties less
often) and 2,078 in wildfire, less 142 moving the other way in sea-level rise.

## Limitations carried forward

- **Reduced ensembles:** high wind 10 models, wildfire compound 8.
- **The compound fire-weather bands (22 / 45) and the 180-day window are screening choices,**
  derived from the statewide measurement in `wildfire_methodology.md`, not from fire records.
- **Hargreaves is the lower PET** for drought for most facilities; Penman-Monteith is reported,
  not scored.
- **Water supply** is scored for 43% of facilities, every `NA` with a reason. The groundwater band
  is not corroborated by observed decline or subsidence.
- **The SPI portfolio and the CDEC context feed are not pinned.**
- **Software versions are not pinned:** the dependency files set minimums only.

## Status

statewide-run-019 is the current statewide artifact. **Run-018 is superseded for wildfire, drought,
extreme heat and sea-level rise**, and for the agreement flag throughout; its other categories match
this run. Publication follows proposal 0011: the aggregates (`statewide-run-019-aggregates`) with the
public release, the per-building release after the DGS notice period, then Zenodo, where run-019
becomes the first version of the concept record.
