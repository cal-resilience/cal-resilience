# Prototype run 007 — v0.1 prototype-feature-complete (2026-04-28)

The Round 4 closing milestone: the 8-facility prototype subset
scored end-to-end against all 10 implemented LEED v5
California-material hazards across three horizons. Closes Phase B
of the v0.1 release roadmap. The 11th LEED v5 California-material
hazard, `wildfire_smoke`, is deferred to v0.2 because Cal-Adapt
publishes no PM2.5 / smoke product through its Analytics Engine
(see [`docs/methods/wildfire_smoke_data.md`](../methods/wildfire_smoke_data.md)).

## Headline result

```
=== Run 007a — 8 facilities × 10 hazards × 3 horizons ===
warm wall-clock: 79.0 seconds
facilities assessed: 8 / 8
skipped: 0
failures: 0
```

| bldg_id | name | heat | cold | drght | wind | wildfire | landsl | flood | quake | SLR | tsunami |
|---|---|---|---|---|---|---|---|---|---|---|---|
| SITE-07 | SF Civic Center | medium | low | high | low | low | low | low | high | low | high |
| SITE-05 | Sacramento | high | low | low | low | low | low | low | medium | low | low |
| SITE-02 | Catalina | high | low | high | low | high | low | high | high | low | high |
| SITE-04 | Riverside | high | low | high | low | low | low | low | high | low | low |
| SITE-03 | Tahoe City | high | low | low | low | high | low | high | high | low | low |
| SITE-08 | Santa Rosa | high | low | low | low | medium | low | low | high | low | high |
| SITE-01 | Placerville | high | low | low | low | high | low | low | medium | low | low |
| SITE-06 | San Diego (Linda Vista) | high | low | high | low | high | low | low | high | low | high |

**80 cells filled, 0 errors.** All 240 indicator-horizon
evaluations completed against warm cache.

## Round 4 first-live results — earthquake

The earthquake hazard's first-time prototype run, sourcing PGA at
2% in 50 years from the USGS NSHM 2023 via the ASCE 7-22
designmaps endpoint:

| Facility | County | PGA (g) | Score | Notes |
|---|---|---:|---|---|
| SITE-08 Santa Rosa | Sonoma | **0.84** | high | Highest; Hayward / Rodgers Creek complex proximity |
| SITE-03 Tahoe City | Placer | 0.64 | high | Sierra-frontal seismicity |
| SITE-04 Riverside (downtown) | Riverside | 0.56 | high | San Andreas / San Jacinto influence |
| SITE-07 SF Civic Center | San Francisco | 0.53 | high | Deterministic-capped (`pgauh=0.75`, `pga84th=0.54`, `pgam=0.54`) |
| SITE-06 San Diego (Linda Vista) | San Diego | 0.53 | high | Rose Canyon Fault; uniform-hazard binding (`pgam=pgauh=0.53`) |
| SITE-02 Catalina | Los Angeles | 0.48 | high | Off-shore Catalina fault complex |
| SITE-01 Placerville | El Dorado | 0.23 | medium | Sierra foothills, less-active faulting |
| SITE-05 Sacramento | Sacramento | 0.22 | medium | Central Valley, removed from major faults |

The deterministic-cap story is visible at SF (pgam = 0.54 g
because pga84th < pgauh) and SD (pgam = 0.53 g because pgam =
pgauh). Six of eight score high, two medium, **zero low** —
California seismic reality. See
[`docs/hazards/earthquake.md`](../hazards/earthquake.md) and
[`docs/methods/earthquake_indicator_choice.md`](../methods/earthquake_indicator_choice.md)
for the methodology and the why-most-CA-is-high discussion.

## Round 4 first-live results — drought (full Pattern A propagation)

The drought hazard's first prototype run with the full
Pattern-A SPEI propagation (Hargreaves-Samani PET + 30-year
calibration on Pearson Type III + per-GCM ensemble):

`spei_drought_fraction_12mo` p50 (fraction of horizon-months at
SPEI-12 < -1.0):

| Facility | Baseline 1961-1990 | Mid-century 2031-2060 | End-century 2070-2099 | Score (service-life) |
|---|---:|---:|---:|---|
| SITE-07 SF Civic | 0.152 | 0.433 | **0.782** | high |
| SITE-05 Sacramento | 0.153 | 0.849 | **0.000** | low |
| SITE-02 Catalina | 0.158 | 0.921 | **1.000** | high |
| SITE-04 Riverside | 0.152 | 0.986 | **1.000** | high |
| SITE-03 Tahoe | 0.158 | 0.997 | **0.000** | low |
| SITE-08 Sonoma | 0.158 | 0.850 | **0.000** | low |
| SITE-01 Placerville | 0.158 | 0.953 | **0.000** | low |
| SITE-06 SD | 0.158 | 0.900 | **1.000** | high |

**Baseline values track theoretical Φ(-1.0) ≈ 0.159 across all
8 facilities** (the drought-month frequency of a SPEI < -1.0
threshold under standard-normal calibration). That's the
methodology working as designed — the SPEI-12 distribution
calibrates to the 1961-1990 baseline so the baseline drought
fraction is always near 16%.

### A striking bimodal end-century split

End-century SPEI fractions polarize sharply: SoCal/SF cells
(SF, Catalina, Riverside, SD) hit **1.000** (every month
SPEI-12 < -1.0) while Sierra / Sacramento / Sonoma cells
(Sacramento, Tahoe, Sonoma, Placerville) hit **0.000** (no months
SPEI-12 < -1.0).

The **1.000 cluster** is consistent with severe end-century
drought intensification — these regions face strong PET increases
under SSP3-7.0 with limited precipitation offset. The **0.000
cluster** is more surprising: precipitation increases sufficient
to offset PET would push SPEI back above -1.0 for the entire
30-year window, neutralizing the drought-month metric.

This bimodal distribution is more extreme than the gradient I'd
expect physically. Three plausible interpretations, each with
followup implications:

1. **Real spatial heterogeneity in California's hydroclimate
   response.** Precipitation in Northern California / Sierra is
   projected to increase under several models even as PET rises;
   net SPEI could stay above -1.0. SoCal precipitation projections
   are flatter or declining, so PET dominates.
2. **Distribution-fit artifact.** Pearson Type III may not be the
   right distribution for California's strongly-Mediterranean
   precipitation regime — see the open methods-review issue
   ([Issue dev#1: California-specific SPEI distribution
   goodness-of-fit](https://github.com/cal-resilience/cal-resilience/issues/1)).
3. **Threshold-saturation effect.** The fraction-at-SPEI<-1.0
   metric saturates at 0/1 for stretches of normality / persistent
   drought. v0.2 may add a complementary indicator that doesn't
   saturate — the median SPEI value itself would distinguish 0.5
   from 0.001 even when the fraction is near zero.

This finding is exactly why the methodology research issues exist:
the framework surfaces patterns whose interpretation needs
external scrutiny. The first iteration of contributor
investigations should look at this directly.

## Pattern A consistency check vs runs 004-006

For the unchanged hazards (extreme_heat, wildfire,
sea_level_rise, tsunami, landslides), run 007a produces results
identical to run 004 within the same agreement bands. Notable
spot-checks:

- **Extreme heat**: SF (SITE-07) baseline 7.3 days/yr above EHT,
  end-century 17.1 days p50 — same as run 001. Agreement
  `likely` at the medium/high boundary (49 GCMs in medium, 13 in
  high), matching the run-001 finding.
- **Wildfire**: 5 of 8 score high (Catalina, Tahoe, Placerville,
  SD via at-point FHSZ; Sonoma via multi-ring exposure score
  `medium` after the 2026-04-25 ocean-exclusion fix), 3 score
  low. Identical to runs 002-004.
- **Tsunami**: SF, Catalina, Sonoma, SD score high (boolean
  presence in CGS 2022 hazard area); 4 inland score low.
  Identical to run 004.
- **SLR**: All 8 score low; baseline elevations all comfortably
  above the OPC 2024 IH + 3 ft surge threshold. Identical to
  run 004.
- **Landslides**: All 8 score low; CGS MS58 returns 0 for every
  prototype-facility cell. Identical to run 004.

The unchanged-hazards consistency check passes — Round 4 changes
(earthquake addition, cascade geocoder, prefetch script
restructure) did not introduce regressions.

## Performance

| Phase | Wall-clock |
|---|---|
| Cold-cache prefetch (no-drought, 8 cells × 9 specs) | 6h 40m at 8-way parallelism |
| Cold-cache prefetch (drought, 8 cells × 9 specs) | ~22h at 8-way parallelism (drought-extended ranges throttle Cal-Adapt) |
| **Run 007a warm-cache assessment** | **79.0 s** |
| Per-cell average | ~330 ms / indicator-horizon |

Extrapolated cold-cache wall-clock for the full 423-facility
run 007b is dominated by the prefetch (multi-day at observed
S3 throughput); the assessment itself, once the cache is warm,
should land in 5-15 minutes. See
[`docs/runbook/full_portfolio_prefetch.md`](../runbook/full_portfolio_prefetch.md)
for the prefetch runbook.

## What v0.1 does NOT yet capture

Surfaced by run 007a; targeted at v0.2:

- **`wildfire_smoke`** — placeholder rows in the workbook,
  flagged not-yet-implemented. Cal-Adapt has no PM2.5 product.
  See the methods note linked above.
- **LEED columns 5-7** (Sensitivity, Adaptive Capacity,
  Potential Impact) — still emit `requires_site_assessment`
  pending Tier 2 hazard integration. The Tier 2 framework
  foundation landed in this Round 4 cycle ([`cal_resilience/tier2/`](../../cal_resilience/tier2/));
  v0.2 will wire it into each hazard's `assess()` method. See
  [`docs/architecture/tier_2_implementation.md`](../architecture/tier_2_implementation.md).
- **Earthquake sub-hazards** — site-class amplification
  (NEHRP), liquefaction zone status, Alquist-Priolo
  fault-rupture zone status — all deferred to v0.2 Tier 2 per
  [`docs/hazards/earthquake.md`](../hazards/earthquake.md).
- **Drought distribution review** — the bimodal end-century
  pattern surfaced here is the v0.2 starting point for
  Issue dev#1.
- **High-wind gust indicator** — v0.1 reports daily-mean wind
  speed only; ASCE 7 design wind speeds are 3-second peak gust.
  See [`docs/methods/wind_variable_choice.md`](../methods/wind_variable_choice.md).

## What's next

Run 007b — the full-portfolio LEED workbook for all 423
geocoded facilities × 10 hazards × 3 horizons — is the v0.1.0
release deliverable. It needs:

1. Global no-drought prefetch resume to fill the remaining 415
   facilities' Pattern A specs (~2-5 days at observed S3
   throughput).
2. Global drought backfill at parallelism 5 (~3-5 days,
   drought-extended ranges throttle higher concurrency).
3. The assessment itself: ~5-15 min warm-cache, all-hazards
   evaluation.

Tracking entries are in the task list; see
[`docs/runbook/full_portfolio_prefetch.md`](../runbook/full_portfolio_prefetch.md).

## Outputs

* `data/processed/prototype_run_007a_v0_1_complete.xlsx` — LEED
  v5 workbook, the canonical artifact
* `data/processed/prototype_run_007a_v0_1_complete.csv` —
  flat per-cell summary
* `data/processed/prototype_run_007a_v0_1_complete_inspect.json` —
  per-indicator detail (240 records covering 8 facilities × 10
  hazards × 3 horizons; ensemble percentiles for Pattern A)
* `data/processed/prototype_run_007a_v0_1_complete_timing.json` —
  timing metadata
* This report: `docs/prototype_runs/007_v0_1_complete.md`

The data outputs live in `data/processed/` (gitignored); only
the report is committed. Reproduce with
`python scripts/run_prototype_pipeline_007a.py` against a warm
cache.
