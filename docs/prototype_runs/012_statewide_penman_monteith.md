# Run 012 — statewide with the Penman-Monteith drought companion

**Date:** 2026-09-07 (completed 23:52 UTC)
**Portfolio:** SPI statewide, 26,206 geocoded facilities, 1,514 distinct LOCA2 cells
**Scenario:** SSP3-7.0
**Outputs:** `statewide_results_20260907_235223.tar.gz` (194.6 MB)

## What this run adds

The first statewide computation of `spei_pm_drought_fraction_12mo` — SPEI over an
ASCE-EWRI Penman-Monteith reference ETo (dev#264), reported alongside the scored
Hargreaves-Samani SPEI and the SPI companion. The drought **score is unchanged**;
PM is reported, not scored, because it is computable for only 9 of 15 GCMs
(`ensemble_handling.md` decision 3).

## Mechanics

| | |
|---|---|
| rows | 288,266 (26,206 × 11 hazards) |
| drought indicator rows | 78,324 each for SPEI, SPI **and PM** |
| PM ensemble size | 25–31 simulations |
| scored-indicator ensemble size | 62–70 simulations |

PM coverage is **complete** — identical row count to SPEI, so the cache gate
(dev#264) dropped nothing. No hazard other than `water_supply_drought` changed, and
that gained 71 assessments (14,742 → 14,671 NA) as more basin cache landed.

The prefetch OOM-killed at `PARALLELISM=10` and completed at 4; see dev#266.

## A calibration check that passes

Baseline lands at **0.155** for all three indicators. For a standardized index
at a −1.0 cutoff the theoretical value is P(Z ≤ −1) = **0.1587**. The
1961–1990 calibration is doing exactly what it should, which rules out the
baseline fit as a source of the saturation.

## The result

Median across 26,206 facilities, p50 of each facility's ensemble:

| horizon | indicator | p10 | median | ≥0.90 | **= 1.000** |
|---|---|---|---|---|---|
| baseline | Hargreaves | 0.152 | 0.155 | 0.0% | 0.0% |
| | Penman-Monteith | 0.152 | 0.155 | 0.0% | 0.0% |
| mid-century | Hargreaves | 0.676 | 0.907 | 51.7% | 1.1% |
| | Penman-Monteith | 0.369 | **0.686** | **1.0%** | 0.0% |
| end-century | Hargreaves | 0.882 | 0.988 | 86.9% | **37.2%** |
| | Penman-Monteith | 0.474 | 0.928 | 63.0% | **2.0%** |

**Penman-Monteith recovers substantial discrimination.** Facilities pinned at
exactly 1.000 fall from 37.2% to 2.0% at end-century; p10 from 0.882 to 0.474.

This **refines** the 40-cell diagnostic reported in `drought_spei.md`, which
compared median drift (+0.790 PM vs +0.824 HS) and concluded the saturation was
not a Hargreaves artefact. At the median that holds. At the level of the
*distribution* it does not — the medians are close while the spreads are not,
and median drift masked that.

## But thresholds, not PET, are the binding constraint

Banded under the current 0.20/0.30 thresholds:

| horizon | Hargreaves | Penman-Monteith |
|---|---|---|
| mid-century | 99.0% high | 92.0% high |
| end-century | 100% high | 94.5% high |

The thresholds were designed against a ~16% baseline: `medium` at +5 percentage
points, `high` at +15. The projections deliver +54 to +83 points. The bands are
calibrated for a climate the projections have left.

## The hard ceiling — why this is not purely a threshold problem

| indicator / horizon | IQR | distinct values (3 dp) | at ceiling |
|---|---|---|---|
| HS mid-century | 0.140 | 296 | 1.1% |
| PM mid-century | 0.172 | 251 | 0.0% |
| **HS end-century** | **0.065** | 171 | **37.2%** |
| PM end-century | 0.114 | 199 | 2.0% |

Hargreaves at end-century has `p67 = 1.000`: **above the 67th percentile every
facility carries the identical value.** No threshold can separate them, because
there is nothing left to separate — the indicator is against its ceiling.

So "recalibrate the thresholds" fixes mid-century for both PET methods, and
end-century for Penman-Monteith only. For Hargreaves at end-century the upper
third is unrecoverable by any banding, which is an argument for a different PET
or a different drought cutoff rather than for different thresholds.

## Statewide percentiles, for threshold calibration

| indicator / horizon | p10 | p25 | p33 | p50 | p67 | p75 | p90 |
|---|---|---|---|---|---|---|---|
| HS mid-century | 0.676 | 0.826 | 0.863 | 0.907 | 0.956 | 0.967 | 0.989 |
| PM mid-century | 0.369 | 0.617 | 0.642 | 0.686 | 0.756 | 0.789 | 0.836 |
| HS end-century | 0.882 | 0.935 | 0.953 | 0.988 | 1.000 | 1.000 | 1.000 |
| PM end-century | 0.474 | 0.856 | 0.886 | 0.928 | 0.956 | 0.969 | 0.989 |

The `service_life` column is banded from end-century, so those are the rows a
recalibration has to target.

## Open

* Threshold recalibration — see dev#1. This run supplies the empirical distribution
  that issue previously lacked.
* Whether to promote PM to the scored indicator — see dev#248. This run makes the
  case stronger and the trade no easier: PM is the better continuous indicator
  and still costs 40% of the ensemble.
* Whether the −1.0 cutoff is the real lever. A more extreme cutoff would delay
  saturation at source rather than re-banding a saturated indicator.
