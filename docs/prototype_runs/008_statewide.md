# Prototype run 008 — statewide (2026-09-03)

The first full-state assessment: **26,206 DGS SPI facilities, 11 hazards,
288,266 scored rows**, on one m6i.4xlarge.

```
04:58  start
05:17  Noah-MP basins resolved (52 cached, 4 absent upstream)
05:17  Cal-Adapt prefetch begins ─────────────┐
17:08  prefetch ends                          │  11 h 51 m
17:09  EPQS elevation prefetch (43 s)
18:46  assessment ends                           1 h 37 m
       ───────────────────────────────────────
       13 h 48 m total
```

Zero tracebacks. Zero `BrokenProcessPool`. Peak RSS 55.3 GB of 61 GB during
prefetch at `PARALLELISM=8`, falling to 22 GB during the assessment.

## What ran for the first time

Two code paths had never executed at this scale, and one had never executed
correctly at all.

**Wildfire compound multi-variable triggering.** Zero facilities fell back to
the deterministic FHSZ overlay. Until 2026-08-30 this hazard requested `hurs`,
which LOCA2 does not publish, so every wildfire score in every prior run came
from the FHSZ polygon while the documented compound method never ran once. The
failure was invisible because the fallback produced a plausible number; it was
found by reading the catalogue, not by any output looking wrong. Both branches
now record which one scored.

**The NOAA tidal-connectivity gate.** `county_allowlist_fallback` appears zero
times across 26,206 facilities — the connectivity layer answered every one.
25,301 facilities (96.5%) are not ocean-connected; 354 more sit above the
highest water level the framework can project.

**`water_supply_drought` statewide.** 11,464 facilities scored (3,065 high,
4,170 medium, 4,229 low); 14,742 report `NA` — no PWSID match, or an
unmodelled source. That NA fraction is the honest headline for this hazard and
belongs in any reading of the workbook.

## The EPQS collapse

`sea_level_rise` needs a ground elevation per facility from a live USGS
service. Issue dev#226 projected 26,207 live queries and ~1,800 facilities
silently losing the hazard to timeouts. Measured here:

| | |
|---|---|
| facilities | 26,206 |
| gated out by the connectivity layer | 25,301 |
| points requiring elevation | 905 |
| **distinct coordinates** | **203** (702 shared) |
| already cached | 33 |
| fetched, 0 failed | 170 |
| wall-clock | **43 seconds** |

Three effects compound: the connectivity gate removes 96.5% of facilities, a
~1 m cache key collapses campus buildings sharing one address (905 → 203), and
concurrency plus retry removes the serial 8.2 h. The original 26,207 figure was
never the real workload — it counted facilities where the work is per distinct
coordinate.

## A cost model that was wrong

The Caltrans run projected **13.1 h** of statewide prefetch from a cold cache.
Merging Caltrans' cells into the warm cache covered ~45% of the statewide
footprint, and the projection was scaled down proportionally to ~7 h.

Actual: **11 h 51 m**, against 14,258 cache hits out of 36,336 cell-specs
(39%).

**A 39% hit rate does not buy a 39% reduction.** Under `dispatch=spec` a batch
opens each Zarr store *once* and reads every cell in it; a cached cell saves the
per-cell extraction but not the store open, and the opens dominate. Scaling a
wall-clock estimate by hit rate is the same category error as the per-cell
extrapolation this project already corrected once (dev#195) — a different
denominator, the same mistake.

The merge still paid: 14,258 cell-specs were not refetched, and the alternative
was discarding 4.9 h of Caltrans fetching. It simply bought less than
proportional time.

## Four checks that failed a healthy run

The dominant class of defect in this run was not wrong output. It was
**guards firing on runs that were fine** — each one either killing a good run or
teaching the operator to ignore a signal.

| what fired | why it was wrong | cost |
|---|---|---|
| sha256 mismatch on *processed* artefacts (dev#232) | GeoParquet is not byte-reproducible across geopandas/pyarrow versions; the hash fingerprints a local build, not a remote file | 3 acquisitions "failed" while their layers were in use |
| statewide disk guard (dev#233) | compared free space against the *total* footprint, ignoring 134 GB already cached | demanded a 440 GB volume for 80 GB of work; refused to start |
| Noah-MP absent objects (dev#237) | `fs.exists()` false means the CEC never published that (GCM, scenario) — not a download failure | **killed a statewide launch 14 minutes in**, over three files the run never reads |
| `conda run` output buffering (dev#238) | without `--no-capture-output` the child's stdout is released only at exit | log frozen at 22 KB for ten hours while 66 GB was fetched; indistinguishable from a hang |

The last is the most dangerous, because the natural response to a frozen log
during a multi-hour step is to kill the run. It nearly happened here.

A fifth belongs beside them: the cache verifier written for this run
(dev#234–dev#236) reported `INTEGRITY: OK / COVERAGE: complete` over **zero
facilities**, then reported 32.7% coverage on a cache that was 97.6% complete.
Both were the same root cause — it hardcoded what the prefetch owns (the agency
resolver, the spec set, the scenario token) instead of importing it. **A
verifier that does not share the code path it verifies is asserting about a
system it only resembles.**

## Findings that need a decision

**Drought is saturated.** All 26,205 scored facilities return `low` today and
`high` over service life. No medium, anywhere in California. The ensemble
brackets do vary (`[medium, high, high]` appears), so this is not a
missing-data artefact — under SSP3-7.0, rising PET pushes SPEI down everywhere,
and the model is reporting exactly that.

It may be physically correct and still operationally useless: a hazard column
that returns one value statewide cannot discriminate between sites, which is
what a portfolio screening exists to do. This wants a methods decision — recalibrated
thresholds, a relative-to-baseline framing, or an explicit statement that
drought is a statewide condition rather than a site discriminator.

**One facility crashed.** `SPI-637-59678` (Siskiyou) lost its earthquake
assessment to `AttributeError("'str' object has no attribute 'get'")` —
`get_full_record` returned a string where a dict was expected, from a malformed
NSHM cache entry. Caught and recorded in `not_assessed_reason` rather than
silently dropped, which is the pipeline behaving correctly, but the cache read
should validate its shape.

**Substitution is far more common than absence.** 1,119 facilities sampled a
substitute cell (1.53–5.05 km displacement); exactly **one** was off-grid with
no substitute available. The ~250 figure projected in
`off_grid_facilities.md` extrapolated the off-grid rate and therefore
described the wrong population — substitution is roughly 4× more common than
the projection implied, and every one of those rows carries a displacement an
analyst should be able to see. The crosswalk columns do carry it.

## The workbook does not scale

`statewide_default_assessment.xlsx` contains **26,209 sheets** — three summary
sheets and one per facility — at 72 MB, taking 39 s to open read-only with
openpyxl and considerably worse in Excel.

`excel_writer.py:154` writes a per-facility sheet unconditionally. That is
correct for what the LEED workbook *is* — a per-building deliverable — and fine
at 8 or 420 facilities. At 26,206 the sheet tab bar is unnavigable and the
per-facility sheets duplicate `statewide_summary.csv` in a form that is harder
to query.

The three summary sheets are the valuable part and they are good:

| sheet | content |
|---|---|
| Portfolio Summary | the whole state in 17 rows: high/medium/low/NA per hazard, plus robust-vs-any-member |
| Ensemble Brackets | 288,270 rows — one per (facility, hazard) with 17/50/83 and 5/95 |
| Water Supply | 26,210 rows with PWSID, utility, and SABL match provenance |

Tracked as dev#240. The data is complete and correct; the container is wrong at
this scale.

### What Portfolio Summary shows

```
Hazard                          # high  # medium   # low     # NA   robust   any
Drought                          26205         0       0        1    26205  26205
Wildfire                         20542      4963     700        1    17497  25379
Extreme Heat                     21867      4338       0        1    21867  24567
Earthquake                       19138      7067       0        1    19138  19138
Landslides                        3385      1827   20994        0     3385   3385
Water Supply Drought              3065      4170    4229    14742        0   3065
Flooding                          1903         0   24303        0     1903   1903
Extreme Cold                      1611      2090   22504        1     1611   1764
Tsunami                           1104         0   25102        0     1104   1104
Sea Level Rise and Storm Surge     551         0   25655        0      551    551
High-Wind Areas                      1      1733   24471        1        1     20
Hail / Hurricanes / Tornado /        0         0       0    26206        0      0
  Wildfire Smoke / Winter Storms
```

Wildfire is the clearest demonstration that compound triggering is doing
something: 17,497 high under robust agreement against 25,379 under any-member,
a 7,882-facility spread that a deterministic overlay could not produce. The
five all-NA hazards are unimplemented stubs, correctly reported as NA rather
than scored.

## Artefacts

`statewide_results_20260903_184628.tar.gz` (52 MB):

| file | size |
|---|---|
| `statewide_default_assessment.xlsx` | 72 MB |
| `statewide_summary.csv` | 58 MB |
| `statewide.geojson` | 33 MB |
| `statewide_water_supply.csv` | 5.1 MB |

## References

* Issue dev#209 — the documentation gap this run closes
* [`../methods/sea_level_rise.md`](../methods/sea_level_rise.md) — the
  connectivity gate
* [`../methods/off_grid_facilities.md`](../methods/off_grid_facilities.md) —
  substitution and the displacement cap
* [`../methods/wildfire_methodology.md`](../methods/wildfire_methodology.md) —
  compound triggering
* PRs dev#232, dev#233, dev#237, dev#238 — the four guards
* PRs dev#234–dev#236 — the cache verifier and its two false readings
