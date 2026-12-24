# Drought methodology — SPEI for the v0.1 hazard

This memo documents the methodological choice for the v0.1 drought
hazard: the Standardized Precipitation Evapotranspiration Index
(SPEI), 12-month aggregation, computed against a 1961-1990
calibration period using Hargreaves-Samani PET.

## Errata: precipitation units and PET latitude — 2026-10-12 (dev#383)

**Precipitation was never converted to mm.** LOCA2-Hybrid publishes `pr` as a
mass flux in kg m⁻² s⁻¹. The drought hazard assumed mm/day and passed it
through unchanged, so precipitation entered the water balance about 86,400×
too small: a fraction of a millimetre a month against roughly 100 mm of PET.
The index the framework scored was therefore, in effect, a standardised −PET
index, driven by temperature alone, not the climatic water balance this memo
describes. The assumption probably dates from the original climakitae backend;
it was never checked against the direct S3 Zarr stores, which declare the flux
units.

Since 2026-10-12 the hazard converts `pr` to mm/day (×86,400) before the
spatial reduction, records the source and converted units in provenance, and
**refuses** precipitation with missing or unrecognised units, or with a mean
outside 0.001–100 mm/day. The Penman-Monteith companion and the diagnostic
scripts use the same conversion.

**PET latitude is the LOCA2 cell centre.** Hargreaves' extraterrestrial
radiation used the facility's latitude while the drought result is shared by
every building in a cell. The cell's value therefore depended on which building
was assessed first. It now uses the cell centre, so a cell has one drought
value.

**What this supersedes.** Every SPEI figure measured before this date
describes the unconverted index, including:
- the −2.0 cutoff and the 0.50 / 0.85 bands, and the saturation findings that
  motivated them (runs 012–014, dev#268, dev#274, dev#275);
- the M1 decision between Hargreaves and Penman-Monteith (run 016);
- the drought columns of statewide-run-015 and statewide-run-016.

They are kept below as the record of what was done. The SPI companion is
unaffected: precipitation is its only term, and a constant scale factor cancels
in the standardisation.

**Resolved 2026-10-13: cutoff −1.5, bands 0.13 / 0.27.** A statewide re-sweep on
corrected values ([run 019](../prototype_runs/019_drought_resweep.md)) found that
no cutoff saturates and that the baseline now sits where a standardised index
should (15.5% of months below −1.0, against 15.9% expected). The cutoff moved to
McKee's "severe" −1.5 and the bands to twice and four times its 6.7% theoretical
baseline (the fitted index measures about 6%; see below);
see [Threshold values](#threshold-values) and the revisited
[M1 decision](#the-m1-decision-hargreaves-at-20-stays-primary--added-2026-10-05).
The corrected geography differs from the published one: drying is greatest in
the southeastern deserts, the eastern Sierra and the northeast (Imperial, Inyo,
Modoc, Mono, Riverside), not the western Sierra foothills.

## Correction (2026-12-03): Hargreaves day of year through statewide-run-018

This memo has always taken `Ra` from the cell-centre latitude and each day's
day of year. The code did not. Through **statewide-run-018** it passed the
continuous daily record (1961 to the horizon's end) to
`climate_indices.eto.eto_hargreaves`, which takes no dates: it cuts the series
into rows of 366 days and reads the position in the row as the day of year.
Real years average 365.25 days, so the radiation season slid about 0.75 day a
year. At constant temperature (38.6°N) peak PET fell on 20 June in 1961,
12 July in 1990, 12 August in 2031 and 2 October in 2099. Annual PET was
unchanged; its timing against the wet season was not.

Since 2026-12-03 `daily_pet_hargreaves` computes `Ra` itself (FAO-56 eqs.
21–25, the same function as the Penman-Monteith companion) from each day's
calendar day of year, which the caller must pass.

**Size.** Both versions were computed for 45 cached LOCA2 cells (SSP3-7.0,
cutoff −1.5, bands 0.13 / 0.27, one vote per GCM):

| | baseline | mid-century | end-century |
|---|---|---|---|
| cells whose p50 category changes | 0 | 2 | 5 |
| cells whose p17 / p83 category changes | 0 / 0 | 4 / 4 | 17 / 8 |
| median p50 fraction, as computed → corrected | 0.060 → 0.060 | 0.179 → 0.169 | 0.208 → 0.235 |

The sign varies by place: the drifted PET overstated drought on the south
coast and understated it inland and in the north. The largest difference is
Blythe, end-century: 0.564 as computed, 0.825 corrected. With the drift, the
end-century median fell below the mid-century one in 8 of the 45 cells; with
the correct day of year, in none.

**What this affects.**
- The drought columns of every statewide run through statewide-run-018, and the
  re-sweep ([run 019](../prototype_runs/019_drought_resweep.md)). Its finding
  that end-century is not always drier than mid-century is most likely this
  defect.
- The Hargreaves side of the [M1 comparison](#the-m1-decision-hargreaves-at-20-stays-primary--added-2026-10-05)
  ([run 016](../prototype_runs/016_pm_vs_hargreaves_decision.md)). The
  Penman-Monteith companion always used the correct day of year, so the
  comparison set a drifted series against a correct one.
- **Not** the cutoff or the bands. The bands are twice and four times the
  share of months a standardised index puts below −1.5, not fitted values.

statewide-run-019 is the first statewide run with the corrected PET.
Statewide the effect is larger than the 45 cells suggest: in statewide-run-019,
20.5% of the 26,285 buildings change service-life drought category (4,548 up,
847 down), up in the interior valleys and the North Bay and down along the
southern coast; service-life `high` rises from 30.1% to 38.0%. The drift moved
peak radiation into autumn by late century, where it met cooler days, so
projected PET was too low where summers are hot (run 023 memo).

## What SPEI is

The Standardized Precipitation Index (SPI; McKee et al. 1993) is
the historical baseline for drought monitoring. It transforms a
station's precipitation timeseries into a standard-normal score
relative to its own historical distribution, so a value of -1
means "drier than ~84% of years on record" regardless of whether
the station is in the Mojave or in coastal Oregon.

SPI's blind spot is **temperature**. A warmer atmosphere drives
more evapotranspiration; the same precipitation total can leave
soils, plants, and reservoirs much drier under warming. Climate
projections in California show modest precipitation changes but
substantial warming, so SPI alone underestimates future drought.

The Standardized Precipitation Evapotranspiration Index
(SPEI; Vicente-Serrano et al. 2010, *Journal of Climate*) closes
that gap by replacing precipitation P with the climatic water
balance D = P − PET. The transformation pipeline (fit, scale,
standardize) is otherwise identical to SPI.

For California — where mid-to-late-century projections point to
warming-driven drying even where precipitation totals are
roughly steady — **SPEI is the right answer over SPI** for any
forward-looking drought assessment.

## How PET is computed

Hargreaves-Samani (Hargreaves and Samani 1985) is the PET method
used in the v0.1 implementation:

```
PET ≈ 0.0023 · Ra · (Tmean + 17.8) · sqrt(Tmax - Tmin)
```

where `Ra` is extraterrestrial radiation derived from the latitude of the
LOCA2 cell centre (not the facility's; see the errata) and each day's calendar day of year (corrected 2026-12-03; see the correction above), `Tmean` = (Tmin + Tmax)/2, and all temperatures are in
°C. The result is daily PET in mm/day, which the drought module
aggregates to monthly totals before passing to the SPEI fitter.

Hargreaves is **less data-hungry than Penman-Monteith** (which
requires wind, humidity, radiation, vegetation parameters) and
**adequate for monthly aggregation**. Its known weakness is in
humid coastal climates where the simple-temperature formulation
overpredicts PET; in California's Mediterranean climate the bias
is modest. The Class 2 follow-up to a high-flagged drought
exposure should use Penman-Monteith with site-specific
inputs.

The framework uses `climate_indices.eto.eto_hargreaves` from the
upstream `climate-indices` package (NIDIS / NOAA-affiliated, BSD-
licensed). The function signature is
`eto_hargreaves(daily_tmin_celsius, daily_tmax_celsius,
daily_tmean_celsius, latitude_degrees) → np.ndarray (mm/day)`.

## How SPEI is calibrated

```mermaid
flowchart TD
    PR["daily pr<br/>kg m-2 s-1 x 86,400 = mm/day"] --> MP["monthly total"]
    TN["daily tasmin"] --> PET["Hargreaves-Samani PET<br/>tmin, tmax, cell-centre latitude"]
    TX["daily tasmax"] --> PET
    PET --> MPET["monthly total"]

    MP --> BAL["P - PET<br/>the water balance"]
    MPET --> BAL
    BAL --> ACC["12-month rolling sum<br/>SPEI-12"]
    ACC --> CAL["slice 1961-1990<br/>calibration window"]
    CAL --> FIT["fit Pearson Type III<br/>per calendar month"]
    FIT --> Z["z-transform the full series"]
    Z --> FRAC["fraction of horizon months<br/>below the -1.0 cutoff"]

    FIT -.->|"L-scale <= 0 or<br/>abs(L-skew) >= 1"| DEG["fit FAILS -><br/>degenerate zero parameters"]
    DEG -.-> REP["reported in provenance:<br/>spei_fit_ok, spei_failed_month_fits"]

    style FRAC fill:#1f4e5f,color:#fff
    style DEG fill:#5f1f1f,color:#fff
```

**On the monthly totals.** A month with no data aggregates to NaN, not 0. That
distinction is not pedantic: a masked cell once produced monthly totals of 0.0,
so `P − PET` was a constant, every calendar month had zero dispersion, and
Pearson III failed all twelve — yielding SPEI values computed from degenerate
parameters that looked entirely ordinary in the output.

**On the fit.** Provenance *reports* the distribution actually used rather than
asserting Pearson III, because a failed fit produces a number, not an error.

SPEI requires a fitted distribution to map (P − PET) sums to
standard-normal values. The framework fits against the
**1961-1990 baseline**, consistent with extreme_heat's EHT
calibration period and the CDCR / DSH roadmap convention.

### Distribution fitting

The framework fits SPEI to the Pearson Type III distribution via
`climate_indices.indices.Distribution.pearson`. The
`climate-indices` package supports two SPEI fitting distributions:
log-logistic (`Distribution.log_logistic`) and Pearson Type III
(`Distribution.pearson`).

Vicente-Serrano et al. (2010), the foundational SPEI methodology
paper, recommended log-logistic specifically because it
accommodates the negative values that arise in the climatic water
balance D = P − PET, particularly in arid regions where PET
exceeds precipitation across most of the calibration period.
Log-logistic is the canonical SPEI distribution in the European
drought-research literature.

The framework deviates from this canonical recommendation in favor
of Pearson Type III for three operational reasons:

1. **Alignment with US drought monitoring practice.** The NOAA
   National Integrated Drought Information System (NIDIS) and the
   USDA Climate Hubs use Pearson Type III as the dominant
   distribution choice for both SPI and SPEI in their operational
   products. The framework's audience — California state agencies,
   public-sector facility planners, and downstream LEED reviewers —
   is more likely to encounter NIDIS drought outputs than European
   research products. Methodological consistency with the
   operational tool ecosystem is a deliberate choice.

2. **Numerical stability on California's calibration period.**
   California's 1961-1990 baseline at the prototype facilities
   includes few extreme negative D values (San Francisco, Sacramento,
   and the other coastal/Central Valley facilities have wet enough
   winters that PET rarely dominates precipitation across full
   12-month windows). Pearson Type III fits these conditions
   cleanly. Log-logistic offers no clear numerical advantage in
   this regime.

3. **Computational consistency with SPI.** SPI-12 is reported
   alongside SPEI as a precipitation-only indicator (dev#256; see
   "The decision: reported, not scored" below), and both use the
   same distribution family. The alternative (log-logistic for SPEI, Pearson Type III for SPI)
   would introduce a methodological inconsistency that would be
   harder to explain to non-specialist readers.

The choice is validated empirically: the San Francisco baseline
SPEI fraction reproduces Φ(−1.0) ≈ 0.159 to within 0.7
percentage points (observed: 0.152). This confirms Pearson Type
III maps the empirical CDF to standard normal correctly under the
1961-1990 calibration on California climate.

For arid-region facilities outside the prototype set — Imperial
Valley, Mojave, Death Valley — the distribution choice may matter
more, since these regions have larger negative D values that
log-logistic was specifically designed to accommodate. Exposing
the distribution choice as a config knob in
`config/thresholds.yaml::drought`, so methods reviewers can compare
side-by-side at any facility, is part of issue #1; the knob does not
exist yet, and Pearson Type III is fixed in code.

References for the distribution choice:
- Vicente-Serrano, S.M., Beguería, S., and López-Moreno, J.I.
  (2010). "A Multiscalar Drought Index Sensitive to Global
  Warming: The Standardized Precipitation Evapotranspiration
  Index." *Journal of Climate* 23(7): 1696-1718. The foundational
  SPEI methodology paper, recommends log-logistic.
- McKee, T.B., Doesken, N.J., and Kleist, J. (1993). "The
  Relationship of Drought Frequency and Duration to Time Scales."
  *Proceedings of the 8th Conference on Applied Climatology*,
  179-184. The foundational SPI methodology paper, recommends
  Pearson Type III. The framework follows McKee's distribution
  choice, applied to Vicente-Serrano's climatic-water-balance
  input.
- NOAA NIDIS. https://www.drought.gov. Operational reference for
  Pearson Type III usage in US drought monitoring.

## Why the 12-month scale

SPEI's `scale` parameter is the rolling-sum window over which
(P − PET) is accumulated before standardization. Common choices:

| Scale | What it captures | Building relevance |
|---|---|---|
| 1-month | Flash drought, short dry spells | Limited — buildings buffer over weeks |
| 3-month | Seasonal agricultural drought | Some — landscape irrigation pressure |
| 6-month | Crop-cycle drought | Limited for buildings |
| **12-month** | Multi-month / annual drought | **Water-supply, cooling tower makeup, fire-season fuel-moisture** |
| 24-month | Multi-year drought | Reservoir / groundwater stress |

**12-month is the right primary scale for building portfolio
screening.** It captures the multi-month dry-period that drives
water-rationing orders, cooling-tower makeup-water restrictions,
landscape-irrigation curtailment, and fire-season risk
amplification — all of which are the operational pathways through
which drought affects the built environment.

A v0.2 enhancement would report 3-month, 12-month, and 24-month
scales side-by-side so a reviewer can see the full drought
spectrum; the walkthrough notebook
[`07_drought_walkthrough.ipynb`](../../notebooks/07_drought_walkthrough.ipynb)
includes a student exercise that toggles `scale=12` to `scale=3`
and `scale=24` to make the difference visible.

## The chosen indicator

`spei_drought_fraction_12mo` — fraction of horizon months with
SPEI-12 strictly below the cutoff, **−1.5** (McKee "severe" drought;
`config/hazards.yaml` `drought.params.spei_cutoff`). The cutoff was
−1.0 at first; see "The drought cutoff is configurable" and
"Threshold values" below for why it moved.

For each (GCM, horizon) pair the indicator is computed as:

```
fraction = (count of months with SPEI-12 < -1.5) / (total horizon months)
```

The hazard module then aggregates per-GCM values into the
17/50/83 ensemble percentiles and the cross-GCM agreement flag,
following the Pattern A continuous-ensemble convention from
extreme_heat.

## Threshold values

**Current, adopted 2026-10-13 (dev#383, [run 019](../prototype_runs/019_drought_resweep.md)):**

```yaml
drought:
  params:
    spei_cutoff: -1.5          # McKee "severe"; baseline 6.7% in theory, ~6.0% measured
  spei_drought_fraction_12mo:
    direction: ascending
    medium_lower_bound: 0.13   # ~2x the baseline share (~47 of 360 months)
    high_lower_bound: 0.27     # ~4x the baseline share (~97 of 360 months)
    units: fraction
```

The bands follow the rule the extreme-heat bands use: `medium` at twice the
baseline rate, `high` at four times. Statewide (26,285 facilities, Hargreaves):

| horizon | low | medium | high |
|---|---|---|---|
| baseline (1961–1990) | **100%** | 0% | 0% |
| mid-century | 29.6% | 50.5% | 19.9% |
| end-century | 23.6% | 46.3% | 30.1% |

They are screening conventions, chosen by a stated rule, not taken from a
standard (see [These are conventions, not standards](#these-are-conventions-not-standards),
which applies unchanged). Run 019 records the alternatives weighed.

**Everything from here to the end of this section is the superseded record,**
measured on the unconverted index (see the errata).

**Recalibrated 2026-09-10** together with the drought cutoff. Both changed at
once because they are not independent: a threshold is a position on a
distribution the cutoff defines.

```yaml
drought:
  params:
    spei_cutoff: -2.0          # McKee "extreme"; was -1.0 "moderate"
  spei_drought_fraction_12mo:
    direction: ascending
    medium_lower_bound: 0.50   # >=180 of 360 months in extreme drought
    high_lower_bound: 0.85     # >=306 months, i.e. 25 of every 30 years
    units: fraction
```

The indicator is the fraction of a 30-year horizon — 360 months — spent
strictly below the cutoff. At −2.0 the 1961–1990 baseline is **0.017**, about
6 months in 360, so `medium` is roughly 30× the historical rate and `high`
roughly 50×.

### Why the original rule could not survive

The values below were an **additive** shift from a ~16% baseline: `medium` at
+5 percentage points, `high` at +15. [Run 013](../prototype_runs/013_cutoff_sweep.md)
measured the projected change as **multiplicative** — the median moves from
0.017 to 0.832 at −2.0, a 49× shift. No additive rule survives that at any
cutoff, and at 0.20/0.30 the end-century column read 97.7% `high` even at −2.0.

### What 0.50/0.85 produces

Hargreaves, the scored indicator, statewide across 26,206 facilities:

| horizon | low | medium | high |
|---|---|---|---|
| baseline (1961–1990) | **100%** | 0% | 0% |
| mid-century | 40.3% | 51.2% | 8.5% |
| end-century | 10.9% | 40.8% | 48.3% |

### These are conventions, not standards

No California or LEED guidance defines how much time in extreme drought
constitutes `medium`. 0.50/0.85 was chosen as the only pair giving a usable
spread at **both** horizons while keeping the baseline at 100% `low` — a
fitting criterion, not an external one. This is the same honest framing
[`water_supply_drought_calibration.md`](water_supply_drought_calibration.md)
used for its null result, and a reviewer asking "where does 0.85 come from?"
should get "we chose it, here is what it does" rather than a false citation.

### Superseded

```yaml
    medium_lower_bound: 0.20   # v0.1: 20-30% of months at SPEI < -1.0
    high_lower_bound: 0.30     # v0.1: >30% of months
```

The baseline period (1961-1990) by construction has roughly
P(Z < cutoff) of months in drought once Pearson Type III maps the
empirical CDF to standard normal -- 15.9% at -1.0, 2.3% at -2.0.
Run 013 measured 0.155 and 0.017 statewide against those two, which
is independent confirmation the calibration behaves correctly at
every bar and was never the source of the saturation.

The values are first-order; **threshold calibration is an
explicit Phase B external methods-review deliverable** and the
walkthrough notebook flags this prominently.

## The SPI companion — added 2026-09-04

> **The SPI values stand; the SPEI they are compared with was the unconverted
> index (see the errata, dev#383).** Corrected, SPEI still drifts more than SPI, but
> far less than below: see [run 019](../prototype_runs/019_drought_resweep.md).

The first statewide run returned drought **`high` for all 26,205 scored
facilities**, `low` today, with **no `medium` anywhere in California**. That is
not a defect: under SSP3-7.0 rising temperature drives PET up across the whole
state, SPEI falls across the whole state, and every site crosses the −1.0
cutoff. The index is reporting exactly what it should.

It is also useless as a site ranking. A screening tool exists to say which
buildings to look at first, and a column with one value ranks nothing.

### The measurement

`scripts/diagnose_spi_vs_spei.py` computes SPI over the same cells, the same
1961–1990 calibration window, the same 12-month scale, the same Pearson Type III
distribution, and the same −1.0 cutoff. **One thing changes: the PET term is
removed.** Over 8 cells spanning Redding to Blythe, ~60 GCMs each:

| median drought fraction | baseline | end-century | drift |
|---|---|---|---|
| SPEI | 0.155 | 0.933 | **+0.779** |
| SPI | 0.158 | 0.158 | **+0.001** |

End-century distribution:

| | p25 | median | p75 | max | pinned ≥ 0.90 |
|---|---|---|---|---|---|
| SPEI | 0.778 | 0.933 | 0.992 | 1.000 | **57.4%** |
| SPI | 0.108 | 0.158 | 0.233 | 0.464 | **0.0%** |

Two properties matter, and both hold. SPI does not drift, **and** it retains
spread — an index that never moved would be useless in the opposite direction.
Against the existing 0.20 / 0.30 bands, with no recalibration, end-century
splits **65.0% low / 22.4% medium / 12.7% high** where SPEI gives
1.8 / 2.3 / 95.9.

### The decision: reported, not scored

`spi_drought_fraction_12mo` is emitted for every facility and horizon, and
**does not participate in scoring**. The hazard's low/medium/high remains
SPEI-based.

Scoring both would change nothing. The framework combines indicators
worst-of, SPEI is always the worse of the pair under a warming scenario, and
the column would stay `high` statewide while costing the compute. That is
precisely what happened to the April-1 SWE indicator in
[`water_supply_drought.md`](water_supply_drought.md) — computed statewide and
surfaced in no output column.

The pair is reported because the two answer different questions:

* **SPEI** — is it getting drier, *including* the effect of heat? Yes,
  everywhere. This is a real finding about California and it belongs in the
  output.
* **SPI** — is it getting drier from *rainfall alone*? Much less, and it varies
  by site.

Deploying both rather than choosing is what the drought literature recommends
(see the SPI/SPEI discussion in the references), and it is the honest way to
present a hazard whose headline is a statewide condition.

### What this does not settle

Whether Pearson III is the right distribution for California is a separate
question, open as issue #1: there is no published California-specific
goodness-of-fit study for Pearson III against log-logistic or GEV. (The cutoff
itself was re-decided at −1.5 after dev#383; see run memo 019.) That work changes tail *shape*; it
cannot move a mode from 0.93 to 0.16, so it is not the explanation for the
saturation and was never going to be the fix.

### A bias that lands harder on SPI

LOCA2-Hybrid carries a documented **frontal-precipitation low bias** (Baek 2024,
[`weather_library_methodology.md`](weather_library_methodology.md)) — it is
systematically conservative on atmospheric-river intensification. SPEI carries
that bias diluted, its signal being PET-dominated. **In SPI, precipitation is
the only term, so the bias lands undiluted.** Tracked as issue dev#247.

## The drought cutoff is configurable — added 2026-09-08

> **The cutoff is now −1.5** ([run 019](../prototype_runs/019_drought_resweep.md)).
> The figures in this section were measured on the unconverted index (see the
> errata, dev#383); the mechanism it describes is unchanged.

`drought.params.spei_cutoff` in `config/hazards.yaml` sets the SPEI value a
month must fall strictly below to count as in drought. **It is −1.5** (it was
−1.0 when this section was written); this section records why it became a
configuration question.

Run 012 measured what −1.0 costs. It is McKee's (1993) "moderate drought" bar,
and under SSP3-7.0 a warmed California clears it in most months — so the
fraction pins against its ceiling. At end-century under Hargreaves, 37.2% of
facilities sit at exactly 1.000 and `p67 = 1.000`: above the 67th percentile
every facility carries the identical value. **No threshold can band what has no
spread left**, so this is not a calibration problem that new threshold values
could fix.

A stricter bar lowers the baseline the indicator starts from and keeps it off
the ceiling. Measured end-to-end at Sacramento (38.58, −121.49) against the
warm LOCA2 cache:

| cutoff | | baseline | theoretical | end-century |
|---|---|---|---|---|
| −1.0 | moderate | 0.152 | 0.1587 | **0.858** |
| −1.5 | severe | 0.063 | 0.0668 | 0.693 |
| −2.0 | extreme | 0.020 | 0.0228 | **0.468** |

The baselines reproduce P(Z ≤ cutoff) for a standardized index, which is the
check that the calibration is sound at every bar and not only at −1.0.

The fitted index sits slightly under the theoretical rate statewide too. On
the statewide cell layer (all 43,002 land cells, ensemble median, December
2026) the baseline fraction below −1.5 has a median of 0.060 (10th–90th
percentile 0.054–0.066, 99th 0.069), against 0.0668 in theory. The bands
stay at twice and four times the theoretical 6.7% (0.13 / 0.27); every cell
is `low` at baseline under either figure.

Changing this changes every drought number the framework produces. It is a
methodology decision (dev#1), not a tuning knob, and the configured value travels
in provenance as `spei_cutoff` — reporting the module default while values were
computed at another bar would be a silent, undetectable error, so the assessor
reads the configured value in both places.

Out-of-range values are rejected at read time rather than producing plausible
output: a positive cutoff would classify wet months as drought, and below −3.0
nothing is ever in drought and every fraction is 0.0.

## The Penman-Monteith companion — added 2026-09-05

> **Its SPEI used the same unconverted precipitation (see the errata, dev#383).**
> The ETo validation below is unaffected; the drought fractions are under review.

The section above justifies Hargreaves-Samani on the grounds that it is "less
data-hungry than Penman-Monteith (which requires wind, humidity, radiation)".
For LOCA2-Hybrid that premise is **false**. The Cal-Adapt catalog publishes
`rsds`, `hursmin`, `hursmax` and `wspeed` daily alongside `tasmax`/`tasmin` —
exactly the ASCE-EWRI input set. The data-availability argument for Hargreaves
does not apply here, and this section replaces it with the argument that does.

### Why it matters

Temperature-only PET treats warming as pure evaporative demand. Penman-Monteith
accounts for humidity rising with temperature — so vapour-pressure deficit grows
by less than temperature alone implies — and for radiation bounding the energy
available to evaporate. Sheffield, Wood & Roderick (2012) showed temperature-
based PET vastly overstates drought trends relative to PM; Milly & Dunne (2016)
found offline PET methods systematically overestimate continental drying.

The statewide run's drought column — `high` for all 26,205 scored facilities,
no `medium` anywhere in California — is the shape that literature predicts. So
PM is not a refinement here; it is the direct test of whether the framework's
single most saturated output is physical or methodological.

### The implementation is validated

`cal_resilience/hazards/_penman_monteith.py` implements ASCE-EWRI (2005) for the
daily grass reference surface, equivalently FAO-56. It was validated against
**DWR CIMIS** station observations — which publish their own ASCE ETo — by
`scripts/validate_eto_against_cimis.py`, driving the framework's code with CIMIS
station inputs and comparing to the station's own ETo:

| | |
|---|---|
| observed mean | 6.831 mm/day |
| computed mean | 6.836 mm/day |
| mean bias | **+0.005 mm/day** |
| correlation | **0.973** |
| within 0.50 mm/day | 92.2% |

**Widened 2026-09-08 to the full station archive.** Those figures come from the
REST API, which is rate-limited, needs a key and caps a request at 1,750
records — so they cover a handful of stations over a handful of months. DWR
also publishes the whole record over SFTP, so
`scripts/validate_eto_sftp_archive.py` repeats the comparison across
**123 stations and 701,611 station-days, 1989–2025**:

| | |
|---|---|
| mean bias | **−0.038 mm/day** |
| RMSE | 0.286 mm/day |
| correlation | **0.9909** |
| within 0.50 mm/day | 94.3% |

Same conclusion on roughly 700× the evidence.

One trap is worth recording, because it nearly produced the opposite reading.
DWR hosts **two** ETo products on that SFTP: the `pub2/daily`,
`pub2/annualMetric` tree publishes the retired **CIMIS Penman** equation, and
`pub2/CimisPhase3/` publishes **ASCE Penman-Monteith**. Validated against the
legacy tree, the residual is structured — bias +0.163 in the driest quartile of
stations against −0.191 in the wettest, correlating 0.673 with station mean ETo
— which reads exactly like an implementation that over-evaporates in the desert.
It is instead the difference between two equations, which is largest in hot
advective conditions. Against the correct archive the gradient collapses
(quartile spread +0.390 → +0.041, per-station bias sd 0.211 → 0.104) and every
quartile lands on the same side. **The framework does not run high in arid
California.**

The implementation is sound. What follows is not a doubt about the arithmetic.

### The constraint: 9 of 15 GCMs at baseline, 8 for the projections

PM needs seven LOCA2 variables. They do not all publish the same models:

| variables | models | simulations |
|---|---|---|
| `pr`, `tasmin`, `tasmax` (the scored SPEI) | **15** | 70 |
| all seven (PM), historical baseline | **9** | 31 |
| all seven (PM), ∩ ssp3-7.0 projections | **8** | **25** |

Six models drop out of the historical set — **CESM2-LENS, FGOALS-g3,
IPSL-CM6A-LR, KACE-1-0-G, MIROC6, TaiESM1** — because they do not publish the
full variable set. A seventh, **HadGEM3-GC31-LL**, publishes it for historical
but not for ssp370, so the *projections* rest on 8 models and 25 simulations
where the baseline has 9 and 31. That is the 25–31 range the statewide runs
report, and it means baseline and projection percentiles are not drawn from
identical member sets. `wspeed` is the
binding constraint at 11 models, but the intersection is worse than any single
variable: 9, or **40% of the ensemble gone**.

[`ensemble_handling.md`](ensemble_handling.md) decision 3 commits this framework
to all 15 LOCA2-Hybrid GCMs. A PM-based *score* would therefore rest one
Pattern A column on 40% fewer models than every other one, and nothing in the
workbook would say so. The 17th and 83rd percentiles of a 31-member
distribution are not comparable member-for-member with those of a 70-member one.

Note that this count is a property of the catalog on the date above, not a
constant. Re-derive it rather than trusting it if LOCA2 publishes further
members.

### What the measurement says the trade is worth

Measured over 40 distinct LOCA2 cells (`scripts/diagnose_pm_vs_hargreaves.py`):

| | Hargreaves | Penman-Monteith |
|---|---|---|
| median drought fraction, baseline → end-century | 0.155 → 0.979 (drift **+0.824**) | drift **+0.790** |
| mid-century members pinned at the ceiling | **50.5%** | **10.5%** |

Two findings, pulling in different directions:

* **End-century median drift survives PM.** +0.790 against +0.824 is
  near-null.

  **Refined 2026-09-08 by the statewide run** ([run 012](../prototype_runs/012_statewide_penman_monteith.md)).
  That comparison was of medians, over 40 cells, and medians hid most of the
  effect. Across all 26,206 facilities the *distributions* differ sharply:
  facilities pinned at exactly 1.000 fall from **37.2% under Hargreaves to
  2.0% under PM**, and the 10th percentile from 0.882 to 0.474. PM recovers
  substantial spatial discrimination. The earlier sentence here — that the
  saturation is "not a Hargreaves artefact" — was too strong; it is true of
  the median and false of the spread.

  What does survive is the conclusion it pointed to. Under the current
  0.20/0.30 thresholds **both** PET methods band 92–100% `high`, so the PET
  choice does not rescue the column. The binding constraint is the threshold
  calibration, and behind it the −1.0 cutoff (dev#1) — not the PET method.
* **Mid-century is a different story.** Hargreaves pins half the ensemble at the
  ceiling by 2031–2060; PM pins a tenth. There the choice of PET genuinely
  determines the answer.

So PM buys real discrimination at mid-century and almost none at end-century —
in exchange for 40% of the ensemble. That is a genuine trade, not a free
improvement, which is why it is recorded here rather than decided by a commit.

### The decision: reported, not scored

`spei_pm_drought_fraction_12mo` is computed and emitted to the indicators CSV,
GeoJSON and workbook, and is **never passed to `classify()`**. The drought score
remains Hargreaves-based on all 15 GCMs.

Reported rather than scored, the reduced ensemble is a **fact in provenance**
instead of a hidden property of a band. Every row carries `reduced_ensemble:
true`, `ensemble_members`, `ensemble_members_scored_indicator`, and the six
missing model names. Same convention as [the SPI companion](#the-spi-companion--added-2026-09-04),
for a stronger reason: SPI is unscored because it would never change the band,
whereas PM is unscored because scoring it would silently break a stated
commitment.

Promoting PM to the score is therefore a **memo decision** — it requires either
amending decision 3 to admit per-indicator ensembles, or accepting a 9-model
column and saying so in the workbook. Neither is a code change. Tracked as dev#248.
**Decided 2026-10-05: not promoted.** See
[the M1 decision](#the-m1-decision-hargreaves-at-20-stays-primary--added-2026-10-05).

### The hard ceiling, and why it matters for the memo decision

Also from run 012: Hargreaves at end-century has `p67 = 1.000`. Above the 67th
percentile every facility carries the *identical* value, so no threshold can
separate them — there is nothing left to separate. Penman-Monteith has 2.0% at
the ceiling against Hargreaves' 37.2%.

This bears directly on the reported-vs-scored question above. Recalibrating
thresholds fixes mid-century for either PET, and end-century for PM only. For
Hargreaves at end-century the upper third of the portfolio is unrecoverable by
any banding. That is an argument for changing the PET or the cutoff rather than
the bands, and it makes the 9-of-15 trade harder to dismiss than the 40-cell
diagnostic suggested.

### What it inherits, and what it does not

PM removes the temperature-only objection. It does **not** remove:

* **The cutoff and the 1961–1990 baseline.** Untouched by the PET choice. The
  cutoff has since moved to −2.0 (dev#275); the M1 decision below shows the −1.0
  cutoff saturates under PM as well.
* **LOCA2's frontal-precipitation low bias** (dev#247) — PM changes the PET term,
  not precipitation.
* **Wind height.** LOCA2 `wspeed` is a 10 m field adjusted to 2 m by FAO-56
  eq. 47, which assumes a short uniform surface and is least reliable over
  complex terrain — much of California.
* **Elevation.** A reference elevation enters pressure and clear-sky radiation;
  the facility's own elevation is not used, which biases arid high-elevation
  sites slightly.
* **Reference vs actual ET.** This is ETo for a hypothetical grass surface — the
  correct input for SPEI, and *not* comparable to satellite ETa products such as
  OpenET.

## The M1 decision: Hargreaves at −2.0 stays primary — added 2026-10-05

> **Revisited 2026-10-13 on corrected values (dev#383,
> [run 019](../prototype_runs/019_drought_resweep.md)).** Neither PET saturates
> at any cutoff, so finding 1 below no longer holds. The methods still rank
> facilities alike (Spearman 0.85–0.90 at mid-century, 0.81–0.86 at
> end-century), but Penman-Monteith shows more late-century drought: at −1.5 its
> end-century median is 0.263 against Hargreaves' 0.188, and under the adopted
> bands it reads 6.3 / 45.1 / 48.7% low / medium / high against 23.6 / 46.3 /
> 30.1%. **Hargreaves stays the scored primary on ensemble grounds alone** (all
> 15 GCMs against 8–9, `ensemble_handling.md` decision 3), and it is the more
> conservative of the two. The record below is kept as measured.
>
> **Caveat (2026-12-03).** Both measurements used a Hargreaves PET whose
> radiation season drifted with the year (see the correction at the top). The
> Penman-Monteith side was correct. The ensemble argument does not depend on it.

[Proposal 0010](../proposals/0010-drought-ranking-and-pet-defensibility.md)
Phase 1 asked one question before the public release: should the scored column
be **Hargreaves at the fitted −2.0 / 0.50 / 0.85** (status quo), or
**Penman-Monteith at the standard −1.0**? It also asked that the decision rest
on whether PM *ranks* at −1.0, not on where its median sits.

[Run 016](../prototype_runs/016_pm_vs_hargreaves_decision.md) measured it: 200
statewide cells, 25 runs from the 8 PM-complete GCMs, cutoffs −2.0, −1.5 and
−1.0, everything but the PET method held fixed.

| −1.0, end-century, low / medium / high (%) | Hargreaves | Penman-Monteith |
|---|---|---|
| thresholds 0.20 / 0.30 | 0.0 / 0.0 / 100.0 | 2.5 / 0.0 / **97.5** |
| thresholds 0.50 / 0.85 | 0.0 / 12.5 / 87.5 | 4.0 / 17.0 / **79.0** |

**Decision: Hargreaves + −2.0 / 0.50 / 0.85 remains the scored primary** on all
15 GCMs. Penman-Monteith remains the reported, unscored companion described
above. Three findings carry it:

1. **PM does not rank at −1.0.** It is 96–98% `high` at both future horizons
   with the thresholds −1.0 was paired with. Even the fitted pair leaves 79%
   `high` at end-century.
2. **The temperature-only objection does not hold on LOCA2 California.** It is
   an argument about the PET *trend*. Here PM ETo rises more than Hargreaves
   PET by end-century (+10.4% against +7.8%). Evaporative demand drives the
   saturation (removing PET collapses the drift; see the SPI companion), but
   the choice between these two models of it does not.
3. **The two methods rank the state alike.** The Spearman correlation of cell
   medians is 0.82–0.84 at mid-century and 0.72 at end-century. Where they
   differ, neither dominates: at −2.0 PM bands ~90% of cells `low` at
   mid-century, where Hargreaves splits three ways.

This changes the *justification* for −2.0 / 0.50 / 0.85, not its status. The
thresholds remain a fitting criterion (see
[These are conventions, not standards](#these-are-conventions-not-standards)).
But the fit is not compensating for a temperature-only PET, because the
conventional cutoff saturates under both methods.

**The input-bias caveat (proposal 0010).** PM inherits the LOCA2 input biases
in `loca2_bias_exposure.md` (solar high, dry). SPEI standardises each series
against its own 1961–1990 fit, so a *stationary* bias largely cancels. Only the
PET trend moves the drought fraction. The input bias is therefore not a reason
to discard the PM companion, and it is not why PM was not promoted.

**Ensemble weighting (dev#355, resolved 2026-10-05).** These numbers, like run 014,
took ensemble percentiles over runs rather than one vote per GCM; scoring has used
one vote per GCM since 2026-10-05
([`ensemble_handling.md`](ensemble_handling.md) decision 2). The decision holds
under either weighting: per GCM, PM at −1.0 is *more* saturated (85% `high` at
0.50 / 0.85).

## Limitations

* **PET via Hargreaves is approximate.** Penman-Monteith is the reference
  method, and LOCA2 publishes its inputs (see the companion above). It is
  computed as a reported companion. It was not promoted to the score: at the
  standard cutoff it saturates as Hargreaves does, on 8–9 rather than 15 GCMs
  (see the M1 decision).
* **No snowpack modeling.** Sierra facilities depend heavily on
  snowmelt-driven water supply; SPEI's water-balance formulation
  treats winter precipitation as immediately available and so
  underestimates drought stress for snowmelt-dependent regions.
  A v0.2 enhancement would chain SPEI with a simple snow-balance
  model (CalSim conventions) or use a published SWE-based index.
* **Monthly aggregation masks intra-monthly precipitation
  patterns.** A month with 30 inches in one storm and 0 inches
  elsewhere is hydrologically very different from 30 inches spread
  evenly, but SPEI sees the same monthly total.
* **No groundwater dynamics.** Long-term aquifer drawdown
  (Central Valley, Salinas Valley) is not modeled; the indicator
  is climatic, not hydrologic.

## v0.2 enhancements

1. **Multiple scales reported alongside.** 3-month, 12-month, and
   24-month SPEI in the workbook, so a reviewer can see whether a
   facility is at risk of fast or slow drought.
2. **Snow-modified SPEI.** For Sierra facilities, accumulate
   winter precipitation as snow and release as melt over the
   spring rather than treating winter precip as immediately
   available.
3. **Penman-Monteith PET** using WRF hourly data where the
   additional input variables are available.
4. **A 1961-2020 calibration alternative** for the case where
   reviewers prefer a longer baseline (matching some CDCR
   conventions).

## References

* Vicente-Serrano, S.M., Beguería, S., and López-Moreno, J.I.
  (2010). *A Multiscalar Drought Index Sensitive to Global
  Warming: The Standardized Precipitation Evapotranspiration
  Index*. Journal of Climate 23(7): 1696-1718.
* McKee, T.B., Doesken, N.J., and Kleist, J. (1993). *The
  relationship of drought frequency and duration to time scales*.
  Eighth Conference on Applied Climatology, AMS. The original SPI
  paper.
* Hargreaves, G.H. and Samani, Z.A. (1985). *Reference crop
  evapotranspiration from temperature*. Applied Engineering in
  Agriculture 1(2): 96-99.
* CDCR (2023), *Sustainability Roadmap*. The drought-relevant
  reporting convention used here (1961-1990 baseline, monthly
  aggregation, multi-month focus).
* ASCE-EWRI (2005). *The ASCE Standardized Reference
  Evapotranspiration Equation*. Task Committee on Standardization
  of Reference Evapotranspiration, ASCE. The equation implemented
  in `_penman_monteith.py`.
* Allen, R.G., Pereira, L.S., Raes, D., and Smith, M. (1998).
  *Crop evapotranspiration: Guidelines for computing crop water
  requirements*. FAO Irrigation and Drainage Paper 56. Equivalent
  for the daily grass reference surface.
* Sheffield, J., Wood, E.F., and Roderick, M.L. (2012). *Little
  change in global drought over the past 60 years*. Nature 491:
  435-438. Temperature-based PET overstates drought trends
  relative to Penman-Monteith.
* Milly, P.C.D. and Dunne, K.A. (2016). *Potential
  evapotranspiration and continental drying*. Nature Climate
  Change 6: 946-949.
* DWR CIMIS — https://cimis.water.ca.gov/ — the station network the
  ETo implementation is validated against.
* `climate-indices` package — https://github.com/monocongo/climate_indices
* U.S. Drought Monitor — https://droughtmonitor.unl.edu/
