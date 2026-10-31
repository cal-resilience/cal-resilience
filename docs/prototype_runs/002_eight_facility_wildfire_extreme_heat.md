# Prototype run 002 — eight facilities, wildfire + extreme heat, live data

**Date:** 2026-04-24
**Branch:** `main`
**Scenario:** SSP 3-7.0
**Horizons:** baseline 1961–1990, mid-century 2031–2060, end-century 2070–2099
**Hazards:** `extreme_heat` (continuous, ensemble-driven) and `wildfire` (categorical, deterministic point-in-polygon)
**Outputs:** `data/processed/prototype_run_v2.xlsx`,
`data/processed/prototype_run_v2.csv`,
`data/processed/prototype_run_v2_timing.json`,
`data/processed/prototype_run_v2_inspect.json`

This is the second end-to-end prototype run. The goal is to exercise the
*two* hazard shapes the framework now supports — continuous-ensemble
(extreme_heat, 62 LOCA2 GCMs per indicator) and deterministic-categorical
(wildfire, point-in-polygon against CAL FIRE FHSZ) — on the same set of
facilities, side by side. Run 001 covered only extreme_heat on five
facilities; this one adds the wildfire hazard module and three new
fire-relevant courthouses.

## Setup

### The eight facilities

The original five from run 001 plus three picked specifically to
exercise wildfire variation. Selection logic now lives in
`scripts/select_prototype_facilities.py` (replaces the run-001 file
`scripts/select_five_facilities.py`).

| Profile | Bldg ID | Name | County | Lat, Lon | Built | Why |
|---|---|---|---|---|---|---|
| cool_coastal_bay | `38-A1` | Civic Center Courthouse | San Francisco | 37.780, -122.419 | 1998 | (run 001) |
| central_valley_hot | `34-C2` | Juvenile Courthouse | Sacramento | 38.546, -121.341 | 2005 | (run 001) |
| socal_coastal_urban | `19-AA1` | Catalina Courthouse | Los Angeles | 33.344, -118.326 | 1961 | (run 001) |
| inland_desert | `33-A1` | Family Law Court | Riverside | 33.979, -117.377 | 1997 | (run 001) |
| sierra_or_north_coast | `31-F1` | Tahoe City Courthouse | Placer | 39.183, -120.126 | 1959 | (run 001) |
| **north_bay_wildfire** | `49-A1` | Hall of Justice | Sonoma | 38.466, -122.727 | 1965 | Sonoma's reputation for severe wildfire seasons; expected `very_high` |
| **sierra_foothill_wildfire** | `09-A1` | Main St. Courthouse | El Dorado | 38.730, -120.800 | 1913 | Placerville WUI; expected `very_high`. 1913 construction (pre-1950 → adaptive_capacity downgrade) |
| **socal_high_fhsz** | `37-E1` | Juvenile Court | San Diego | 32.794, -117.154 | 1968 | Linda Vista canyon edge; expected `very_high` |

The CAL FIRE FHSZ layer was acquired via the new acquisition
framework (commit `5d4194c`):

```bash
python scripts/acquire_data.py calfire_fhsz
```

This produces `data/interim/calfire_fhsz/fhsz_combined.geoparquet`
(18,222 polygons; 17,267 SRA + 955 LRA), pinned by SHA-256 in
`config/sources.yaml`.

## What CAL FIRE returned

Per-facility FHSZ classifications (constant across all three horizons —
FHSZ is a current-state hazard map, not a climate projection):

| Bldg ID | County | Expected | Observed | Match? |
|---|---|---|---|---|
| 38-A1 | San Francisco | non_classified | **non_classified** | ✓ |
| 34-C2 | Sacramento | non_classified | **non_classified** | ✓ |
| 19-AA1 | Los Angeles | medium-ish? | **very_high** | surprise — Catalina Island chaparral |
| 33-A1 | Riverside | medium-high? | **non_classified** | surprise — downtown LRA, no VHFHSZ |
| 31-F1 | Placer | very_high | **very_high** | ✓ |
| 49-A1 | Sonoma | very_high | **non_classified** | surprise — Hall of Justice is downtown LRA |
| 09-A1 | El Dorado | very_high | **very_high** | ✓ |
| 37-E1 | San Diego | very_high | **very_high** | ✓ |

Three of the eight came back contrary to what the climate-intuition
guess predicted. Each one teaches a real lesson about how FHSZ is
constructed:

- **Catalina (19-AA1) `very_high`.** The Catalina Courthouse is on
  an island, but Catalina is mostly chaparral on steep slopes —
  a textbook fuel/slope/weather composite that drives FHSZ scores
  up. Run 001 used it as the SoCal "coastal/urban" anchor; this
  result is a useful reminder that "coastal" doesn't imply low
  wildfire hazard.

- **Riverside (33-A1) `non_classified`.** The Family Law Court at
  4175 Main St is in **downtown Riverside, an LRA city without a
  VHFHSZ recommendation**. The fire-prone parts of Riverside County
  (Cleveland NF, Idyllwild, Anza Valley) are SRA and would classify
  high or very_high, but the courthouse itself is in dense urban
  fabric.

- **Sonoma Hall of Justice (49-A1) `non_classified`.** Sonoma County
  is famous for the 2017 Tubbs and 2019 Kincade fires, but the Hall
  of Justice at 600 Administration Drive is in downtown Santa Rosa
  — also LRA city, also no VHFHSZ recommendation. The 2017 Tubbs
  fire actually came within ~6 km of this site, but the building
  itself is not in FHSZ jurisdiction. This is the most pedagogically
  important surprise in the set: it concretely demonstrates that
  FHSZ underestimates exposure in incorporated cities surrounded by
  fire-prone wildlands.

(See `docs/hazards/wildfire.md` for the full SRA / LRA / FRA
jurisdictional explanation.)

## Results

### Wildfire (FHSZ, all horizons identical)

| Bldg ID | County | FHSZ | LEED service-life | ensemble_range | agreement |
|---|---|---|---|---|---|
| 38-A1 | San Francisco | non_classified | low | [low, low, low] | robust (deterministic) |
| 34-C2 | Sacramento | non_classified | low | [low, low, low] | robust (deterministic) |
| 19-AA1 | Los Angeles | very_high | high | [high, high, high] | robust (deterministic) |
| 33-A1 | Riverside | non_classified | low | [low, low, low] | robust (deterministic) |
| 31-F1 | Placer | very_high | high | [high, high, high] | robust (deterministic) |
| 49-A1 | Sonoma | non_classified | low | [low, low, low] | robust (deterministic) |
| 09-A1 | El Dorado | very_high | high | [high, high, high] | robust (deterministic) |
| 37-E1 | San Diego | very_high | high | [high, high, high] | robust (deterministic) |

### Extreme heat (end-century p50, SSP 3-7.0)

Run-001 facilities reproduce exactly (cache hit). The three new
facilities are reported here for the first time.

| Bldg ID | County | EHT (°F) | days > EHT (mid / end p50) | end-century mean tasmax | LEED service-life | agreement |
|---|---|---:|---:|---:|---|---|
| 38-A1 | San Francisco | 81.0 | 11.1 / 17.1 | 67.0 | medium | likely |
| 34-C2 | Sacramento | 101.9 | 22.6 / 41.8 | 80.3 | high | robust |
| 19-AA1 | Los Angeles | 90.7 | 18.1 / 33.3 | 76.8 | high | robust |
| 33-A1 | Riverside | 103.0 | 28.7 / 52.5 | 86.8 | high | robust |
| 31-F1 | Placer | 82.3 | 32.0 / 53.6 | 62.1 | high | robust |
| **49-A1** | Sonoma | **95.4** | **14.2 / 22.1** | **76.9** | **high** | **robust** |
| **09-A1** | El Dorado | **100.3** | **27.2 / 50.8** | **79.0** | **high** | **robust** |
| **37-E1** | San Diego | **89.1** | **15.2 / 24.0** | **76.6** | **high** | **robust** |

The Sonoma case is interesting: end-century days-above-EHT of 22.1
sits just over the 20-day "high" threshold, similar to the SF case
in run 001 — only here all 62 GCMs agreed (`robust`) because the
ensemble distribution sits centred on a value comfortably above the
boundary, whereas SF's distribution straddles it (`likely`).

## What the categorical-vs-ensemble distinction teaches us

Compare two facilities side by side:

**Sacramento (34-C2)** — extreme_heat is `high` with `robust`
agreement under climate change; wildfire is `low` with `robust
(deterministic)` because the courthouse sits in downtown LRA. The
LEED v5 row carries:

```
extreme_heat:  high (robust),       ensemble_range=[high, high, high]
wildfire:      low  (robust det.),  ensemble_range=[low, low, low]
```

**Tahoe City (31-F1)** — extreme_heat is `high` (relative-EHT
framing) with `robust`; wildfire is also `high` with `robust
(deterministic)`. Both `high`, but the agreement column tells a
reader they got there for very different reasons:

```
extreme_heat:  high (robust),       ensemble_range=[high, high, high]
wildfire:      high (robust det.),  ensemble_range=[high, high, high]
```

The `(deterministic)` suffix is the load-bearing distinction: it
tells a reviewer that wildfire's `high` is not a 100% GCM consensus
but a single point-in-polygon answer that does not change across
horizons. A reader looking at `prototype_run_v2.xlsx` can distinguish
the two without reading the source code.

This is what the modular-hazard plug-in architecture exists for. The
pipeline drives both shapes through the same `assess_to_leed_row`
machinery; the writer renders both into the same Excel column set;
the categorical-vs-ensemble difference surfaces in a single
identifiable cell (`ensemble_agreement`) rather than fragmenting the
output.

## Open questions for student review

1. **Sonoma `non_classified` vs Sonoma's wildfire history.** The
   2017 Tubbs Fire came within ~6 km of the Sonoma Hall of Justice.
   FHSZ assigns `non_classified` to the courthouse itself (LRA, no
   VHFHSZ recommendation). Does the framework's wildfire indicator
   *adequately* capture exposure for an incorporated facility
   surrounded by fire-prone wildlands? What spatial buffer or
   adjacency rule could surface this case? (Hint: the planned
   `hectares_burned` indicator from a Cal-Adapt projection would
   pick up the surrounding terrain.)

2. **Riverside's wildfire-smoke versus wildfire-flame distinction.**
   Riverside Family Law Court is `non_classified` for direct burn
   risk but is downwind of the Cleveland NF and the San Bernardino
   mountains. Wildfire smoke is the hazard most likely to drive
   indoor-air-quality decisions for that facility, and we have no
   smoke indicator yet. How should the framework handle hazards
   where the relevant exposure is in adjacent terrain rather than
   at the facility coordinates?

3. **Catalina `very_high` vs occupant exposure.** Catalina
   Courthouse is on Santa Catalina Island. The chaparral/slope
   composite drives FHSZ to `very_high`, but the building itself
   has very limited interface with vegetation (small parcel, paved
   civic plaza). FHSZ is a hazard map; building vulnerability is
   separate. How would we ingest building-level WUI compliance data
   (Chapter 7A construction, defensible space audit) to refine
   risk vs hazard?

4. **Why did the 2007 SRA / 2011 LRA layer instead of the 2024 SRA
   / 2025 LRA update?** The 2024 update is published behind a
   token-restricted ArcGIS service the framework's acquisition step
   cannot reach today (see `config/sources.yaml > calfire_fhsz`).
   How much do the rating outcomes shift when the new vintages
   become available? (Implementation: change the
   `processor_config.{sra,lra}_layer_url` and run
   `scripts/acquire_data.py calfire_fhsz --force`.)

5. **The framework's "service-life" rating is invariant to climate
   for wildfire.** For extreme_heat, end-century is materially
   different from baseline; for wildfire, today's FHSZ is what we
   show at every horizon. That trade-off is documented in
   `cal_resilience/hazards/wildfire.py` but it deserves a
   methodological reviewer's eye: for what classes of decisions is
   "today's FHSZ as a service-life proxy" actually defensible?

## What's not trustworthy yet

- **FHSZ vintage gap.** SRA 2007 / LRA 2011 is 14–17 years out of
  date. Counties that have urbanised since then (Roseville,
  Riverside outskirts) may be incorrectly classified.
- **No future-fire-regime signal.** The wildfire indicator at end-
  century is identical to baseline, which understates climate-
  driven changes. The planned `hectares_burned` indicator (Cal-Adapt
  fire-area projection) would partially close this gap.
- **No wildfire smoke.** Wildfire smoke is the hazard most likely
  to dominate occupant exposure at facilities classified
  `non_classified` for direct burn risk (every Central Valley site,
  Riverside, downtown LA). The `wildfire_smoke` hazard is still a
  stub.
- **SRA / LRA boundary resolution.** Polygons within ~100 m of the
  jurisdictional boundary may classify ambiguously; the framework
  takes the worst of all hits, which is conservative but not
  officially "correct" for code-compliance purposes.
- **Manual-coordinate overrides.** The Catalina facility geocoded
  via Nominatim (no manual override needed); but for facilities
  picked by `bldg_id` rather than auto-selected by profile, an
  analyst should verify the lat/lon against Google Maps before
  accepting the FHSZ result.

## Recommended next steps

1. **`hectares_burned` from Cal-Adapt** — adds horizon-specific
   variation to the wildfire hazard. The structure for combining a
   categorical and an ensemble indicator is documented in
   `wildfire.py`'s docstring.
2. **`wildfire_smoke` hazard** — covers the exposure gap noted in
   open questions 1 and 2. Likely via a Cal-Adapt smoke variable
   or NOAA HRRR-Smoke historicals + a downscaled future projection.
3. **Sea-level rise hazard module** — would be the third reference
   hazard, completing the "categorical with continuous threshold
   crossings" pattern (a facility's elevation crosses the SLR
   projection at some year). Data source already implemented:
   `OpcSlrSource`.
4. **Vintage refresh on CAL FIRE FHSZ** — schedule a
   `scripts/acquire_data.py calfire_fhsz --force` cycle when the
   2024/2025 update opens up via a public endpoint.
5. **Cell-level cache key** — many of the 423 portfolio facilities
   share a single LOCA2 3 km cell; switching the Cal-Adapt cache
   key from `(lat, lon)` to a snapped cell index would cut full-
   portfolio prefetches by an estimated 30–50%. Independent of
   the wildfire work.

## Wall-clock timings

The eight-facility, two-hazard, three-horizon run completes in
seconds once both caches are warm:

| Phase | Wall-clock |
|---|---:|
| Cold pipeline (caches present) | 6.5 s |
| Warm pipeline (in-process cache) | 4.7 s |

The expensive step was the new-facility prefetch — three additional
facilities (`49-A1`, `09-A1`, `37-E1`) needed fresh Cal-Adapt
fetches, paged from S3 via climakitae. Wall-clock for that prefetch
under three-way parallelism: ~155 minutes (longest worker
`49-A1`, 4617 + 2476 + 2243 = 9336 s ≈ 156 min). The fast SD
worker finished first at 50 min; the two Sierra-aspect workers
took two and a half hours each because the LOCA2 SRA grid in
the foothills has more high-resolution polygons in the request
window.

## Commits produced by this session

* `5d4194c` — feat: data acquisition framework
* `38f943d` — feat: wildfire hazard module with FHSZ classification
* `7187fba` — feat: wildfire walkthrough notebook with student exercises
* `6ef1763` — docs: wildfire domain-knowledge document
* `7f14bdc` — feat: extend prototype facility set with wildfire-relevant courthouses
* (this doc) — docs: prototype run 002 — eight facilities, wildfire + extreme heat
