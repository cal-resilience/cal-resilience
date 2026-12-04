# Extreme heat — the relative indicator's bands (recalibrated 2026-10-07)

## Decision status

- **Decided:** 2026-10-07 (dev#362), proposal 0010 Phase 0.2.
- **Scope:** the `days_above_threshold` bands in
  `config/thresholds.yaml::extreme_heat`. No other heat indicator changes.
- **Takes effect:** the next statewide run. statewide-run-015 and earlier carry
  the previous bands.

## The indicator

`days_above_threshold` counts days per year above a facility's **own** Extreme
Heat Threshold (EHT): the 98th percentile of its 1961–1990 daily maximum
temperature, pooled over one representative run per GCM
(`ensemble_handling.md` decision 2). It is the hazard's **local-relative** heat
signal. The absolute indicators (`days_above_95f`, `days_above_100f`, `cdd_65f`)
are the cross-site signal, and `heatwave_count` measures persistence. The heat
hazard scores the **worst** of its indicators.

Because the EHT is a 98th percentile, the baseline is about **7.3 days a year
everywhere by construction** (2% of 365). statewide-run-015 measured 6.7–7.8.

## Why the old bands failed

The old bands were **10 / 20** days. They were set additively near the baseline,
citing the CDCR roadmap's "+17–25 days by mid-century for some inland
facilities".

The projected change is **multiplicative**: the median goes from 7.3 days at
baseline to 23.5 at mid-century and 44.5 at end-century (SSP3-7.0), a six-fold
rise that every site shares because the threshold moves with the site. At 10 / 20
the indicator put **88.9% of facilities `high` and 100% `medium` or worse** at
end-century. Through worst-of, it set the hazard's end-century score almost
everywhere, so heat carried 0.50 bits of ranking information in the
site-screening tally (dev#253).

This is the failure drought had before dev#275: an additive band on a
multiplicative change.

## The new bands: 15 / 30 days, twice and four times the baseline

| bands | mid-century L / M / H | end-century L / M / H |
|---|---|---|
| 10 / 20 (old) | 1.4 / 35.4 / 63.1 | 0.0 / 11.1 / 88.9 |
| **15 / 30 (adopted)** | **23.7 / 60.2 / 16.1** | **1.1 / 28.7 / 70.2** |
| 22 / 44 (3× / 6×) | 42.9 / 57.1 / 0.0 | 16.3 / 33.3 / 50.4 |
| 30 / 50 | 83.9 / 16.1 / 0.0 | 29.8 / 34.6 / 35.6 |

Indicator-level shares (%) of statewide-run-015's 26,285 facilities. Each
facility is banded on its ensemble median; the shares are recomputed exactly
from the stored values, not re-run.

**The criterion is drought's** (`drought_spei.md`, "These are conventions, not
standards"): keep the 1961–1990 baseline at **100% `low`** (the maximum baseline
value is 7.8 days, under 15), and give a usable spread at **both** future
horizons. No pair spreads all three categories at both horizons:
- **15 / 30** is the only candidate with a three-way spread at mid-century, at
  the cost of almost no `low` at end-century.
- **22 / 44** balances end-century but has no `high` at mid-century.

15 / 30 was chosen because mid-century is the horizon where a site's heat
trajectory is most decision-relevant and where the old bands already saturated.
The bands read plainly: a facility is `medium` once it sees **twice** its
historical count of extreme-heat days, and `high` at **four times**.

These are **screening conventions**. No California or LEED guidance defines how
many days above a local 98th percentile count as "high", and the pair was chosen
by the fitting criterion above, as drought's was.

## What it does, and does not, do to the hazard

The heat **hazard** scores the worst of its indicators. Once this indicator
stops saturating, the others set the score. End-century, statewide-run-015
values:

| | heat hazard `high` | ranking information |
|---|---|---|
| old bands | 88.9% | 0.50 bits |
| **new bands** | **73.3%** | **0.84 bits** |
| (reference: relative indicator not scored at all) | 72.1% | — |

The remaining ~73% `high` is the **absolute** signal: `heatwave_count` (66%
`high`), `cdd_65f` (62%), `days_above_95f` (53%) and `days_above_100f` (51%).
Those are anchored to fixed physical thresholds (NWS / OES heat criteria, HVAC
degree-day conventions). A facility with 55 days a year above 95 °F *is* hot, so
recalibrating those against the future would be the wrong move. Under SSP3-7.0,
most state facilities are genuinely hot at end-century. The recalibration stops
the local-relative indicator from asserting that everywhere is equally extreme.
It does not, and should not, make the heat column say California stays cool.

> **Correction (2026-12-03).** `cdd_65f` was counted on the daily maximum
> through statewide-run-018, about three times the conventional daily-mean
> value, so the 62% above describes that defect and not an HVAC convention.
> The indicator is now on the daily mean and its bands are back at
> 1500 / 3000; see `degree_days.md`, "Correction". The 15 / 30 bands for
> `days_above_threshold` are not affected.

`heatwave_count` is also relative to the local EHT (baseline about 1 a year;
bands 2 / 5). Recalibrating it too moves the end-century hazard only 73% → ~70%
`high`. It is left unchanged; revisit it if the methods review (M5) asks.

## References

- dev#362: the finding and the options.
- dev#253: the site-screening tally and per-hazard ranking information.
- `drought_spei.md`: the precedent and the fitting criterion.
- `docs/prototype_runs/017_statewide_run_015.md`: the source run.
