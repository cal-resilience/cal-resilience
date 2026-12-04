# Heating and cooling degree days

How `cal-resilience` computes Heating Degree Days (HDD) and Cooling
Degree Days (CDD), why it computes them in-framework rather than
pulling pre-computed values, the base-temperature choice for the
LEED workbook hazards, and the new Tier 2 / Class 2 capability that
exposes user-configurable base temperatures.

## What HDD and CDD are

Degree days are a building-energy convention for summarising how
hot or cold a place is over a year. They proxy heating and cooling
demand at a fixed indoor setpoint (the *base temperature*):

* **CDD (Cooling Degree Days)** at base `T_b` — for each day, count
  how many degrees the outdoor mean temperature exceeded `T_b`. Sum
  across the year. Days when the outdoor mean is below `T_b`
  contribute zero. ASHRAE convention: base 65 °F.
* **HDD (Heating Degree Days)** at base `T_b` — symmetric: how many
  degrees the outdoor mean fell *below* `T_b`. Sum across the year.
  ASHRAE convention: base 65 °F.

Mathematically:

```
CDD_year(T_b) = Σ_day  max(0,  T_mean_day - T_b)
HDD_year(T_b) = Σ_day  max(0,  T_b - T_mean_day)
```

`T_mean_day` is the daily mean temperature, conventionally
`(T_max + T_min) / 2`. cal-resilience uses Cal-Adapt LOCA2-Hybrid
`tasmax` and `tasmin` (daily, statistically downscaled, 3 km, 15
bias-adjusted GCMs) and computes the daily mean per GCM before
summing.

## Why compute in-framework rather than fetch pre-computed values

A reasonable instinct is to pull HDD and CDD from Cal-Adapt directly
rather than computing them from `tasmax` / `tasmin`. The 2026-04-28
reconnaissance ([recon notebook][recon-nb]) checked whether that's
available:

| Source | Pre-computed HDD / CDD? |
|---|---|
| climakitae 1.5.2 LOCA2-Hybrid catalog (10 vars) | **No** |
| climakitae 1.5.2 WRF dynamical catalog (57 vars) | **No** |
| Cal-Adapt 5th Assessment web tools | **No** |
| Cal-Adapt 4th Assessment legacy API | Yes, but CMIP5 / RCP / 32-GCM-mean — *methodologically misaligned* with cal-resilience's CMIP6 / SSP / 17-50-83 percentile bracket |

So the framework computes HDD and CDD from the same `tasmax` /
`tasmin` time series the rest of the hazard library already pulls.
The 4th-Assessment legacy values exist but using them would silently
mix model generations. Computing in-framework keeps HDD and CDD in
the same per-GCM ensemble vocabulary as the framework's other
Pattern A indicators (per `docs/methods/ensemble_handling.md`):
17 / 50 / 83 percentile across the LOCA2-Hybrid 15-GCM ensemble.

## Base temperature: 65 °F for the Class 1 LEED workbook

The Class 1 LEED workbook hazards (`extreme_heat::cdd_65f`,
`extreme_cold::hdd_65f`) use **base 65 °F**. The reasoning:

* **ASHRAE convention.** 65 °F is the standard ASHRAE base for
  building-load degree days. Energy modelers, HVAC engineers, and
  utility-data users expect 65 °F by default.
* **California state-agency planning convention.** The CDCR 2023
  and DSH 2024–25 Sustainability Roadmaps both report HDD / CDD
  base 65 °F at portfolio horizons (1961–1990 baseline, 2031–2060
  mid-century, 2070–2099 end-century). Matching that base lets
  cal-resilience output sit alongside CDCR / DSH cells without
  re-derivation.
* **Title 24 alignment.** California Title 24 building energy
  standards reference 65 °F as the default base for typical-load
  studies.

The 65 °F default is a Class 1 portfolio-screening choice, not a
universal recommendation. A specific facility may have a cooling
setpoint at 72 °F and a heating setpoint at 68 °F, which would
yield meaningfully different per-facility CDD / HDD values. That
finer-grained analysis is what the Tier 2 capability supports
(below).

## Implementation reference

The Class 1 helpers live in `cal_resilience.hazards._climate_utils`:

```python
def annual_cdd(da_f: xr.DataArray, base_f: float = 65.0) -> xr.DataArray:
    """Annual CDD given daily mean temperature in °F."""
    excess = (da_f - base_f).clip(min=0.0)
    return excess.groupby("time.year").sum("time", min_count=1)

def annual_hdd(da_f: xr.DataArray, base_f: float = 65.0) -> xr.DataArray:
    """Annual HDD, mirror of annual_cdd."""
    deficit = (base_f - da_f).clip(min=0.0)
    return deficit.groupby("time.year").sum("time", min_count=1)
```

(`min_count=1` keeps a year with no data as missing, not as zero
degree days.)

They are called from the shared kernels in
`cal_resilience.hazards._kernels` (`heat_per_run` for
`extreme_heat::cdd_65f`, `cold_per_run` for `extreme_cold::hdd_65f`),
on the per-run daily mean `(tasmin + tasmax) / 2` in Fahrenheit. The
daily minimum and maximum must be on the same days and runs; the
heat kernel refuses them otherwise. Each run's annual totals are
averaged over the horizon, and the per-run values are then
summarised across the ensemble with the framework's standard
bracket. Each `cdd_65f` and `hdd_65f` result records
`variable: tmean=(tasmin+tasmax)/2` in its provenance.

## Correction (2026-12-03): cooling degree days through statewide-run-018

This memo has always defined both indicators on the daily mean. The
code followed it for `hdd_65f` only. From the first implementation
through **statewide-run-018**, `extreme_heat::cdd_65f` was counted on
the daily **maximum**:

```
as computed through run 018:   Σ_day  max(0,  T_max_day  - 65)
as defined above, and now:     Σ_day  max(0,  T_mean_day - 65)
```

`extreme_cold::hdd_65f` and the Tier 2 command were not affected.

**Size.** Both bases were computed for the 5,166 run-018 buildings
(183 LOCA2 cells, 54 counties) whose daily maximum and minimum were
at hand for all three horizons. The daily-maximum computation
reproduced run 018's `cdd_65f` for every one of them.
Building medians, ensemble median (p50):

| horizon | daily maximum (run 018) | daily mean (corrected) | median ratio |
|---|---|---|---|
| baseline 1961–1990 | 3,862 | 839 | 0.27 |
| mid-century 2031–2060 | 4,938 | 1,488 | 0.34 |
| end-century 2070–2099 | 5,852 | 2,078 | 0.38 |

The corrected values sit where conventional cooling degree days do:
in the sample the baseline median is about 80 in San Francisco,
1,400 in Sacramento, 2,200 in Fresno and 4,000 in Imperial County.
The sample is a fifth of the portfolio and is not drawn to represent
it; the statewide figures come from the next statewide run.

**Effect on the heat category.** `cdd_65f` is a scored indicator, and
the heat category is the worst of its indicators. In run 018, 6,978
of 26,285 buildings (26.5%) carry a current-horizon heat category
that only `cdd_65f` holds up; at service life, 818 (3.1%). Those
categories were set by the inflated values.

**Bands.** The bands were 1500 / 3000 until 2026-05-18, when they were
raised to 2500 / 4500 because 1500 / 3000 put 92% of facilities
`high`. That was a symptom of the daily-maximum basis, not a property
of the bands. On the corrected values (same sample, `cdd_65f` alone,
low / medium / high):

| bands | baseline | end-century |
|---|---|---|
| 2500 / 4500 | 99.4% / 0.6% / 0.0% | 60% / 39% / 0.5% |
| 2000 / 3500 | 96% / 3% / 0.5% | 47% / 49% / 4% |
| **1500 / 3000** | **79% / 20% / 0.5%** | **28% / 53% / 19%** |
| 1000 / 2000 | 51% / 45% / 4% | 22% / 25% / 53% |

The bands return to **1500 / 3000**. They are a screening convention,
as every band in `config/thresholds.yaml` is. The choice moves few
categories: with any of the first three rows the service-life heat
category of every building in the sample is the same, because another
heat indicator already sets it, and at the current horizon 1500 / 3000
makes `cdd_65f` the only indicator holding the category for 137 of
the 5,166.

**What carries the defect.** Every statewide run through
statewide-run-018: the `cdd_65f` values, and the extreme-heat
categories and governing metrics that `cdd_65f` set. The first
corrected run is the statewide run that follows this change. No other
hazard reads `cdd_65f`.

## Configurable base temperatures (Tier 2 / Class 2)

cal-resilience supports computing HDD and CDD at user-configurable
base temperatures via the **Tier 2 framework** for Class 2
facility-level resilience analysis. This is methodologically
separate from the Class 1 LEED workbook hazards above, which
continue to use base 65 °F.

The Tier 2 capability is in
[`cal_resilience.tier2.energy_indicators`](../../cal_resilience/tier2/energy_indicators.py)
and supports:

* Energy modelers computing degree days at building-specific
  setpoints (e.g., 72 °F cooling setpoint → CDD at base 72 °F).
* Multi-base sensitivity analysis (how does projected CDD change
  across a range of base temperatures?).
* Comparison against published TMY3 reference values at non-65 °F
  bases.
* Building-type-specific analysis (a hospital may want base 70 °F
  for cooling-setpoint study; a server room may want base 60 °F).
* **Monthly aggregation alongside annual** for shoulder-season
  analysis, peak-month identification, and seasonal cooling /
  heating load characterisation. Aligns with TMY3 monthly
  reference summaries.

### Monthly vs annual aggregation

The Tier 2 capability supports both **monthly** and **annual**
aggregation:

* **Monthly** (12 values per year per indicator) is the standard
  for energy-modeling applications. Aligns with TMY3 reference
  monthly summaries; lets a building energy modeler line up
  cal-resilience output against the TMY3 month-by-month load
  estimate already in their workflow.
* **Annual** (1 value per year per indicator) is the standard for
  cumulative-load analysis and portfolio screening. Equivalent in
  shape to the Class 1 LEED workbook indicators.

By default, the CLI command produces both. Pass
`--aggregation monthly` or `--aggregation annual` to narrow the
output. The two-totals identity holds at the per-GCM level:
`monthly.sum("month") == annual` for every (year, simulation),
so the long-format CSV's median monthly values across a year
need not sum to its median annual — that depends on whether the
per-GCM ranking is co-monotonic across months.

### CLI command

```bash
cal-resilience tier2 compute-degree-days \
    --bldg-id <facility_id> \
    --base-min 40 \
    --base-max 80 \
    --base-step 1 \
    --indicator-type both \
    --aggregation both \
    --horizons baseline,mid_century,end_century
```

Output is a per-facility CSV at
`data/processed/tier2/{bldg_id}_degree_days.csv` in long format:

| indicator | aggregation | horizon | year | month | percentile | value |
|---|---|---|---|---|---|---|
| cdd_65f | monthly | baseline | 1990 | 7 | 50 | 250.0 |
| cdd_65f | monthly | baseline | 1990 | 8 | 50 | 220.0 |
| cdd_65f | annual | baseline | 1990 |  | 50 | 1850.0 |
| cdd_65f | annual | baseline | 1990 |  | 17 | 1810.0 |
| cdd_65f | annual | baseline | 1990 |  | 83 | 1890.0 |
| ... | | | | | | |

* `aggregation` is `"monthly"` or `"annual"`.
* `month` is `1`–`12` for monthly rows and `pd.NA` (empty string in
  CSV) for annual rows.
* `percentile` is the framework's 17 / 50 / 83 ensemble bracket.

This format integrates well with TMY3 monthly comparisons (filter
to `aggregation == "monthly"` and join on `month`) and with
annual roll-ups (filter to `aggregation == "annual"`).

The **Class 1 LEED workbook hazards remain annual-only**
(`extreme_heat::cdd_65f`, `extreme_cold::hdd_65f`). Monthly
aggregation is exclusive to the Class 2 Tier 2 capability for
facility-level energy modeling.

### Performance note

41 bases × 15 GCMs × 30-year horizon × 13 (12 monthly + 1 annual)
buckets = ~8 000 quantile-reductions per facility per horizon —
seconds to a minute once `tasmax` / `tasmin` are cached locally.
For full-portfolio analysis at this resolution, the Class 1
default (annual base 65 °F) remains appropriate; the configurable
bases are for analytical work on specific facilities or small
subsets.

## Future enhancements

* **Validation cross-check against Cal-Adapt 4th-Assessment values.**
  A `@pytest.mark.slow` test that fetches the legacy
  `hdd_year_ens32avg_*` / `cdd_year_ens32avg_*` series for a few
  representative California cells and asserts the cal-resilience
  50th-percentile output is within ~10–20 % of the 32-GCM mean
  over a matched horizon. The tolerance has to absorb the CMIP5
  vs CMIP6 + RCP vs SSP gap, but the comparison is still a useful
  sanity check.
* **Pre-computed HDD / CDD when Cal-Adapt 5th Assessment publishes
  them.** climakitae's catalog will likely add derived energy
  variables in a future release; when it does, this doc and the
  Class 1 helpers can switch to the upstream values.

## References

* Hekkenberg, M., Benders, R.M.J., Moll, H.C., Schoot Uiterkamp,
  A.J.M. (2009). *Indications for a changing electricity demand
  pattern: The temperature dependence of electricity demand in the
  Netherlands*. Energy Policy 37(4), 1542-1551 — degree-day
  methodology in climate-scenario contexts.
* ASHRAE *Handbook — Fundamentals* (most recent edition), Chapter
  on degree-day methodology. Authoritative base-65 °F convention.
* California Department of Corrections and Rehabilitation (2023).
  *Sustainability Roadmap*. Reports HDD / CDD at base 65 °F across
  the framework's planning horizons.
* California Department of State Hospitals (2024–25).
  *Sustainability Roadmap*. Same convention.
* `docs/methods/ensemble_handling.md` — the framework's ensemble
  convention (LOCA2-Hybrid 15 GCMs, 17 / 50 / 83 percentiles).

[recon-nb]: ../../notebooks/16_caladapt_hddcdd_reconnaissance.ipynb
