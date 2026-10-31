# Prototype run 001 — five facilities, extreme heat, live Cal-Adapt data

**Date:** 2026-04-24
**Branch:** `main`
**Scenario:** SSP 3-7.0
**Horizons:** baseline 1961–1990, mid-century 2031–2060, end-century 2070–2099
**Hazard:** extreme_heat only
**Cal-Adapt backend:** LOCA2-Hybrid statistical downscaling, 3 km, daily
**Outputs:** `data/processed/prototype_run_v1.xlsx`,
`data/processed/prototype_run_v1.csv`,
`data/processed/prototype_run_v1_timing.json`

This is the first end-to-end exercise of the framework against live data. The
goal was not to publish an assessment, but to pressure-test the pipeline
(portfolio loading → geocoding → Cal-Adapt fetch → ensemble propagation →
LEED v5 scoring → Excel workbook) on real climate data and document what
worked, what had to be fixed, and what needs more work.

## Setup

### The five facilities

One courthouse from each of five California climate regimes. All geocoded
automatically from the input Property List workbook.

| Profile | Bldg ID | Name | County | Lat, Lon | Built |
|---|---|---|---|---|---|
| Cool coastal Bay Area | `38-A1` | Civic Center Courthouse | San Francisco | 37.780, -122.419 | 1998 |
| Central Valley inland hot | `34-C2` | Juvenile Courthouse | Sacramento | 38.546, -121.341 | 2005 |
| SoCal coastal | `19-AA1` | Catalina Courthouse | Los Angeles | 33.344, -118.326 | 1961 |
| Inland desert | `33-A1` | Family Law Court | Riverside | 33.979, -117.377 | 1997 |
| Sierra / mountain | `31-F1` | Tahoe City Courthouse | Placer | 39.183, -120.126 | 1959 |

Two mild caveats on the sample:

* **Catalina instead of downtown LA.** Several downtown LA courthouses
  (Stanley Mosk, etc.) failed to geocode via Nominatim and were skipped
  rather than swapped. The next LA-County courthouse with a successful
  lookup was the Catalina Courthouse on Santa Catalina Island. Catalina
  is coastal but not urban — the urban-heat-island interpretation of the
  SoCal slot does not hold. Noted for a future prototype run.
* **Tahoe City instead of a foothill.** Tahoe City sits at roughly
  6,230 ft in a glaciated mountain valley; it is colder than the Sierra
  foothill sites originally in mind (Placer or El Dorado at 1,000–3,000 ft).
  That choice exposes a useful edge case — see the results section.

### Geocoding

The full prototype portfolio (423 facilities after four rows are skipped for
missing fields) was geocoded via Nominatim. On the first attempt **0/423**
addresses returned a match. Every request used `"…, CA, 94102.0"` style
zip codes because pandas read the numeric zip column as floats and the
`Facility._coerce_zip` validator just `str()`-ified them. Fixing that
(`fix: zip codes from Excel render as 5-digit strings`, commit `4d1c240`)
took 0/423 → 334/423 successful lookups on the retry. Every one of the
five selected facilities came back from the geocoder with reasonable
coordinates and a Nominatim "importance" score.

## What Cal-Adapt returned

A reconnaissance fetch (`scripts/recon_cal_adapt.py`,
`notebooks/01_cal_adapt_recon.ipynb`, committed in `b4446ca`) requested a
single year of Sacramento tasmax under SSP 3-7.0, LOCA2-Hybrid daily. The
returned `xarray.DataArray`:

* **dims**: `('scenario', 'simulation', 'time', 'lat', 'lon')`
* **shape**: `(1, 62, 365, 2, 2)`
* **units**: `K` (Kelvin)
* **simulation**: 62 members, labelled `LOCA2_<GCM>_r<run>i1p1f1`.
  Several GCMs contribute multiple initial-condition runs (e.g.
  `IPSL-CM6A-LR` has ten, `MPI-ESM1-2-HR` has ten, `CESM2-LENS` has
  ten). Historical returns 70 members (two CESM2-LENS runs the SSP
  subset drops, among others); the 30-year SSP 3-7.0 slice returns 62.
* **spatial resolution**: 0.03125° lat/lon spacing ≈ 3 km — matches the
  published LOCA2-Hybrid grid.
* **NaNs**: 0/90,520 values. Clean payload.

Two things the existing hazard code already handled correctly:

1. `cal_resilience.hazards._climate_utils.reduce_to_point` collapses any
   non-`time`/`simulation` dim by mean, so the `scenario`, `lat`, and `lon`
   dims coming back from climakitae are averaged away without adapter
   changes.
2. `to_fahrenheit` defaults to Kelvin conversion, which matches the
   observed `units="K"` attribute.

### Fixes required for the pipeline to complete

Three bugs surfaced, none of them scientific, all in plumbing. Each was
a small commit:

| Commit | Problem | Fix |
|---|---|---|
| `4d1c240` | Zip codes rendered as floats (`94102.0`), breaking every Nominatim lookup | Coerce numeric zips to zero-padded 5-digit strings in the `Facility` validator |
| `94ea4da` | Disk cache wrote `DataArray` but loaded as `Dataset`, breaking warm-cache reads | Stash a sentinel attr on save and unwrap on load; added a regression test |
| `68183a4` | `Pipeline.__init__` loaded hazards but never imported data-source modules, leaving the registry empty in any script that didn't manually import `cal_adapt` | Add `load_builtin_data_sources()` mirroring `load_builtin_hazards()` and call both |

The bootstrap bug had been masked entirely because the test suite
populates `ds_registry._INSTANCES["cal_adapt"]` by hand before any
`Pipeline.assess_portfolio` call. Test coverage showed 77% but every real
invocation would have hit it.

## Results

### Time above the local Extreme Heat Threshold

EHT is the 98th percentile of daily tasmax over 1961-1990 at each
facility, computed once per facility from the Cal-Adapt baseline fetch.
By construction the baseline p50 of `days_above_threshold` is ≈7 days/yr
(2% of 365). Where the climates really diverge is in the future horizons.

| Facility | EHT (°F) | baseline p50 | mid p17/p50/p83 | end p17/p50/p83 | end agreement |
|---|---:|---:|---:|---:|---|
| SF (38-A1) | 80.96 | 7.33 | 9.6 / 11.1 / 12.3 | 14.4 / **17.2** / 20.8 | **likely** |
| Sacramento (34-C2) | 101.86 | 7.27 | 19.0 / 22.6 / 27.2 | 30.9 / **41.8** / 47.6 | robust |
| Catalina (19-AA1) | 90.73 | 7.27 | 16.2 / 18.1 / 20.3 | 27.6 / **33.3** / 43.0 | robust |
| Riverside (33-A1) | 102.96 | 7.28 | 21.4 / 28.7 / 31.8 | 39.5 / **52.5** / 64.2 | robust |
| Tahoe City (31-F1) | 82.29 | 7.00 | 25.9 / 32.0 / 35.7 | 42.2 / **53.6** / 66.3 | robust |

All values are days/year. Category thresholds (from
`config/thresholds.yaml`): `medium ≥ 10`, `high ≥ 20`.

### LEED v5 row for extreme heat

Extracted from `data/processed/prototype_run_v1.csv`:

| Facility | current | service_life | ensemble_range (service life) | agreement |
|---|---|---|---|---|
| SF | low | **medium** | [medium, medium, high] | **likely** |
| Sacramento | high | high | [high, high, high] | robust |
| Catalina | medium | high | [high, high, high] | robust |
| Riverside | high | high | [high, high, high] | robust |
| Tahoe City | low | high | [high, high, high] | robust |

The numbers track geography: hot inland sites robustly escalate to
`high` by end-century; the cool coastal site holds at `medium` with
contested p83; the alpine site registers as `low` today and jumps to
`high` by end-century because the EHT framing is location-relative (see
caveat below).

There is one scoring subtlety worth flagging. Sacramento, Riverside, and
Catalina register `current = high` or `current = medium` even though the
baseline `days_above_threshold` is ~7 everywhere. That `current` rating
is driven by the `cdd_65f` indicator, where Sacramento sits at 4,372
CDD base 65 °F in the baseline and Riverside at 5,586 — both above the
3,000 "high" threshold. This is the existing threshold calibration
doing exactly what it is designed to do: a Central Valley or desert
facility is a high-cooling-demand building *today*, climate change or
not, and LEED v5 wants that captured in the current-conditions column.
The end-century `high` ratings are driven by `days_above_threshold`
alone.

### What the ensemble spread teaches us — San Francisco end-century

SF is the only facility in the sample where the 62-member ensemble
straddles a category boundary at the service-life horizon. The full
sorted per-member ensemble for `days_above_threshold` at SF end-century:

```
13.0, 13.2, 13.3, 13.4, 13.5, 13.7, 13.9, 14.2, 14.3, 14.3,
14.4, 14.4, 14.5, 14.7, 14.8, 15.4, 15.4, 15.5, 15.6, 15.8,
15.8, 15.9, 16.1, 16.2, 16.5, 16.6, 16.7, 16.7, 16.8, 17.0,
17.0, 17.3, 17.3, 17.3, 17.3, 17.4, 17.6, 17.6, 18.0, 18.5,
18.6, 18.8, 19.0, 19.1, 19.2, 19.7, 19.7, 19.8, 19.8, 20.1,
20.8, 20.8, 21.2, 21.3, 21.3, 21.8, 22.5, 22.6, 23.0, 23.3,
24.8, 25.8
```

Summary statistics: min 13.0, max 25.8, mean 17.6, std 3.1. The p17 /
p50 / p83 triplet is 14.4 / 17.2 / 20.8 — straddling the `medium/high`
boundary at 20 days. 49 members (79%) land in `medium`; 13 (21%) land
in `high`.

The p50 category is `medium`; the horizon's per-GCM worst-indicator
categorisation matches that category for 79% of members. That is right
at the boundary of the `robust` threshold (80%) and therefore classifies
as `likely`. A small calibration change — e.g. moving the
`high_lower_bound` from 20 to 19 — would flip SF end-century to `high
robust`. This is exactly the kind of boundary case the ensemble-handling
memo
([`docs/methods/ensemble_handling.md`](../methods/ensemble_handling.md))
was written to surface, rather than hide behind a single median value.

### Cold vs warm cache wall-clock

| Phase | Wall-clock | Mode |
|---|---:|---|
| **Cold prefetch** (`scripts/prefetch_cal_adapt.py` × 5 in parallel) | **~225 min (3h 45m)** | 5 processes, each sequentially fetching 3 horizons |
| Sum of individual fetches (theoretical sequential cold) | ~931 min (~15.5 h) | 15 fetches × ~60 min average under contention |
| **Pipeline run, cache hot** | **5.4 s first pass / 2.7 s second pass** | Single process, disk cache resolves 15 reads |

Fifteen Cal-Adapt fetches for five facilities × three horizons each.
The per-fetch latency, not the data volume, is the dominant cost: the
catalog-driven `climakitae.get_data` returned lazily in 17 s, but
`.values` (which forces dask compute + stream through S3) took 13.4
minutes for a single 30-year baseline fetch when run alone, and up to
102 minutes for the same fetch when five processes ran concurrently.
12 MB of data in 13 minutes is ~15 KB/s throughput; threaded-dask
experimentation inside a single process showed no speedup, indicating
climakitae's internal concat strategy serialises per-simulation reads.
Parallelism at the OS level (5 processes) is what produced the
~4× effective speedup over sequential.

The warm-cache pipeline is what a notebook user will experience on
every run after the first: a five-facility extreme-heat assessment,
end-to-end, in seconds.

## What is not trustworthy yet

**Threshold calibration.** Every low/medium/high boundary in
`config/thresholds.yaml` is still the first-pass default from the
CDCR/DSH roadmap ranges. The Sacramento/Riverside "current = high"
result above is directly downstream of the 3,000 CDD "high" cutoff;
moving that number shifts every Central Valley facility by one
category. These numbers need a climate-scientist review before
anything is cited publicly.

**Baseline period integrity.** The 1961-1990 historical fetch does
succeed and returns 70 members. The EHTs inferred from it
(SF 81 °F, Sacramento 102 °F, Tahoe 82 °F, Riverside 103 °F) are
plausible for those climates, but this run has not compared them
against an independent reference such as NOAA Climate Normals at the
nearest gauge. That comparison is a clear next step.

**Edge-of-grid facilities.** Two selected sites fall near grid
boundaries and may benefit from a nearest-cell-selection check:
Catalina Island is isolated and the 3 km LOCA2 grid may under-sample
its marine layer; Tahoe City sits in a valley where 3 km resolution
will smooth adjacent ridge/valley temperature contrasts. Sacramento
returned a `(lat=1, lon=2)` grid subset (only one row of cells in the
lat window) whereas the other sites got `(lat=2, lon=2)` — a minor but
worth-noting asymmetry from the ±0.03° bounding box centred on
`38.546 N` falling just outside one grid row.

**EHT location-relative framing.** The Tahoe result (`service_life = high`)
is scientifically correct under the LEED v5 conceptual model — a 50+
days/yr increase over the local historical 98th percentile is a real
adaptation concern for a mountain-valley building not designed for
prolonged heat — but absolute severity differs dramatically from the
Riverside `high`. Users interpreting the Excel workbook need that
context. Updating the facility-sheet legend to make EHT visible in the
output is a small, high-value next task.

**Nominatim failure rate.** 89 of 423 facilities (21%) could not be
geocoded even with the zip fix in place. Most of these appear to be
addresses with suite numbers, unconventional delimiters, or government-
specific landmarks Nominatim does not index. A commercial geocoder
(Mapbox, Esri) or a Nominatim self-host would likely close this gap.

**Prefetch workaround.** The parallel prefetch pattern
(`scripts/prefetch_cal_adapt.py`) is a deliberate workaround for
climakitae's serialised S3 reads, not a design. A Phase B item is to
either (a) batch multiple facilities into a single catalog call or
(b) switch to a direct intake-esm / zarr path that does not go through
the `get_data` concat layer.

## Recommended next steps

1. **Independent baseline validation.** Compare the baseline mean daily
   maxima against NOAA 1991-2020 Climate Normals at the nearest station
   for each facility. If the Cal-Adapt numbers track normals to within
   ~1 °F, call the baseline layer good.
2. **Better SoCal and foothill samples.** Retry with the downtown LA
   courthouses fixed (either via a better geocoder or manual
   coordinates) and a true foothill site (Auburn, Placerville, Redding)
   instead of Tahoe for the Sierra slot. The intent of profile 5 was a
   foothill, not an alpine site; Tahoe is a useful edge case to keep in
   the regression battery but it is not the sample the sensitivity
   intuition was calibrated against.
3. **Next hazard.** Wildfire first (`wildfire.py`) — the data source
   (`CalFireFhszSource`) is already implemented, so it is the shortest
   path from stub to real output. Sea-level rise is similar
   (`OpcSlrSource` exists). Both are good first-contributor targets.
4. **EHT transparency in the output.** Expose the per-facility EHT as a
   cell in each facility sheet so reviewers can see what threshold each
   rating is anchored to. Currently the EHT is in the hazard notes but
   not visible to an Excel reader.
5. **Calibration memo.** Yale methods review — threshold calibration
   against CHAT / CDCR / DSH — is already flagged in `ARCHITECTURE.md`
   §7. This prototype provides five real data points to argue against.

## Commits produced by this run

* `4d1c240` — fix: zip codes from Excel render as 5-digit strings
* `b4446ca` — feat: Cal-Adapt reconnaissance notebook + selection/prototype scripts
* `94ea4da` — fix: disk cache round-trips DataArrays as DataArrays
* `68183a4` — fix: Pipeline bootstraps data-source registry, not just hazards
* (this doc) — docs: first prototype run — five facilities, extreme heat, live data

## Post-v1 updates (2026-04-24)

Three targeted fixes closed gaps this prototype surfaced. Rerunning the
pipeline against the same five facilities, same scenario, same
horizons, warm cache:

### Facility sheets now show the EHT

Each per-facility sheet in `prototype_run_v2.xlsx` opens with an
"About this facility" key/value block: building name, address,
county, geocoded lat/lon, geocoding source, and — for extreme heat —
the location-specific Extreme Heat Threshold in °F. A reader can now
tell at a glance that a Tahoe `high` is anchored at 82 °F and a
Riverside `high` is anchored at 103 °F. Commit `c5aa0b8`.

### Absolute heat indicators resolve the Tahoe / Riverside ambiguity

The extreme-heat module now computes two absolute indicators
alongside the four existing location-relative ones:

* `days_above_95f` (medium ≥ 15 days/yr, high ≥ 45)
* `days_above_100f` (medium ≥ 5 days/yr, high ≥ 20)

End-century (SSP 3-7.0) p50 values:

| Facility | Local-relative days > EHT | Absolute days > 95°F | Absolute days > 100°F | LEED service-life |
|---|---:|---:|---:|---|
| SF Civic Center | 17.1 | 0.6 | 0.1 | medium |
| Sacramento Juvenile | 41.8 | 89.2 | 54.3 | high |
| Catalina | 33.3 | 15.1 | 4.7 | high |
| Riverside Family Law | 52.5 | **116.2** | **76.4** | high |
| Tahoe City | **53.6** | **1.0** | **0.0** | high |

Tahoe and Riverside now look clearly different on the absolute
indicators — Tahoe has ~1 day/yr above 95 °F end-century even under
SSP 3-7.0, while Riverside has 116. Both still score `high` on
the rolled-up service-life rating because aggregation stays on
worst-of-all, but the indicator table itself tells a reviewer
immediately that "Tahoe high" and "Riverside high" are two very
different operational exposures. A Yale methods reviewer can switch
to a two-axis aggregation (worst of location-relative OR worst of
absolute, reported separately) by changing a single step in
`extreme_heat.py`; the module docstring documents the trade-off.

No LEED category flipped for any facility at any horizon under
worst-of-all aggregation — the new indicators reinforce what the
existing four already say for hot sites, and raise the visibility of
the absolute-vs-relative split for cool sites like Tahoe.
Commit `b989a99`.

### Geocoder now has a manual-override path and a Mapbox fallback

Prototype run 001 lost 87 / 423 facilities to Nominatim failures
(21%). Two new paths close that gap:

* **Manual overrides.** `data/raw/manual_coordinates.yaml` is a
  human-editable YAML keyed on `bldg_id`; the portfolio geocoder
  reads it before calling the network. Each entry carries an audit
  `source` string that ends up in `Facility.geocoding_source`. The
  runbook-style protocol is: run Nominatim, dump the still-failed
  `bldg_id` list, hand-verify those addresses in Google Maps, paste
  lat/lon into the YAML, rerun — everything downstream hits the
  cache. Commit `30d3fbe`.
* **Mapbox fallback.** `MapboxGeocoder` is a second implementation
  of the `Geocoder` protocol, opt-in via
  `cal_resilience geocode --provider mapbox`. Reads `MAPBOX_TOKEN`
  from the environment, biases to California, and applies the same
  1 req/sec rate limit as Nominatim. Commit `ae54978`.
  `docs/methodology.md §5.5` explains when to pick each.

The rerun's post-v1 breakdown against the full prototype portfolio:
**336 nominatim, 0 manual, 87 still failed.** The still-failed bldg_ids
are logged at the end of the run and are ready to be promoted into
`data/raw/manual_coordinates.yaml` by hand, or rerun against
Mapbox once an analyst acquires a token.

### Post-v1 commits

* `30d3fbe` — feat: manual coordinate overrides for facilities not in Nominatim
* `ae54978` — feat: Mapbox geocoder as optional paid fallback
* `c5aa0b8` — feat: expose facility EHT in LEED workbook sheet header
* `b989a99` — feat: add absolute days-above-95F and days-above-100F indicators to extreme_heat
* (this doc update) — docs: update prototype run 001 with absolute heat indicators
