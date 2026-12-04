# Run 019 — drought re-sweep on corrected precipitation (dev#383)

**Date:** 2026-10-13. EC2 us-west-2, warm cache
**Code:** `c208a18` (main), via `scripts/run_cutoff_sweep_ec2.sh` (`SWEEP_LABEL=c383`, `HAZARD=drought`)
**Portfolio:** the run-015/016 SPI portfolio, 26,285 facilities; drought only
**Scenario:** SSP3-7.0
**Rungs:** SPEI-12 cutoffs −1.0, −1.25, −1.5, −1.75, −2.0; about 21–26 min each, 0 skipped, 0 failures
**Analysis:** `scripts/analyze_drought_sweep.py` over each rung's `*_indicators.csv`

> **Correction (2026-12-03): Hargreaves day of year.** This sweep, like every drought result
> through statewide-run-018, used a Hargreaves PET whose radiation season drifted about 0.75 day a
> year. The cutoff and bands do not depend on it. The finding below that end-century is not always
> drier than mid-century most likely does. See `docs/methods/drought_spei.md`, "Correction
> (2026-12-03)".

**Decision: cutoff −1.5 (McKee "severe"), bands 0.13 / 0.27**, twice and four times the share of months a
standardised index puts below −1.5 at baseline (6.7%). Adopted 2026-10-13.

## Why the sweep was re-run

Until dev#384 the drought hazard fed LOCA2 precipitation into SPEI in kg m⁻² s⁻¹, as if it were
mm/day, so precipitation entered the water balance 86,400× too small. Every earlier sweep (runs
012–014), the M1 PET decision (run 016) and the drought columns of statewide runs 012–016
measured that index, not SPEI. The finding that "−1.0 saturates", which moved the cutoff to −2.0
on 2026-09-10, was a property of the defect.

## The corrected index behaves as a standardised index should

The 1961–1990 baseline now sits at the share of months the normal distribution predicts below each
cutoff:

| cutoff | McKee class | expected | observed (statewide median) |
|---|---|---|---|
| −1.0 | moderate | 15.9% | 15.5% |
| −1.5 | severe | 6.7% | 6.0% |
| −2.0 | extreme | 2.3% | 1.4% |

At −2.0 the observed rate falls short of the expected one; the tail is estimated from few months, which
is one reason not to band on it. No cutoff saturates: no facility sits at the ceiling at any horizon,
and every rung has 250–385 distinct values in the future horizons.

## What the sweep measured

Median SPEI-12 drought fraction across facilities (ensemble median per facility):

| cutoff | baseline | mid-century | end-century |
|---|---|---|---|
| −1.0 | 0.155 | 0.311 | 0.297 |
| −1.25 | 0.100 | 0.236 | 0.239 |
| −1.5 | 0.060 | 0.175 | 0.188 |
| −1.75 | 0.034 | 0.128 | 0.149 |
| −2.0 | 0.014 | 0.083 | 0.110 |

The ranking is stable across cutoffs: the Spearman correlation of end-century medians is 0.93–0.99
between any two rungs.

**End-century is not always drier than mid-century.** At −1.5, 32% of facilities have a lower
end-century fraction than mid-century (56% at −1.0, 19% at −2.0). The likely cause is wetter
late-century winters in parts of the north under SSP3-7.0 (not separately measured here); the index
reports it rather than forcing a monotone trend.

## The options weighed

Every option keeps the baseline 100% `low`. Shares are low / medium / high, %.

| option | cutoff | bands | mid-century | end-century |
|---|---|---|---|---|
| **A (adopted)** | −1.5 | 0.13 / 0.27 (2× / 4× baseline) | 29.6 / 50.5 / 19.9 | 23.6 / 46.3 / 30.1 |
| B | −1.0 | 0.32 / 0.48 (2× / 3× baseline) | 54.0 / 33.4 / 12.6 | 55.7 / 28.4 / 15.9 |
| C | −1.0 | 0.26 / 0.36 (maximum spread) | 29.8 / 36.2 / 34.1 | 35.7 / 32.1 / 32.1 |
| D | −2.0 | 0.05 / 0.09 (2× / 4× baseline) | 17.0 / 39.2 / 43.8 | 9.4 / 32.6 / 58.1 |

- **B** uses the conventional cutoff, but a moderate-drought fraction cannot climb far above its
  15.9% start, so `high` stays thin; at 2× / 4× it would be 3–5%.
- **C** splits each horizon into near-thirds. It ranks well, but a category would then mean a
  facility's place in the state rather than an amount of drought.
- **D** bands on the poorly estimated 2% tail and leans `high`.
- **A** sits on a standard McKee bar, its bands mean the same as the extreme-heat bands ("twice and
  four times the baseline rate"), it spreads both future horizons (1.48 and 1.53 bits of ranking
  information), and the highest baseline facility (0.072) is well below the `medium` line.

The bands remain **screening conventions**, chosen by a stated rule rather than taken from a standard;
no California or LEED guidance defines them.

## Option A statewide

| horizon | low | medium | high |
|---|---|---|---|
| baseline (1961–1990) | 26,285 (100%) | 0 | 0 |
| mid-century (2031–2060) | 7,787 (29.6%) | 13,270 (50.5%) | 5,228 (19.9%) |
| end-century (2070–2099) | 6,205 (23.6%) | 12,162 (46.3%) | 7,918 (30.1%) |

The median facility spends about 22 of 360 months below −1.5 at baseline, 63 at mid-century and 68 at
end-century.

**The geography changes.** End-century drought is highest in Inyo, Imperial, Mono, Riverside, Modoc and
Tulare; Imperial, Inyo and Modoc are 100% `high`. It is lowest on the north coast and in the Bay Area;
35 counties have no `high` facility. The published runs put the Sierra and foothill counties highest
(Mono, Mariposa, Tuolumne, Nevada, Lake 100% `high` in run 015); that pattern came from the defect.
Corrected end-century values correlate only weakly with the published categories (Spearman 0.39).

Against statewide-run-016 (end-century, facilities):

| published → corrected | low | medium | high |
|---|---|---|---|
| low (1,580) | 1,093 | 456 | 31 |
| medium (10,355) | 2,775 | 6,329 | 1,251 |
| high (14,350) | 2,337 | 5,377 | 6,636 |

## The M1 question, corrected

Penman-Monteith (8–9 GCMs, reported, not scored) against Hargreaves (15 GCMs, scored), at −1.5:

- they rank facilities alike: Spearman 0.88 at mid-century, 0.82 at end-century (0.85–0.90 and
  0.81–0.86 across all cutoffs);
- Penman-Monteith shows more late-century drought: median 0.263 against 0.188, and under the adopted
  bands 6.3 / 45.1 / 48.7 against Hargreaves' 23.6 / 46.3 / 30.1 at end-century.

Neither method saturates, so the earlier reason for keeping Hargreaves ("Penman-Monteith saturates at
−1.0 too") no longer holds. The remaining reason is ensemble size: Hargreaves uses all 15 GCMs, as
`ensemble_handling.md` decision 3 requires, where Penman-Monteith has 8–9. **Hargreaves stays the scored
method, and it is the conservative one:** a reader should expect the better PET to show more drying.

## Status

The cutoff, bands and module default changed with this memo (dev#386). The corrected statewide run is
statewide-run-017 ([run 020](020_statewide_run_017.md)); its drought column matches the −1.5 rung
here exactly.
