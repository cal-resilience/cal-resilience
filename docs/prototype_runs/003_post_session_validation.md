# Prototype run 003 — post-session validation

**Date:** 2026-04-25
**Branch:** `main`
**Scope:** validate the four-part overnight session (vintage refresh +
cell-level cache + multi-ring wildfire indicator) against the same
eight-facility prototype set used in run 002.
**Output:** `data/processed/prototype_run_v2_post_session.xlsx`,
`data/processed/prototype_run_v2_post_session.csv`,
`data/processed/prototype_run_v2_post_session_inspect.json`,
`data/processed/prototype_run_v2_post_session_timing.json`.

## What changed in the framework

Three headline changes since prototype run 002:

1. **CAL FIRE FHSZ refreshed to 2024 SRA** (`f340422`) via a public
   ArcGIS Online mirror published by Alpine County Wildfire
   Coordinator. LRA stays on the 2011 statewide layer because no
   public statewide LRA-2025 mirror exists yet — see
   [`docs/data_vintages/calfire_fhsz_2024_investigation.md`](../data_vintages/calfire_fhsz_2024_investigation.md).
2. **Cal-Adapt cache keyed on LOCA2 grid cells** (`7386ec3`,
   `cb9c4be`, `1c76c78`). Two facilities in the same 3 km cell now
   collapse to a single fetch; the legacy hash-keyed cache from runs
   001/002 has a one-shot migration script. The full-portfolio
   prefetch runbook gained a section on the expected 30–40%
   reduction.
3. **Wildfire hazard adds `multi_ring_exposure`** (`d4110c9`,
   `70939ca`, `8337d89`, `209e040`, `fc143c0`). Computed alongside
   the existing `fhsz_class` indicator; combined wildfire rating =
   worst of (at-point category, multi-ring category). Default
   calibration weights proximity over amount. Per-ring breakdown
   surfaces in a new diagnostic table on every per-facility LEED
   workbook sheet.

## Wildfire ratings: before and after

Same eight facilities, same scenario, same horizons. Before-row from
prototype run 002 (`bce6738`); after-row from this run.

| Facility | At-point FHSZ | Multi-ring score | Run 002 service-life | **Run 003 service-life** | Δ |
|---|---|---:|---|---|---|
| SF Civic Center (38-A1) | non_classified | 0.004 | low | low | — |
| Sacramento Juvenile (34-C2) | non_classified | 0.001 | low | low | — |
| Catalina Courthouse (19-AA1) | very_high | 0.932 | high | high | — |
| Riverside Family Law (33-A1) | non_classified | 0.059 | low | low | — |
| Tahoe City (31-F1) | very_high | 0.816 | high | high | — |
| **Sonoma Hall of Justice (49-A1)** | **non_classified** | **0.102** | **low** | **medium** | **↑** |
| Placerville Main St. (09-A1) | very_high | 1.416 | high | high | — |
| SD Juvenile (37-E1) | very_high | 0.675 | high | high | — |

**The headline change is Sonoma**: the at-point FHSZ stays
`non_classified` (the courthouse sits in downtown Santa Rosa, an LRA
city without a VHFHSZ recommendation), but the multi-ring score
0.102 — driven by the regional and proximate rings catching the
surrounding Sonoma wildlands — promotes the rating from `low` to
`medium`. That was the prompt's primary success criterion; achieved.

The other three at-point=`non_classified` facilities (SF, Sacramento,
Riverside) each illustrate something different about the indicator's
reach.

## Per-ring exposure breakdown for three facilities

### Sonoma (49-A1) — the success case

| Ring | Inner km | Outer km | Weight | VH | H | M | NC | Contribution |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| immediate | 0 | 2 | 1.00 | 0.000 | 0.000 | 0.022 | 0.978 | 0.004 |
| proximate | 2 | 5 | 0.50 | 0.012 | 0.088 | 0.034 | 0.866 | 0.031 |
| regional | 5 | 10 | 0.20 | 0.065 | 0.312 | 0.039 | 0.584 | 0.046 |
| distant | 10 | 20 | 0.05 | 0.213 | 0.285 | 0.242 | 0.260 | 0.020 |

The distant ring (10–20 km) is mostly fire-prone (74% in some FHSZ
class), but its weight is only 0.05. The work is done by the regional
ring (5–10 km) where 31% is `high` SRA — exactly the ridges that
carried the 2017 Tubbs fire.

### Catalina (19-AA1) — the ocean-exclusion approximation case

| Ring | Inner km | Outer km | Weight | VH | H | M | NC | Contribution |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| immediate | 0 | 2 | 1.00 | 0.654 | 0.000 | 0.000 | 0.346 | 0.654 |
| proximate | 2 | 5 | 0.50 | 0.463 | 0.000 | 0.000 | 0.537 | 0.231 |
| regional | 5 | 10 | 0.20 | 0.213 | 0.000 | 0.000 | 0.787 | 0.043 |
| distant | 10 | 20 | 0.05 | 0.080 | 0.000 | 0.000 | 0.920 | 0.004 |

Catalina Island is mostly chaparral classified `very_high`. The
`non_classified` fraction in each ring includes ocean — the v1
ocean-exclusion approximation flag is in effect, so the
area_fractions for `very_high` are biased low. A future
ocean-aware revision would push the immediate ring's `very_high`
fraction substantially closer to 1.0 (most of the land is fire-prone,
most of the rest is ocean). The score is already at 0.932 (high)
under the approximation; an ocean-corrected version would be even
larger but the category cannot change.

### Riverside (33-A1) — the honest-limitation case

| Ring | Inner km | Outer km | Weight | VH | H | M | NC | Contribution |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| immediate | 0 | 2 | 1.00 | 0.000 | 0.000 | 0.000 | 1.000 | 0.000 |
| proximate | 2 | 5 | 0.50 | 0.016 | 0.000 | 0.000 | 0.984 | 0.008 |
| regional | 5 | 10 | 0.20 | 0.195 | 0.001 | 0.000 | 0.804 | 0.039 |
| distant | 10 | 20 | 0.05 | 0.237 | 0.012 | 0.025 | 0.727 | 0.012 |

Riverside Family Law Court is in downtown Riverside — clearly
non-fire-prone immediate fabric (0% in any FHSZ class within 2 km).
The distant ring catches significant `very_high` SRA polygons
(23.7%) in the San Bernardino mountains and Cleveland NF, but the
distant weight is 0.05, so the contribution is a rounding-error
0.012. Final score 0.059 → `low`.

This is **a real limitation, not a bug**. The 2017 Holy Fire and
2018 Cranston Fire both produced significant smoke and AQI events
in Riverside despite the fire perimeters being 30+ km away. A
search radius larger than 20 km — or a smoke-aware indicator
entirely — would catch this. The current 20 km cutoff is a
defensible v1 calibration but it is the obvious next adjustment if
the framework is asked to do anything with smoke risk. See open
questions below.

## Cache and performance impact

| Metric | Run 002 | Run 003 | Δ |
|---|---:|---:|---|
| Pipeline cold wall-clock (8 facilities, both hazards) | 6.5 s | 8.0 s | + 1.5 s — multi-ring projection one-time cost |
| Pipeline warm wall-clock | 4.7 s | 5.8 s | + 1.1 s — multi-ring per-call cost |
| Multi-ring per-facility (50-facility benchmark) | n/a | **21.3 ms** | well under the 500 ms target |
| Statewide layer projection (one-time) | n/a | 2.7 s | cached on source instance for the rest of the run |
| Cell-level cache: pipeline-side cache hit rate (8 facilities) | n/a | 8/8 | post-migration |

The multi-ring computation adds ~1 second of overhead to an
eight-facility run. On a 423-facility portfolio (the full prototype set)
this scales linearly to ~9 seconds of multi-ring work plus the
one-time projection — a minor add-on to the existing extreme-heat
pipeline.

## Open questions for student review

The prototype-002 questions, refreshed:

1. ~~**Sonoma `non_classified` vs Sonoma's wildfire history.**~~
   **Resolved this session** by the multi-ring indicator. Sonoma now
   reads `medium`. The student exercise on uniform vs proximity-biased
   ring weights (Exercise 0 in
   [the walkthrough notebook](../../notebooks/02_wildfire_hazard_walkthrough.ipynb))
   explores how different weighting choices change the answer.
2. **Riverside's wildfire-smoke versus wildfire-flame distinction.**
   **Still open**, and now visibly so: the Riverside per-ring
   table above shows real `very_high` SRA polygons in the distant
   ring whose contribution rounds to ~0.01 because the distant
   weight is 0.05. A facility 20–40 km from a major fire-prone
   range absolutely sees smoke during fire season; the current
   indicator does not capture it. **A separate `wildfire_smoke`
   hazard remains the right architectural answer** — the relevant
   exposure (PM2.5, days/yr above 35 µg/m³) sits on a fundamentally
   different physical scale than direct flame impingement. Stub
   exists at `cal_resilience/hazards/wildfire_smoke.py`.
3. **Catalina `very_high` vs occupant exposure.** **Still open.**
   The framework's wildfire indicator is a hazard map, not a risk
   map. Future work: ingest building-level Chapter 7A WUI compliance
   data (defensible space audits, Class A roofing, ember-resistant
   vents) as a sensitivity / adaptive-capacity input on the LEED
   row.
4. **2024 SRA / 2025 LRA vintage.** **Partially resolved**: SRA is now
   2024. LRA is still 2011 because the 2025 LRA recommendation is
   published per-county only. The exact procedure to follow when
   CAL FIRE publishes a statewide LRA 2025 is documented in
   [`docs/data_vintages/calfire_fhsz_2024_investigation.md`](../data_vintages/calfire_fhsz_2024_investigation.md).
5. **The framework's "service-life" rating is invariant to climate
   for wildfire.** **Still open.** Both the at-point and multi-ring
   indicators are based on a current-state CAL FIRE FHSZ map; future
   warming will likely expand the `very_high` SRA further but FHSZ
   does not publish projected polygons. The planned `hectares_burned`
   indicator from Cal-Adapt will partially close this — adding
   horizon-specific variation to the wildfire hazard.
6. **(NEW) Ocean-exclusion approximation for coastal facilities.**
   The v1 multi-ring computation includes ocean in each ring's
   "land" denominator, biasing area_fractions low for SF, Catalina,
   and SD. The result dict carries `excluded_ocean_km2: 0.0` and
   `ocean_exclusion: "not_applied_v1"` for traceability. Adding a
   Census TIGER state-of-California land mask is the natural next
   refinement; the prompt's preferred approach was deferred to keep
   this session's time budget.

## What's still not trustworthy

* **FHSZ vintage gap (LRA).** The 2011 statewide LRA layer is
  14 years out of date; some incorporated cities have urbanised
  enough since 2011 that their VHFHSZ pockets may have shifted.
  Rerun once a statewide LRA-2025 mirror exists.
* **Multi-ring calibration values.** Every weight and cutoff in
  `config/thresholds.yaml::wildfire.multi_ring_exposure` is a
  first-order default. The defensibility paragraph in
  [`docs/hazards/wildfire.md`](../hazards/wildfire.md) documents
  the structural limits (no terrain, no wind, no urban-fabric
  discounting, ocean inclusion) that constrain interpretation.
* **No future-fire-regime signal.** Both wildfire indicators are
  current-state today. The planned `hectares_burned` Cal-Adapt
  indicator is the gap-closer.
* **Cell-level cache migration is robust but not lossless.** The
  v1→v2 migration script copies each legacy cache file under every
  cell its returned data covers (24 files → 90 v2 copies for the
  prototype set). This guarantees the pipeline finds a hit but
  trades disk space for correctness; on the 423-facility portfolio
  the v2 cache will be ~3× larger than the v1 for the same data
  volume.

## Recommended next steps

1. **`hectares_burned` indicator** from Cal-Adapt fire-area
   projections — adds future-horizon variation to the wildfire
   hazard, and is the thing that makes wildfire's service-life
   actually depend on the scenario.
2. **`wildfire_smoke` hazard** — closes the Riverside-style
   smoke-vs-flame gap. Likely via a Cal-Adapt smoke product or
   NOAA HRRR-Smoke historicals + a downscaled future projection.
3. **Ocean exclusion in multi-ring.** Census TIGER 2024 California
   state polygon, clip every ring before computing area
   denominators. Probably half a day of work and improves coastal
   facility results materially.
4. **Sea-level rise** as the third reference hazard. Data source
   already implemented (`OpcSlrSource`).

## Post ocean-exclusion fix (2026-04-25, follow-on session)

The v1 multi-ring indicator computed each ring's area fractions over
the *raw* annulus area, including ocean. The prototype run 003
results above were captured with that approximation. A short
follow-on session (commits `3723437`, `19bcc38`, `60ce4d3`,
this doc, plus the status/architecture refresh) replaces the
approximation with a real California land-mask clip. The pipeline
output that uses the corrected indicator is at
`data/processed/prototype_run_v3_post_ocean_fix.xlsx`.

### Before / after multi-ring scores (eight prototype facilities)

| Facility | Unclipped score (run 003) | **Clipped score (run v3)** | Δ | Excluded ocean (km²) | Combined wildfire rating change |
|---|---:|---:|---:|---:|---|
| SF Civic Center (38-A1) | 0.004 | 0.008 | +0.004 | 678 | low → low |
| Sacramento Juvenile (34-C2) | 0.001 | 0.001 | +0.000 | 0 | low → low |
| **Catalina Courthouse (19-AA1)** | **0.931** | **1.735** | **+0.804** | **1089** | **high → high** (already high) |
| Riverside Family Law (33-A1) | 0.059 | 0.059 | +0.000 | 0 | low → low |
| Tahoe City (31-F1) | 0.817 | 0.821 | +0.004 | 229* | high → high |
| Sonoma Hall of Justice (49-A1) | 0.101 | 0.101 | +0.000 | 0 | medium → medium |
| Placerville Main St. (09-A1) | 1.416 | 1.416 | +0.000 | 0 | high → high |
| SD Juvenile (37-E1) | 0.676 | 0.681 | +0.006 | 318 | high → high |

\* Tahoe's 229 km² of "excluded ocean" is actually the Nevada portion
of the regional + distant rings — the California land mask excludes
land outside CA. The indicator does what its docstring says (clip to
the California polygon); the same edge case applies to any facility
within 20 km of a state border.

**No category flipped.** The four inland facilities are unchanged
within numerical tolerance — the regression test the prompt called
for. The four coastal/border facilities all see score increases
proportional to how much of their rings was ocean (or out-of-state
land), but Catalina and SD were already pinned `high` by their
at-point FHSZ class, so the combined rating doesn't change.

### Per-ring detail for Catalina (the headline correctness fix)

| Ring | Inner km | Outer km | Weight | VH unclipped → clipped | NC unclipped → clipped | Contribution unclipped → clipped |
|---|---:|---:|---:|---|---|---|
| immediate | 0 | 2 | 1.00 | 0.653 → **0.989** | 0.347 → **0.011** | 0.653 → **0.989** |
| proximate | 2 | 5 | 0.50 | 0.463 → **0.997** | 0.537 → **0.003** | 0.231 → **0.498** |
| regional | 5 | 10 | 0.20 | 0.213 → **0.995** | 0.787 → **0.005** | 0.043 → **0.199** |
| distant | 10 | 20 | 0.05 | 0.080 → **0.965** | 0.920 → **0.035** | 0.004 → **0.048** |

The unclipped fractions classified Catalina's surrounding ocean as
`non_classified` (because no FHSZ polygon covers ocean); with the
ocean removed from the denominator, virtually every land cell is
`very_high` chaparral, which is the physically correct picture.
The clipped score 1.735 sits well above the 0.30 `high` threshold.

### Per-ring detail for SF (small score change, illustrative)

| Ring | Inner km | Outer km | Weight | VH unclipped → clipped | Contribution unclipped → clipped |
|---|---:|---:|---:|---|---|
| immediate | 0 | 2 | 1.00 | 0.000 → 0.000 | 0.000 → 0.000 |
| proximate | 2 | 5 | 0.50 | 0.000 → 0.000 | 0.000 → 0.000 |
| regional | 5 | 10 | 0.20 | 0.000 → 0.000 | 0.001 → 0.001 |
| distant | 10 | 20 | 0.05 | **0.056 → 0.125** | 0.003 → **0.007** |

The distant-ring `very_high` fraction roughly doubles as the
Pacific drops out of the denominator, but SF's downtown immediate
and proximate rings are entirely urban LRA (no FHSZ polygons), and
the closest `very_high` SRA cells (Marin Headlands fringe + East
Bay hills) are still a small fraction of even the clipped distant
ring. Final clipped score 0.008 stays well below the 0.10 medium
threshold.

The honest read: SF doesn't flip to medium because **most of the
fire-prone wildlands surrounding the city are federal/GGNRA land
not in CAL FIRE's FHSZ jurisdiction**. The land-mask fix removed
the ocean inflation correctly, but FRA jurisdictional gaps — the
same issue called out for Big Bear Lake in run 002 — remain a
separate story. A federal-lands overlay (USGS, BLM) is another
candidate enhancement.

### Per-ring detail for Sacramento (the no-op regression case)

| Ring | Inner km | Outer km | Unclipped contribution | Clipped contribution |
|---|---:|---:|---:|---:|
| immediate | 0 | 2 | 0.000 | 0.000 |
| proximate | 2 | 5 | 0.000 | 0.000 |
| regional | 5 | 10 | 0.000 | 0.000 |
| distant | 10 | 20 | 0.001 | 0.001 |

Identical to floating-point precision. The fix is exactly a no-op
inland — the regression-test invariant.

### Updated honest limitations

* The connected-component land-mask refinement is still pending
  (v2). For an island facility whose rings would reach mainland
  California, the mainland would currently count as "land" inside
  the ring denominator. Catalina-to-mainland is ~35 km — just past
  the 10-20 km largest ring — so this isn't actually triggered for
  the prototype set, but it would matter for any future portfolio
  with offshore platforms, Anacapa / Santa Barbara island
  facilities, or a wider search radius.
* **Multi-ring "ocean exclusion" is now solved within California's
  land surface.** Edge cases like Lake Tahoe (the lake itself is
  outside the CA polygon's land mask only on the Nevada side) and
  state-border facilities (where CA land ends but adjacent state
  land continues) get the same treatment as ocean — they are
  excluded from the denominator. This is the documented behaviour;
  whether it's the *desirable* behaviour for fire-regime work
  depends on the scenario. For wildfire specifically, fire crosses
  state lines but FHSZ doesn't, so excluding non-CA land matches
  the indicator's data domain.

This is **the only remaining known structural limitation in the
multi-ring spatial logic.** All the other gaps documented in
`docs/hazards/wildfire.md` (no terrain, no wind, no urban-fabric
discounting, smoke vs flame) remain open as planned future work.

## Commits produced this session

* `f340422` — feat: refresh CAL FIRE FHSZ to 2024 SRA / 2025 LRA vintages
* `7386ec3` — perf: cache Cal-Adapt fetches per LOCA2 cell rather than per facility
* `cb9c4be` — feat: cache migration script for v1 to v2 layout
* `1c76c78` — docs: cell-level caching note in prefetch runbook
* `d4110c9` — feat: multi-ring exposure scoring on CalFireFhszSource
* `70939ca` — feat: wildfire hazard adds multi_ring_exposure indicator
* `8337d89` — feat: LEED workbook shows wildfire exposure diagnostic table
* `209e040` — docs: wildfire walkthrough covers multi-ring with Sonoma example
* `fc143c0` — docs: wildfire domain doc explains multi-ring methodology
* (this doc) — docs: prototype run 003 — post-session validation
