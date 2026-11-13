# Proposal 0014 — Future-climate design conditions for the weather library

| | |
|---|---|
| Status | Accepted (2026-11-12): D1-D6 as recommended; D7 adds the JA2 columns |
| Date | 2026-11-12 |
| Target release | A weather-library point release after v0.1.2 |
| Target effort | 4-6 contributor-weeks across six PRs; WRF reads on EC2 (cost measured in PR 3) |
| Prerequisites | Weather library v0.1.2 (EnergyPlus-readable EPWs, climakitae 1.6); the WRF bias-adjustment memo correction (#49, done) |
| Author | cal-resilience contributors |
| Cross-references | Issue #50; proposal 0003 (future weather library); `docs/methods/tmy_methodology.md`, `weather_library_methodology.md`, `ensemble_handling.md` |

## Summary

The weather library's 207 EPW files carry `DESIGN CONDITIONS,0`, and no `.ddy`
design-day files ship with them. An engineer who runs a future-climate
simulation still sizes the equipment for today's ASHRAE design days, which
undercuts the point of a future-weather library.

This proposal adds **future-period design conditions** for every library site,
period and scenario:

- a `.ddy` file of EnergyPlus `SizingPeriod:DesignDay` objects;
- the EPW `DESIGN CONDITIONS` record;
- a summary table of every value, with its baseline, per-model values and range.

The method is the ASHRAE Handbook—Fundamentals chapter 14 statistics,
computed per model from 30 years of hourly WRF output. Each model's change is
added to an observed station baseline that our own code computes. This is the
approach of Canada's official future design values (Cannon et al. 2020).

## Why not compute them from the library files

Design conditions describe rare hours: the 0.4% cooling value is exceeded
about 35 hours a year. ASHRAE computes them from about 25 years of pooled
hourly data. A typical meteorological year is built to be typical, so its
tails are too mild, and the library's files are an hourly median of four
typical years, which flattens the tails again.

A single-year approximation on OneBuilding's observed TMYx files shows the
size of the error. At Visalia it gives a 99.6% heating value of 3.6 °C,
against ASHRAE's −1.0 °C. **Design conditions are therefore never computed
from a TMY or from the ensemble-median series.**

## What exists

- **ASHRAE method.** HOF chapter 14 describes the statistics:
  - percentiles of the pooled hourly distribution;
  - mean coincident values from joint distributions;
  - daily ranges;
  - Gumbel method-of-moments extremes;
  - monthly percentiles.

  The detailed algorithm reports (RP-1453, RP-1613, RP-1699) are paywalled,
  and ASHRAE's station tables are licensed data.
- **Open-source code.** No package computes chapter 14 from multi-year hourly
  data. ladybug (AGPL-3.0) reads and writes `.ddy` files and the EPW header,
  but its design days are single-year approximations. psychrolib (MIT)
  implements the chapter 1 psychrometrics.
- **Future values in practice.**
  - Canada (Cannon et al. 2020; the PCIC Design Value Explorer) computes each
    design value in each model and adds the modelled change to the observed
    reference value.
  - CIBSE's TM49 design summer years select events of chosen severity.
  - No California agency publishes future design conditions. The CEC's 2028
    code cycle is moving to future-looking weather files, and should be
    watched.

## Method (to be written as `docs/methods/design_conditions.md`)

### 1. Statistics per model

For each of the library's four WRF models, compute the statistics from **all
hours of each 30-year window**:

- at the 3 km cell the library uses;
- in local standard time;
- from the same raw variables the TMY uses (`t2`, dew point, `psfc`, and the
  earth-relative `u10`/`v10`).

The windows match the library's periods:

- baseline 1985–2014;
- SSP3-7.0 2031–2060 and 2070–2099;
- the two mid-century bridges at warming levels 1.7 °C and 2.1 °C, with the
  library's bridge disclosure.

Statistics are never computed from pooled hours of several models.

### 2. Anchoring to an observed baseline

For each element and model:

```
future(model) = observed baseline (station, 1985–2014)
              + [ WRF_model(future window) − WRF_model(1985–2014) ]
```

- **Additive changes** for temperatures: dry bulb, wet bulb, dew point,
  coincident values, ranges and extremes.
- **Humidity ratio and enthalpy** are recomputed from the adjusted dry bulb
  and dew point, so every state stays physical.
- **The observed baseline** is computed by our code from NOAA ISD hourly
  data for the library site's TMY3 station (USAF id, already in the
  registry). It is not copied from ASHRAE. This keeps the method identical on
  both sides and avoids redistributing licensed values.
- **Raw WRF values** and the baseline bias are published as diagnostics.

**Why anchor.** The WRF runs are bias-adjusted only *a priori*: the driving
model's monthly-mean climatology is corrected before downscaling (#49).
Variability and extremes are not corrected, and WRF's own biases (marine
layer, summer dry-soil warmth) sit exactly in the tails that design
conditions measure. A change computed within one model cancels most of that
bias.

**Disclosed consequence.** Anchored design conditions describe the station's
climate plus the WRF change. They will not match the extremes inside the
library EPW, which is raw WRF. That is the right trade for sizing; the `.ddy`
header and the memo say so.

### 3. Ensemble

`ensemble_handling.md` decision 1 sets a 17/50/83 bracket. With four models
that bracket cannot be estimated, so this proposal amends decision 1 for
n = 4:

- **Central value:** the median of the four, i.e. the mean of the middle two.
  This is computed per element, and coincident humidity is then rebuilt from
  the median values so that each design day is a physical state.
- **Range:** the four-model minimum and maximum, labelled "4-model range (not
  a likely range)".
- **Per-model values** appear in the summary table.
- **`ensemble_gcms: 4`** appears on every output.
- **Upper-model design days (optional, D3).** A second set built from the
  warmest model's own tuple, for critical facilities. It is labelled as the
  upper model, not as a percentile.

### 4. Scope

A core set first:

| Group | Elements |
|---|---|
| Heating | 99.6% and 99% dry bulb; humidification dew point at 99.6% and 99% |
| Cooling | 0.4%, 1% and 2% dry bulb with mean coincident wet bulb |
| Humidity | 0.4% and 1% wet bulb, dew point and enthalpy, each with mean coincident dry bulb |
| Ranges | hottest-month mean daily range; the range coincident with the monthly 5% dry bulb |
| Monthly | 2% and 5% dry bulb with mean coincident wet bulb |
| Extremes | annual minimum and maximum: mean, standard deviation, Gumbel 5/10/20/50-year values |
| Wind | mean coincident speed and prevailing direction; 1% extreme speed (**lower confidence**) |

Wind is flagged because WRF's hourly 10 m wind for a 3 km cell is not an
airport anemometer.

### 5. Solar

Design days use EnergyPlus's `ASHRAEClearSky` model:

- clearness 1.0 on cooling days;
- clearness 0.0 on heating days.

This avoids redistributing ASHRAE's licensed clear-sky coefficients (taub,
taud). WRF cannot provide a future change in them, since its aerosol is
climatological. A fitted-tau option is out of scope (D4).

### 6. Outputs

1. **`.ddy`** per site, period and scenario. It follows the established
   OneBuilding layout and naming: day 21 of the coldest or hottest month,
   `DefaultMultipliers`, standard-atmosphere pressure at the station
   elevation, and a header comment recording the method, window, scenario,
   anchoring, models and ensemble statistic.
2. **EPW `DESIGN CONDITIONS`** in the 2021+ field layout, with the empty
   field after the source string that ladybug requires. The "weather and
   shielding factor" is left empty.
3. **Summary table** (CSV plus a readable text file). For every element it
   gives the observed baseline, each model's raw baseline, raw future value
   and change, and the median, minimum and maximum.

### 7. Validation (gates)

- **V0, algorithm (the release gate).**
  - Our code, run on ISD hourly data over ASHRAE's own period, reproduces the
    published ASHRAE 2025 values within stated tolerances. The proposed
    tolerances (D5):
    - dry-bulb percentiles ±0.3 K;
    - coincident wet bulb and dew point ±0.5 K;
    - extreme means ±0.3 K and 50-year values ±1 K.
  - Stations: Visalia and Fresno, plus coastal (San Francisco, San Diego,
    Los Angeles, Arcata), desert (Palm Springs, Blythe) and mountain
    (Bishop, Truckee). The comparison tables stay in working material; the
    public memo reports only pass or fail and the largest difference.
- **V1, model fidelity.** Compare WRF baseline values with the ISD baseline
  per element. The ERA5-driven WRF run is compared too, to separate WRF's
  own bias from the driving model's.
- **V2, robustness.** Compare against climakitae's station quantile mapping
  (temperature and dew point only) as a sensitivity check. Agreement within
  about 0.5 K supports the change method.
- **V3, plausibility.** Check that heating changes exceed cooling changes, as
  the observed trend in chapter 14 shows. Cross-check against LOCA2 daily
  Tmax/Tmin percentile changes at the same cell.
- **V4, format.**
  - Every `.ddy` runs in an EnergyPlus sizing run.
  - ladybug parses every `.ddy` and EPW header; this is a test-only
    dependency.
  - The Visalia baseline matches OneBuilding's `.ddy` field by field in
    structure.

## Phases

| PR | Content | Gate |
|---|---|---|
| 0 | This proposal | review |
| 1 | `docs/methods/design_conditions.md`; the `ensemble_handling.md` decision 1 amendment for n = 4 | review |
| 2 | Statistics engine on psychrolib, plus ISD hourly acquisition for the library's stations | **V0** at the validation stations |
| 3 | WRF hourly reads per model and window (direct S3, same cells as the library); per-model statistics and changes | V1, V3; cost measured |
| 4 | Writers: `.ddy`, EPW `DESIGN CONDITIONS`, the summary table | V4 |
| 5 | Generation for all sites on EC2; release notes; V2 report | every file passes V4 |

## Decisions

Decided 2026-11-12: D1-D6 take the recommended option; D7 adds the Title 24
JA2 columns to the summary.

- **D1, anchoring.** (a) Observed ISD baseline plus each model's change
  (**recommended**); (b) raw WRF, consistent with the EPW; (c) climakitae
  station quantile mapping.
- **D2, horizons.** (a) The library's fixed periods, so each file pairs with
  an EPW (**recommended for this release**); (b) also warming-level windows,
  as Cal-Adapt and Canada use, in a later release.
- **D3, upper-model design days.** Ship them for critical facilities
  (recommended), or report only the range in the summary.
- **D4, solar.** `ASHRAEClearSky` (**recommended**), or our own fitted taus
  held at baseline (more work; later).
- **D5, validation tolerances.** As proposed in V0, or tighter or looser.
- **D6, stations without a usable ISD record.** A site whose station fails
  ASHRAE's completeness rules (at least 8 complete years) either (a) gets no
  anchored values, with raw WRF as a flagged diagnostic only
  (**recommended**), or (b) borrows the nearest qualifying station with a
  documented distance cap.
- **D7, Title 24 columns (decided: add them).** Title 24's design-day
  reference is Reference Appendices JA2, Table 2-3 ("Design Day Data for
  California Cities"). It is drawn from ASHRAE's *Climatic Data for Region X*
  (SPCDX, 1982, with a 1994 supplement). Its columns are:
  - cooling dry bulb at 0.1%, 0.5%, 1% and 2%, with mean coincident wet bulb;
  - design wet bulb at 0.1% and 0.5%;
  - outdoor daily range;
  - winter median of extremes;
  - heating dry bulb at 0.2% and 0.6%.

  The summary table adds these columns, computed by the same method and
  anchoring, under their JA2 names. The "winter median of extremes" is the
  median of the annual minimum dry bulb. JA2's values describe an older
  period than the 1985–2014 baseline, so they are a column definition, not a
  validation target. Check the column set against the edition of the
  Reference Appendices in force before PR 4.

## Risks

- **The ASHRAE algorithm details are paywalled.** Bin widths and
  interpolation may differ from ours by a few tenths of a kelvin. V0 measures
  this; it is the reason for stated tolerances.
- **Sampling.** A 30-year window gives about 1,050 exceedance hours for a
  0.4% value, but they come from a few dozen heat events. A year-block
  bootstrap within each model quantifies this. With one run per model,
  internal variability cannot be separated from model spread, which is one
  more reason the 4-model range is not a likely range.
- **Trend within the window.** A 30-year future window is not stationary;
  the values describe the window centre.
- **Station versus cell.** An airport and a 3 km cell differ, most in
  mountains and along the coast. The change method is insensitive to a
  steady offset but not to a different change signal; V1 reports both.
- **Licensing.** ASHRAE station values are not published in our artefacts
  beyond citation, and ladybug (AGPL) stays out of the runtime dependencies.

## Out of scope

- Extreme-year weather files (for example climakitae's XMY), a natural
  companion for resilience checks; a separate proposal.
- Precipitation and snow design values.
- Fitted clear-sky taus (D4 option b).
- Warming-level design conditions (D2 option b).
