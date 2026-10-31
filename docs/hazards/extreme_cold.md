# Extreme cold — domain background

This is the climate-science companion to
[`cal_resilience/hazards/extreme_cold.py`](../../cal_resilience/hazards/extreme_cold.py)
and the
[walkthrough notebook](../../notebooks/08_extreme_cold_walkthrough.ipynb).

## What extreme cold means for buildings

For a courthouse in the Sierra or far-north California, cold-
season exposure is real:

* **Heating system sizing.** HDD (heating degree days, base 65 °F)
  is the standard heating-load proxy. A facility with ~6,000
  HDD/year (typical Sierra) sees an HVAC heating runtime ~3× a
  Central Valley facility's; sustained cold spells push peak load
  beyond design.
* **Freeze-burst risk.** Pipes in unheated voids, parking
  garages, or roof drains can freeze during multi-day cold snaps.
  A facility's freeze-burst exposure scales with the count of
  consecutive sub-32 °F days, not just total frost days.
* **Snow-load roof structures.** This framework's extreme_cold
  hazard does **not** model snow loads — that's a separate
  structural concern that needs Tier 2 building data (roof
  type, allowable load) plus a snowpack hazard layer the
  framework does not yet ingest.
* **Service interruption.** Closed-by-weather days on an alpine
  highway corridor mean rescheduled court calendars and remote
  work that depends on tenant-side IT continuity.

## What the indicators report

Two indicators per horizon (worst-of aggregation):

* **`days_below_32f`** — count of days per year with daily-min
  temperature below 32 °F. The "frost day" count.
* **`hdd_65f`** — annual heating degree days base 65 °F,
  computed on daily mean temperature
  (`tmean = (tasmin + tasmax) / 2`).

Both are continuous-ensemble Pattern A indicators with full per-
GCM propagation, 17/50/83 percentile reporting, and cross-GCM
agreement classification — the same treatment as `extreme_heat`.

## Threshold values

```yaml
extreme_cold:
  days_below_32f:
    medium_lower_bound: 15
    high_lower_bound: 60
    direction: ascending
    units: days_per_year
  hdd_65f:
    medium_lower_bound: 3500
    high_lower_bound: 5500
    direction: ascending
    units: degree_days
```

California ranges that the bands try to cover:

| Region | Approx HDD/yr | Approx frost days/yr |
|---|---|---|
| Coast (SF / SD) | 1,800-2,500 | 0-2 |
| Central Valley | 2,200-2,700 | 5-15 |
| Inland / inland desert | 2,500-3,500 | 10-30 |
| Sierra (mid-elevation) | 4,500-5,500 | 60-100 |
| Sierra (alpine, e.g. Tahoe) | 6,000+ | 100+ |

Most of California's prototype eight courthouses sit firmly in
the `low` band on both indicators. **Tahoe City is the outlier**
expected to land in `high` or `medium`. This is not a defect — it
matches the operational reality of a California courthouse
portfolio.

## Why HDD uses daily mean rather than daily-min

HDD is conventionally computed on the *daily mean* temperature, not
the daily minimum. The framework approximates daily mean as
`(tasmin + tasmax) / 2`, which is the standard NCEI / ASHRAE
proxy. A more accurate daily mean from hourly tas would be
slightly different but the proxy is well within the precision the
v0.1 hazard library aims for.

## Limitations

* **No snow load.** Snow weight on roofs is a structural risk,
  not a thermal one. Modelled separately when v0.2 or later
  introduces a snowpack indicator (likely SWE-based, fed by
  Cal-Adapt's hydrology variables).
* **No freeze-thaw cycling for envelope materials.** The number of
  daily transitions across 32 °F drives concrete spalling,
  asphalt cracking, and gutter degradation. Counted differently
  than frost days; deferred to v0.2.
* **HDD is a proxy, not a load model.** Actual heating energy
  depends on building envelope, HVAC efficiency, occupancy, and
  setpoint discipline — Tier 2 properties not in the v0.1
  portfolio property list.
* **Cold spells, not frost days, drive freeze-burst.** Three days
  at 25 °F is the operational risk; 30 separate days at 31 °F
  rarely is. A future cold-spell-count indicator would be the
  right addition.

## How this maps to LEED v5

LEED v5 lists extreme cold as one of the 16 climate-resilience
hazards. The framework populates the four Class 1 columns
(Current, Service Life, Exposure, Risk) from the two indicators;
columns 5-7 emit the v0.1 placeholder until Tier 2 building data
is in hand. See [`docs/scope.md`](../scope.md).

## References

* Cal-Adapt Analytics Engine — `tasmin` and `tasmax` daily LOCA2-
  Hybrid downscaling. https://analytics.cal-adapt.org
* ASHRAE Fundamentals (latest), Chapter 14 — degree-day
  conventions for heating- and cooling-load estimation.
* CDCR (2023) and DSH (2024-25) Sustainability Roadmaps — the
  HDD reporting convention this framework matches.
