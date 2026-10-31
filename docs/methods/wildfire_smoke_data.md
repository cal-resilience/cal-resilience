# Wildfire smoke — data source reconnaissance and v0.2 deferral

This memo documents the Round 4 reconnaissance on wildfire-smoke
data sources for the LEED v5 wildfire_smoke hazard, why the v0.1
release defers the implementation, and what v0.2 would do
differently. The reasoning here parallels
[`docs/methods/wind_variable_choice.md`](wind_variable_choice.md):
identify the candidate data products, document what's available
and what's not, and pick the cleanest path forward — but in
this case the picked path is "wait for v0.2."

## What the hazard would report

Per the LEED v5 template's wildfire smoke hazard, the framework's
intended indicator is:

* **`smoke_days_above_35`** — count of days per year with
  PM2.5 above 35 µg/m³ (the EPA AQI Unhealthy-for-Sensitive-
  Groups boundary), averaged across each year of the horizon.

The hazard is a Pattern A continuous-ensemble hazard following the
extreme_heat / drought architectural template: per-GCM ensemble
propagation, p17 / p50 / p83 percentiles, agreement classifier.
That's the right shape because California's projected smoke
exposure is climate-driven (longer fire seasons, larger fires
under warming-and-drying trajectories) and inherits the GCM
ensemble uncertainty from the underlying climate projections.

## Reconnaissance: Cal-Adapt has no PM2.5 product

Cal-Adapt's Analytics Engine (accessed via climakitae 1.5.2) does
**not** publish a wildfire-smoke or PM2.5 product as of
2026-04-26 reconnaissance.

Specifics of the catalog inspection:

* The data catalog is an `esm_datastore` instance with 8,416
  paths covering 17 source GCMs plus ERA5 reanalysis.
* Experiments published: `historical`, `reanalysis`, and the
  three SSP scenarios (`ssp245`, `ssp370`, `ssp585`).
* Tables published: `1hr`, `day`, `mon`, `yrmax`.
* Variable IDs: ~50 distinct, all climate variables (temperature,
  precipitation, wind components, surface fluxes, humidity,
  geopotential height, etc.).
* No PM2.5, no smoke days, no aerosol, no air-quality variables.
* String-search across the 8,416 paths for `smoke|fire|aerosol|
  pm25|pm2_5` returns zero matches.

The Cal-Adapt web front-end at
https://analytics.cal-adapt.org/data/ does not currently list a
separate smoke product either. The Cal-Adapt team has discussed
adding chemistry-aware variables in future releases (per
LOCA2 / WRF community reports) but no public release date is
known as of this writing.

## Decision: defer to v0.2

Round 4's wildfire_smoke implementation is deferred to v0.2 as a
separate research task. The v0.1 release will ship with 10 of 11
LEED v5 California-material hazards implemented; wildfire_smoke
remains a registered stub that returns `NotImplementedError` from
its `assess()` method.

The pipeline's pre-existing handler at
`cal_resilience/pipeline.py:211` catches `NotImplementedError`
and continues; the LEED workbook's wildfire_smoke columns will
report not-yet-implemented in the combined run 007 output rather
than producing an erroneous score from a fabricated data source.

## No partial proxy since the 0–20 km rings were retired

Until statewide-run-017, the wildfire hazard's 0–20 km
`multi_ring_exposure` indicator was described here as a partial
smoke proxy: a facility within 20 km of a large fire-prone area got
a `medium` or `high` wildfire score that partly reflected probable
smoke exposure. It was a weak proxy even then. 20 km is
ember-cast distance, not the 100–200 km plume distance behind
California's worst smoke days, and plume direction was ignored.

The rings were replaced by a 0–500 m near-field exposure score
(dev#375; `wildfire_methodology.md`, Indicator 2). That score measures
building-scale fire exposure and is **not** a smoke proxy. No
wildfire indicator now stands in for smoke, and smoke exposure is
unassessed until one of the sources below is wired in. That is the
honest position; the old proxy blurred two hazards.

## v0.2 candidate data sources

Surveyed in approximate order of methodological cleanliness for
a Class 1 screening framework. None has been adopted; the v0.2
work item starts with a deeper survey.

### 1. A future Cal-Adapt smoke product

If the Cal-Adapt Analytics Engine publishes a PM2.5 product in a
future release, v0.2 would adopt it as the primary source. The
existing `CalAdaptSource` adapter and the Pattern A architecture
(see `cal_resilience/hazards/extreme_heat.py` and
`cal_resilience/hazards/drought.py`) would extend cleanly.

Effort: ~1 week. Source-adapter extension + new hazard module +
threshold calibration + walkthrough + domain doc.

### 2. EPA AirNow historical PM2.5 monitoring station data

The EPA AirNow program publishes historical PM2.5 data at
monitoring stations across California. Backward-looking only
(no climate projections), and station-based rather than gridded
(California has ~80 PM2.5 monitors with regional gaps).

This would let v0.2 score a "historical smoke days exposure"
indicator that is methodologically Class 1 but explicitly
*not* a future projection. Pattern: closer to FEMA NFHL than
to Pattern A — a deterministic-spatial lookup against a static
historical record. Would need:

* A new `EpaAirNowSource` adapter (downloads station-level
  daily PM2.5 history from the EPA AirNow API).
* A nearest-station lookup with regional-coverage caveats.
* Recalibrated thresholds reflecting the historical period
  rather than projected.
* Clear documentation that this hazard is historical-only.

Effort: ~2 weeks. New source adapter is the bulk of the work.

### 3. NOAA HYSPLIT smoke forecasts

NOAA's HYSPLIT trajectory model and the operational smoke
forecasting product produce real-time smoke-plume forecasts for
short windows (1-3 days). These are operational forecasts, not
climate projections — they would not be suitable for the
framework's forward-looking screening, but they could feed a
Class 2 addition for site-specific operational planning at the
2-3 day horizon.

Not on the v0.2 path; flagged as a future Class 2 enhancement.

### 4. WRF chemistry-aware downscaling

The Cal-Adapt WRF ensemble (4 dynamically-downscaled bias-
adjusted models) does not currently include chemistry-aware
variables. If a chemistry-aware extension becomes available, it
would be the methodologically ideal source — direct PM2.5 output
from a regional climate model with explicit fire and chemistry
representation.

Not on the v0.2 path; flagged as a future v0.3+ enhancement
contingent on Cal-Adapt or community publication.

## Walkthrough deferred

The walkthrough notebook
`notebooks/13_wildfire_smoke_walkthrough.ipynb` is not produced
in v0.1 (no implementation to walk through). The notebook is a
v0.2 deliverable that lands together with the chosen
implementation path.

## References

* Cal-Adapt Analytics Engine variable catalog —
  https://analytics.cal-adapt.org/data/
* climakitae 1.5.2 release —
  https://github.com/cal-adapt/climakitae
* EPA AirNow historical data —
  https://www.airnow.gov/
* NOAA HYSPLIT —
  https://www.ready.noaa.gov/HYSPLIT.php
* `BUILD_LOG.md` § "Round 4 — wildfire_smoke deferred" —
  the contemporaneous reconnaissance log entry.
* `docs/methods/wildfire_methodology.md` — Indicator 2, the
  near-field exposure score that replaced the 0–20 km rings (not a
  smoke proxy).
