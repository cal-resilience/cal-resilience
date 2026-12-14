# High wind — domain background

This is the climate-science companion to
[`cal_resilience/hazards/high_wind.py`](../../cal_resilience/hazards/high_wind.py)
and the
[walkthrough notebook](../../notebooks/09_high_wind_walkthrough.ipynb).

## The headline caveat: daily mean is not gust

The framework's `high_wind` hazard reports the **annual maximum of
daily-mean wind speed** at 10 m, in m/s. This is a *trend and
exposure* indicator, not a *design-load* indicator.

ASCE 7 design wind speeds — used for structural sizing of
buildings — are **3-second peak gust** values. Daily mean is
fundamentally different:

* A daily-mean wind of 15 m/s (~33 mph) is a sustained-windy day.
  Diablo / Santa Ana events at the high end of California's
  daily-mean distribution typically reach 18-22 m/s.
* A 3-second peak gust of 50 m/s (~110 mph) — the lower bound of
  ASCE 7 Risk Category II design pressures along the California
  coast — corresponds to a daily-mean wind speed substantially
  below 50 m/s. The gust-to-mean ratio depends on terrain,
  surface roughness, and atmospheric stability; typical values are
  1.5-1.7 over open terrain and higher over complex terrain.

A facility flagged "high" under this indicator is one whose
**sustained windiness is increasing over time and exceeds typical
California daily-mean wind**. A Class 2 wind study using WRF-hourly
output (which Cal-Adapt also publishes for a smaller 4-GCM ensemble)
or a site-specific micrometeorological survey is required before
any structural design decision.

For the methodology decision and what Cal-Adapt does and does not
publish, see
[`docs/methods/wind_variable_choice.md`](../methods/wind_variable_choice.md).

## What high wind means for buildings

Operationally, sustained wind drives:

* **Envelope wear and component loosening.** Sustained wind
  loadings cycle facade fasteners, gutter mounts, roof flashing,
  and rooftop mechanical equipment.
* **HVAC infiltration penalty.** Air-leaky envelopes lose
  conditioning more rapidly under wind pressure; daily-mean wind
  is the right scale for predicting *operating-cost* impact.
* **Falling-debris hazard.** Trees, signs, equipment cladding —
  events triggered by sustained wind, not just gusts.
* **Wildfire-risk amplification.** Co-located with the wildfire
  hazard's Diablo / Santa Ana corridor concern; high-wind days
  *during* fire season are the canonical Diablo event.

Daily-mean does NOT capture:

* **Single-event gust failures.** Roof tear-off, glass breakage,
  cladding lift — design loads operate at gust scale.
* **Tornado / microburst statistics.** California tornado risk is
  low; the LEED v5 template's tornado hazard is a separate cell
  scored by the framework as `non_classified` for California per
  `config/hazards.yaml::ca_material`.

## What the indicator reports

Single indicator: `annual_max_daily_wind` — for each year of the
horizon, take the maximum daily-mean wind speed; average across
years to get the per-(GCM, horizon) value. Pattern A continuous-
ensemble: 17/50/83 percentile aggregation across GCMs, cross-GCM
agreement classification.

Three categorical bands (`config/thresholds.yaml::high_wind`):

```yaml
high_wind:
  annual_max_daily_wind:
    medium_lower_bound: 12   # m/s, about 27 mph daily mean
    high_lower_bound: 18     # m/s, about 40 mph daily mean
    direction: ascending
    units: m_per_s
```

The bands were lowered from 20 / 30 m/s in May 2026: those values
suit gusts, and a daily *mean* of 20 m/s almost never occurs, so
every facility scored `low`. Daily-mean wind is not the 3-second
peak gust used in ASCE 7 design.

* **low** (< 12 m/s): the typical California facility.
* **medium** (12-18 m/s): elevated sustained wind in the windiest
  day of a typical year. Diablo / Santa Ana exposure or a coastal
  high-wind microclimate.
* **high** (≥ 18 m/s): a sustained-wind extreme. Rare: in statewide
  run 020, 1 to 20 of 26,285 buildings depending on the horizon.

The indicator needs daily wind speed, which 10 of the 15 LOCA2-Hybrid
models publish, so it is scored on that disclosed reduced ensemble
([`ensemble_handling.md`](../methods/ensemble_handling.md) decision 3).

## California-microclimate reality

Most California public buildings are in low-to-moderate wind
environments. Expect prototype results to land in `low` for most
of the eight prototype facilities. The interesting cases are:

* **Diablo Range corridor** (East Bay, eastern Contra Costa,
  Alameda) — Altamont Pass is the wind-energy industry's icon for
  sustained Diablo winds.
* **Santa Ana corridor** (Los Angeles, Ventura, Riverside,
  San Bernardino, San Diego) — sustained downslope wind from the
  Mojave with documented fire-season impact.
* **Coastal headlands and gaps** (Cape Mendocino, Carrizo Plain
  end, Banning Pass) — exposed terrain with sustained pressure
  gradients.

If the prototype run flags every facility low, that's
**methodologically correct** — it matches operational reality.
The hazard exists in the framework for completeness with the
LEED v5 template and to surface trend-direction signal when SSP3-7.0
projections shift California's typical-wind regime.

## Limitations

* **Daily mean, not gust** (the headline caveat above).
* **No wind direction.** Direction-aware indicators that key
  facilities to Diablo / Santa Ana corridor geometry are deferred
  to a future module that consumes Cal-Adapt's `uas` / `vas`
  components.
* **No sub-daily resolution.** WRF dynamical downscaling
  publishes hourly winds for 4 GCMs; a v0.3 indicator could
  approximate gust statistics from the WRF subset.
* **No interaction with topography.** A facility downslope of a
  pass receives wind speeds substantially different from the
  3 km-grid-cell average.
* **WRF domain boundary returns "NA", not low.** A facility outside
  Cal-Adapt's WRF California domain — offshore islands (Catalina),
  or a small number of urban-infill / coastal cells where the
  3 km-grid wind data is unavailable for all 4 WRF models — scores
  "NA" at the per-percentile category fields (rendered as
  `[NA, NA, NA]` in the ensemble bracket and `na` agreement). This
  is *not* a bug and *not* an indication of low wind risk; it means
  the WRF dynamical-downscaling grid did not produce a usable
  value at that point. Observed v0.1.x portfolio runs: ~4 of 423
  facilities. Reviewers should treat NA wind cells as "screening
  inconclusive" rather than "low risk", and flag for a Class 2
  site-specific wind assessment if the building is in a known
  wind corridor (Bay Area frontal-passage stations, Coachella
  Valley, southern California marine layer transitions).

## v0.2+ enhancements

* **Daily-max wind from WRF hourly.** Approximate gust statistics
  via gust-factor multipliers.
* **Direction-aware sectors** keyed to Diablo / Santa Ana corridor
  geometry.
* **Site-specific wind data integration** (e.g. local met station
  records or NREL Wind Toolkit point queries) for facilities
  flagged medium-or-high.

## How this maps to LEED v5

LEED v5 lists `high_wind` (Hurricane / Tornado / High-Wind Areas)
as one of the 16 climate-resilience hazards. For California the
hazard maps onto the high-wind component (hurricanes and tornadoes
are flagged `non_classified` in the framework's California-material
filter). The framework populates the four Class 1 columns
(Current, Service Life, Exposure, Risk) from the indicator;
columns 5-7 emit the v0.1 placeholder until Tier 2 building data
is in hand.

## References

* Cal-Adapt Analytics Engine — `wspeed` daily LOCA2-Hybrid
  downscaling. https://analytics.cal-adapt.org
* `docs/methods/wind_variable_choice.md` — variable selection
  rationale.
* ASCE 7-22, Chapter 26 — Wind Loads. The 3-second-gust basis
  for design wind speeds.
* Larsén, X.G. et al. — gust-factor methodology a v0.3 indicator
  could adopt.
