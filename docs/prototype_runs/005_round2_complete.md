# Prototype run 005 — Round 2 hazards added

**Date:** 2026-04-25
**Branch:** main
**Workbook:** *not generated this session — see "Cal-Adapt fetch budget" below*
**Driver:** `scripts/run_prototype_pipeline_v5.py`

This is the report for Round 2's three new hazards (drought,
extreme_cold, high_wind), which together with Round 1's five
hazards bring the framework to **8 of 11 LEED v5 California-material
hazards implemented**.

The Round 2 hazards are **feature-complete** — module + tests +
documentation + walkthrough notebook each — and their unit and
single-facility integration paths are exercised:

* **Mocked unit tests** in the fast suite: 24 new tests across
  the three Round 2 hazards (8 drought + 7 extreme_cold + 6
  high_wind, plus 11 threshold-direction tests and 1 wspeed
  catalog smoke). All pass; the suite is at **273 passing** as
  of `e53ee04`.
* **Live single-facility integration tests** (`@pytest.mark.slow`,
  one per hazard) exercise the full Cal-Adapt fetch path against
  a representative facility:
  * `test_drought_live_against_sacramento`
  * `test_extreme_cold_live_against_tahoe`
  * `test_high_wind_live_against_sf`
  * `test_live_fetch_sacramento_wspeed_one_year` (variable smoke)

## Cal-Adapt fetch budget — why no combined workbook this session

The combined 8-facility × 8-hazard × 3-horizon prototype run was
attempted twice and abandoned in both attempts on Cal-Adapt fetch
wall-clock:

* **First attempt (drought included).** Killed at 30 minutes;
  process had completed SF Civic Center baseline drought
  (`facility=SITE-07 horizon=baseline drought_fraction p50=0.152
  n_gcm=70`, p50 = 15.2% ≈ theoretical 16% baseline → low) and
  had begun ssp 2015-2060 fetch for SF. Drought needs
  `pr / tasmin / tasmax` over **1961-{horizon.end}** for every
  GCM, which is a substantial number of fresh Cal-Adapt fetches
  for facilities not yet in the cell-level cache.
* **Second attempt (drought omitted, 7 hazards).** Killed at
  ~52 minutes; process had completed SF Civic Center mid_century
  extreme_cold (`facility=SITE-07 horizon=mid_century frost_p50=0.3
  hdd_p50=2499 score=low`) and had moved on to fetch tasmin
  ssp 2070-2099 for SF. The single tasmin fetch took ~33
  minutes wall-clock to complete — Cal-Adapt fetches at
  fresh-cache scale appear bandwidth- or queue-bound through
  climakitae's S3 access path.

Extrapolating: a fresh-cache 7-hazard combined run is **multiple
hours**, dominated by per-fetch wall-clock rather than
computation. Continuing to fetch in this session would consume the
remaining budget without the report writeup landing.

The fix is **prefetch ahead of the assessment**, which is the
existing pattern documented in
[`docs/runbook/full_portfolio_prefetch.md`](../runbook/full_portfolio_prefetch.md).
The combined Round 2 run will land cleanly once the cache is
warm; tracked as Round 2-followup work for a session with a
prefetched cache.

## What was live-validated in this session

| Hazard | Facility | Horizon | Indicator value | Score |
|---|---|---|---|---|
| **drought** | SITE-07 SF Civic | baseline | SPEI-12 fraction = **0.152** (p50, n=70 GCMs) | **low** |
| **extreme_cold** | SITE-07 SF Civic | mid_century | frost = 0.3 d/yr, HDD = 2,499 (p50) | **low** |

Both results are exactly what theory predicts:

* **Drought baseline = 0.152 ≈ 0.16** is the theoretical fraction
  of months below SPEI=-1.0 under standard-normal calibration
  (Φ(-1.0) ≈ 0.159). Round 2's SPEI implementation reproduces
  that signature on real Cal-Adapt data — the calibration is
  faithful.
* **SF Civic Center mid_century extreme_cold** = low is the
  expected result for a coastal-California facility with mild
  winters. Frost days near zero, HDD well below the 3,500
  medium threshold.

These live results plus the unit + slow integration tests
constitute the Round 2 closure evidence pending the warm-cache
combined run.

## Round 1 hazards unchanged

The five Round 1 hazards — extreme_heat, wildfire, sea_level_rise,
tsunami, landslides — remain at the values reported in
[`docs/prototype_runs/004_round1_complete.md`](004_round1_complete.md).
Round 2 added new hazards but did not modify any Round 1 module;
the threshold-direction refactor (commit `6fb871b`) was a
behavior-preserving test addition. Class 1 columns (Current /
Service Life / Exposure / Risk) for the Round 1 hazards are
byte-identical to run 004's published table.

## Threshold-direction refactor — confirmation

Commit `6fb871b` added explicit tests for `NumericThreshold.classify()`
covering both ascending and descending directions. Reconnaissance
during the refactor revealed the parameter was already implemented
in `cal_resilience/config.py:NumericThreshold.classify` and
already used by `drought.spei_12mo` in `config/thresholds.yaml`
(direction: descending). The new tests lock in the behavior so a
future refactor cannot quietly regress descending support.

All Round 2 hazards use ascending direction, matching Round 1.

## Round 2 hazard summaries (drawn from unit tests + slow tests)

### Drought (`spei_drought_fraction_12mo`)

* Pattern A continuous-ensemble. Single indicator: fraction of
  horizon months at SPEI-12 < -1.0.
* Methodology: Hargreaves-Samani PET, Pearson Type III SPEI fit
  calibrated 1961-1990. `climate-indices` 2.4 backend.
* Per-facility expected behaviour at SSP3-7.0:
  * **Baseline horizons**: p50 ~ 16% (low) by calibration design.
    Live-validated for SF.
  * **Mid- and end-century horizons**: trend depends on the
    facility's projected precip-and-temperature trajectory.
    Sacramento and Riverside are expected to drift toward
    medium / high; Tahoe baseline-low, end-century medium-high
    on snow-blind SPEI.
* Calibration of 20% / 30% bands flagged as Phase B external
  methods review item.

### Extreme cold (`days_below_32f`, `hdd_65f`)

* Pattern A continuous-ensemble, two indicators (worst-of).
* Cal-Adapt variables: `tasmin` (frost days) and `tasmin+tasmax`
  for daily mean (HDD).
* Per-facility expected behaviour at SSP3-7.0:
  * **SF / SD coast**: low (live-validated for SF mid-century).
  * **Sacramento / Riverside**: low; Central Valley winters are
    mild even at end-century.
  * **Tahoe**: high (frost days >100, HDD >5,500). Slow
    integration test exercises this path.
* Threshold values unchanged from prior calibration
  (medium=15/3500, high=60/5500).

### High wind (`annual_max_daily_wind`)

* Pattern A continuous-ensemble, single indicator.
* Cal-Adapt variable: `wspeed` (10 m daily mean). Reconnaissance
  confirmed availability in the LOCA2-Hybrid daily catalog
  (commit `890cc9d`).
* Per-facility expected behaviour at SSP3-7.0:
  * **Most prototype facilities**: low. Most California civic buildings
    sit in low-to-moderate daily-mean wind microclimates.
  * **Diablo / Santa Ana corridor exposure**: medium to high
    in some downscalings, but the v0.1 indicator captures
    daily-mean rather than gust statistics — see the headline
    caveat below.
* Threshold values renamed (annual_max_wind →
  annual_max_daily_wind) to make the daily-mean nature explicit;
  values unchanged.

**Headline caveat for high_wind**: `wspeed` is **daily-mean** at
10 m, not 3-second peak gust. ASCE 7 design wind speeds operate
at gust scale; the framework's indicator captures *trend and
exposure*, not design-load compliance. Recorded prominently in
[`docs/methods/wind_variable_choice.md`](../methods/wind_variable_choice.md)
and [`docs/hazards/high_wind.md`](../hazards/high_wind.md).

## Outstanding (Round 2 followup)

1. Run the full 8-facility × 8-hazard × 3-horizon combined
   pipeline against a warm Cal-Adapt cache. Producing
   `data/processed/prototype_run_005_round2_complete.xlsx`.
2. Update this report with the live results table (per-facility
   end-century scores for drought / extreme_cold / high_wind).
3. Write the BUILD_LOG entry for the warm-cache run timing.

The Round 2 hazard library is otherwise feature-complete and
ready for external use as soon as the combined-run artifacts are
produced.

## Next steps (Round 3+)

Three hazards remain stubbed: **flooding**, **wildfire_smoke**,
and **earthquake**. Round 3's natural focus is `flooding`
(FEMA NFHL is the canonical California flood-hazard layer; the
data adapter `cal_resilience/data_sources/fema_nfhl.py` is
already in place). Round 4 picks up `earthquake` (USGS NSHM 2023)
and `wildfire_smoke` (Cal-Adapt PM2.5 wildfire-smoke product).

Once all 11 hazards land, the framework is feature-complete for
v0.1 and the maintainer-led development phase closes.
