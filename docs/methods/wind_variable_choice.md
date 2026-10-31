# Wind variable choice for the high_wind hazard

This memo documents the Cal-Adapt LOCA2-Hybrid wind variable
selected for the v0.1 high_wind hazard, the methodological caveats
inherent in that choice, and what a future Class 2 / Class 3
analysis would do differently.

## Reconnaissance

The LOCA2-Hybrid daily catalog exposes three wind-related variables
through climakitae:

| CMIP6 short name | climakitae display name | Component |
|---|---|---|
| `wspeed` | "Wind speed at 10m" | scalar wind speed magnitude |
| `uas` | "West-East component of Wind at 10m" | u (eastward) vector component |
| `vas` | "North-South component of Wind at 10m" | v (northward) vector component |

All three are at 10 m above ground, daily timescale, native LOCA2
3 km grid, and aligned to the same time index as the temperature
and precipitation variables already used by `extreme_heat`,
`extreme_cold`, and `drought`.

## Selected variable: `wspeed`

The high_wind hazard uses **`wspeed`** (scalar daily-mean wind
speed at 10 m). Reasoning:

* The hazard's indicator is `annual_max_daily_wind` — the highest
  daily-mean wind speed observed in each year of the horizon.
  `wspeed` is exactly the right input for that.
* Computing magnitude from the vector components (`sqrt(uas² +
  vas²)`) would in principle give the same answer; using the
  pre-computed scalar avoids per-day re-derivation and keeps
  bias-correction provenance consistent (the LOCA2 producers
  bias-correct `wspeed` directly rather than reconstructing it
  from the bias-corrected vector components, which can be
  inconsistent).
* The vector components remain available for future indicators
  that need direction (e.g. flagging facilities downwind of
  identified Diablo / Santa Ana corridors).

Units expected: m/s. The slow integration test in
`tests/test_data_source_cal_adapt.py::test_live_fetch_sacramento_wspeed_one_year`
spot-checks this by asserting daily values sit comfortably below
50 m/s.

## Caveat — daily mean is not gust

`wspeed` is the **daily-mean** wind speed. ASCE 7 design wind
speeds are **3-second peak gust** values. The two are different
beasts:

* A daily-mean wind of 15 m/s (~33 mph) is a sustained-windy day.
  Diablo / Santa Ana events at the high end of the daily-mean
  distribution typically reach 18-22 m/s.
* A 3-second peak gust of 50 m/s (~110 mph) — the lower bound of
  ASCE 7 Risk Category II design pressures along the California
  coast — corresponds to a daily-mean wind speed substantially
  below 50 m/s. The gust-to-mean ratio depends on terrain,
  surface roughness, and atmospheric stability; typical values are
  1.5-1.7 over open terrain and higher over complex terrain.

This means **the framework's high_wind indicator captures
*trend* and *exposure* rather than *design-load compliance*.** A
facility flagged "high" under this indicator is one whose
sustained windiness is increasing over time and exceeds typical
California daily-mean wind. A Class 2 wind study using
WRF-hourly output (which Cal-Adapt also publishes for a smaller
4-GCM ensemble) or a site-specific micro-meteorological survey is
required before any structural design decision.

## A reduced ensemble, scored and disclosed — added 2026-10-05

LOCA2 publishes `wspeed` for **11 GCMs historical and 10 under SSP3-7.0**
(CESM2-LENS, FGOALS-g3, KACE-1-0-G and TaiESM1 do not publish it;
HadGEM3-GC31-LL has no SSP3-7.0). That is fewer than the 15 / 14 models
behind the temperature and precipitation hazards. There is no all-model wind
variable, so `high_wind` is scored under the disclosed reduced-ensemble
exception in [`ensemble_handling.md`](ensemble_handling.md) decision 3.
Provenance carries `reduced_ensemble: true`, and the workbook's `ensemble_gcms`
column reads "10 (reduced: wspeed)".

## What Cal-Adapt does *not* publish at LOCA2 daily resolution

* **Sub-daily wind**, including 3-second gust. The LOCA2 hourly
  and 10-minute catalogs do not extend to wind speed in the v1
  release.
* **Wind direction** as a single variable. Recoverable from
  `uas` / `vas` but not pre-computed.
* **Maximum daily wind** (as opposed to mean). Some climate
  catalogs publish `sfcWindmax`; LOCA2-Hybrid does not.

The WRF dynamical-downscaling catalog (4 bias-adjusted models)
does serve hourly winds, which would let a future hazard module
compute a daily *max* wind speed and approximate gust statistics
through gust-factor multipliers. That work is sequenced for
v0.3-v0.4, not Round 2.

## v0.2 and beyond

The following enhancements are flagged for future rounds, not on
the v0.1 critical path:

* Daily-max wind from WRF hourly (gust-factor approximation).
* Direction-aware sectors keyed to Diablo / Santa Ana corridor
  geometry.
* A separate ASCE 7-aligned indicator using gust statistics from
  a site-specific micrometeorological dataset where available.

## References

* Cal-Adapt Analytics Engine variable catalog —
  https://analytics.cal-adapt.org/data/catalog
* climakitae 1.4.x release notes — confirm `wspeed` is in the
  LOCA2-Hybrid daily catalog.
* ASCE 7-22 — Minimum Design Loads for Buildings and Other
  Structures, Chapter 26 (Wind Loads). Defines the 3-second-gust
  basis for design wind speeds.
* Larsén, X.G. et al. (2018), *Surface gust wind speed estimation
  in extra-tropical cyclones using the WRF model*, IEEE PVSC. A
  representative reference for gust-factor methodology that a
  v0.3 WRF-based indicator could adopt.
