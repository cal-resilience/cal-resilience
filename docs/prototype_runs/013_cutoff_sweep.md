# Run 013 — SPEI cutoff sweep, statewide

**Date:** 2026-09-10
**Portfolio:** SPI statewide, 26,206 facilities
**Scenario:** SSP3-7.0
**Runner:** `scripts/run_cutoff_sweep_ec2.sh`, assessment-only against the run-012 cache
**Rungs:** `spei_cutoff` = −1.5 and −2.0, compared against run 012 at −1.0
**Wall clock:** ~1h22m per rung

Both rungs were confirmed to have used distinct cutoffs by reading
`spei_cutoff` out of the **provenance in the delivered data**, not from the
runner's log line — a stronger check, and the reason that value is carried in
provenance at all.

## Why this run exists

Run 012 found the drought column saturated: `high` for all 26,205 scored
facilities, and — worse — `p67 = 1.000` under Hargreaves at end-century, meaning
a third of the portfolio carried the *identical* value. No threshold can
separate what has no spread. That pointed at the −1.0 "moderate drought" cutoff
as the thing discarding the information, ahead of the thresholds (dev#1).

## The calibration is sound at every bar

| cutoff | measured baseline | P(Z ≤ cutoff) |
|---|---|---|
| −1.0 | 0.155 | 0.1587 |
| −1.5 | 0.063 | 0.0668 |
| −2.0 | 0.017 | 0.0228 |

Three independent confirmations that the 1961–1990 Pearson III fit behaves as a
standardized index should. The baseline was never the problem.

## The cutoff fixes the ceiling

Hargreaves, end-century, the horizon the `service_life` column bands from:

| | −1.0 | −1.5 | −2.0 |
|---|---|---|---|
| at exactly 1.000 | **37.2%** | 20.3% | **2.8%** |
| p10–p90 span | 0.118 | 0.281 | **0.497** |
| distinct values (3 dp) | 171 | 278 | **414** |
| p67 | **1.000** | 0.983 | 0.931 |

At −2.0 the ceiling is essentially gone: 4× the spread and 2.4× the distinct
values. Penman-Monteith reaches 0.0% at the ceiling from −1.5 onward.

## The cutoff does NOT fix the banding

Under the current 0.20/0.30 thresholds, end-century:

| cutoff | Hargreaves | Penman-Monteith |
|---|---|---|
| −1.0 | 100.0% high | 94.5% high |
| −1.5 | 99.3% high | 89.2% high |
| −2.0 | **97.7% high** | 84.6% high |

Because warming moves the Hargreaves median from 0.017 to 0.832 at −2.0 — a
**49× shift**. The thresholds were designed as a *shift from baseline*: ~16%
baseline, `medium` at +5 percentage points, `high` at +15. The projected change
is multiplicative, not additive, and outruns any additive rule at any cutoff.

**These are two separate problems and run 012 conflated them.** The ceiling is
information destroyed before banding begins, and the cutoff fixes it. The
thresholds are a calibration for a climate the projections have left, and the
cutoff does not touch them.

## Threshold options at −2.0

Hargreaves — the scored indicator — with baseline banding 100% `low` under every
option below, which is the constraint any candidate has to satisfy:

| thresholds | mid-century low/med/high | end-century low/med/high |
|---|---|---|
| 0.20 / 0.30 (current) | 7.3 / 4.6 / 88.1 | 1.1 / 1.2 / 97.7 |
| 0.35 / 0.60 | 20.2 / 36.5 / 43.3 | 3.1 / 16.5 / 80.3 |
| 0.40 / 0.70 | 25.6 / 43.2 / 31.2 | 4.6 / 29.5 / 65.9 |
| 0.50 / 0.80 | 40.3 / 43.1 / 16.6 | 10.9 / 36.0 / 53.0 |
| **0.50 / 0.85** | **40.3 / 51.2 / 8.5** | **10.9 / 40.8 / 48.3** |
| 0.55 / 0.85 | 50.6 / 40.9 / 8.5 | 12.4 / 39.3 / 48.3 |
| 0.60 / 0.90 | 56.7 / 41.7 / 1.6 | 19.7 / 40.6 / 39.8 |

## The decision this run cannot make

Choosing among those rows is a methodology decision, not a measurement. Three
framings, with what each costs:

1. **Fixed absolute thresholds** on the −2.0 distribution. Stable across runs
   and across portfolios, and a facility's band means the same thing in every
   report. The values are screening conventions with no published California
   basis, and the memo must say so — the same honest framing
   `water_supply_drought_calibration.md` used for its null result.
2. **Terciles of the observed statewide distribution.** Guarantees a spread, and
   is self-fulfilling: always a third `high`, and the meaning of `high` changes
   with every run and every portfolio. Poor for a screening tool.
3. **Accept the saturation as physical.** California drought exposure under
   SSP3-7.0 may genuinely be high nearly everywhere, in which case a saturated
   column is the true answer and the continuous value carries the ranking. Most
   honest, and it invites the reviewer question that the column is uninformative.

Recommendation: **option 1 at 0.50 / 0.85**, which is the only row giving a
usable spread at *both* horizons while keeping baseline 100% `low`. The values
are conventions and the memo has to say so plainly.

## What did not change

`spei_cutoff` remains **−1.0** in `config/hazards.yaml` and the thresholds remain
0.20/0.30. This run produced evidence, not a default change. Adopting −2.0 is a
methodology decision under dev#1.

## Data

`statewide_cutoff_1p5.tar.gz` and `statewide_cutoff_2p0.tar.gz`, 288,266 rows
each, all 26,206 facilities, SPEI / SPI / Penman-Monteith at every horizon.
