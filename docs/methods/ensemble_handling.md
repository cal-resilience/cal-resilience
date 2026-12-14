# GCM Ensemble Handling — Methods Memo

## Decision status

- **Decided**: 2026-04-22 for v0.1.
- **Decided by**: project lead, pending expert review in Phase B.
- **Methods review scheduled for**: when the first hazard completes
  end-to-end against live Cal-Adapt data (Phase B, see
  `ARCHITECTURE.md` §6).

Canonical decisions below are implemented in code. Percentile sets are
switched in `config/ensemble.yaml` and this memo, with no code change.
Weighting and GCM selection are fixed at decisions 2 and 3: the config
refuses any other value at load rather than accepting a setting the
code would ignore.

**Correction 2026-10-05 (dev#355).** Until this date decision 2 was *not*
implemented, although this section said it was. Every ensemble
percentile, agreement flag and pooled baseline threshold was taken over
all LOCA2 runs (62–70), not one vote per GCM. A GCM with ten runs cast
ten votes. `config/ensemble.yaml: ensemble_weighting` existed but nothing
read it. Statewide runs 008–014 and every assessment before this date
carry per-run weighting. It moved the drought column materially: at
−2.0 end-century, run 016 measured 30 / 36 / 34% low / medium / high per
run against 2.5 / 44 / 53.5% per GCM. The rule is now enforced in one
place, `cal_resilience/hazards/_ensemble.py`. It runs through
`per_member_indicator`, `percentile_threshold` and
`IndicatorResult.from_ensemble`, which every LOCA2 hazard uses.

## Context

California's 5th Climate Change Assessment delivers LOCA2-Hybrid
downscaled projections at 3 km daily resolution for 15 CMIP6 global
climate models (GCMs). Each GCM contributes between one and ten
initial-condition runs. For `tasmax` / `pr` the catalog holds **70
historical runs over 15 GCMs** and **62 ssp3-7.0 runs over 14 GCMs**.
HadGEM3-GC31-LL publishes no ssp3-7.0, so every projection rests on 14
models and every baseline on 15. (An earlier revision said 199 runs; that
counts every scenario, not one variable and one experiment.) The previous code in
`cal_resilience/hazards/_climate_utils.py::reduce_to_point` silently
averaged every non-time dimension, including `simulation`. This hid
GCM disagreement and reported a single number for a quantity the
underlying science treats as a range.

IPCC AR6 WG1 ([IPCC 2021 SPM](https://www.ipcc.ch/report/ar6/wg1/),
Table SPM.1) reports warming projections as a central estimate plus a
"likely range" (17th–83rd percentile). Readers know how to interpret a
bracketed number; collapsing the ensemble to one category puts the
framework's output out of step with every peer document (IPCC AR6, OPC 2024,
climakitae example notebooks). v0.1 therefore propagates the full
ensemble through to the LEED workbook. The four decisions below
specify the convention.

## The four decisions

### 1. Percentiles: 17th, 50th, 83rd primary + 5th, 95th overlay

**Decision**: report p17, p50 (median), and p83 on every climate-
driven indicator as the primary ensemble bracket; also compute and
expose p5 and p95 as a complementary "very likely range" overlay
available for users who need the wider tail.

**Rationale (primary 17/50/83)**: matches the IPCC AR6 WG1 "likely
range" convention, which California's 2018 sea-level guidance also used
(its "likely range" was 17–83%). Shared convention means a reader who has
seen either document reads ours without retraining. (Corrected 2026-12-03:
this paragraph said OPC 2024 publishes Intermediate-High at p83. The 2024
guidance replaced probabilistic ranges with five named scenarios, so its
Intermediate-High is not a percentile.)

**Rationale (overlay 5/95)**: matches the IPCC AR6 WG1 "very likely
range" convention used by reviewers and risk underwriters who need a
wider tail than the headline likely range. Adding p5 and p95 as a
parallel overlay (rather than replacing 17/83) preserves the framework's
headline alignment with IPCC + OPC convention while giving consumers
who need IPCC's wider tail an exact match without forking the
methodology. The overlay is always computed and written: it appears in
the workbook's Ensemble Brackets sheet (`overlay_range`) and in the
machine-readable outputs (CSV, GeoJSON, the IndicatorResult Python
object), but never on the official LEED template sheet, which shows the
median category with the 17/83 likely range.

**Why both, not one**: external reviewers (proposal 0004) have
asked for both conventions in different contexts. IPCC's
"very likely" is the conservative-risk anchor; OPC + AR6 "likely" is
the planning anchor. Surfacing both at the same indicator-level
makes cal-resilience's output legible to both audiences without
forcing the consumer to choose a methodology before reading.

**Caveat on tail thickness**: 14–15 GCMs under per-GCM equal weighting
(decision 2 below) is already thin at p17/p83; p5/p95 sits in the
extrapolated tail and should be interpreted with corresponding caution.
The overlay reports the empirical 5th / 95th percentile of the
15-GCM ensemble directly — no parametric tail-fitting — which
intentionally inherits the thin-tail limitation rather than smoothing
it away. Reviewers using the overlay are expected to read the
limitation alongside the value.

**Alternatives considered**

- p10 / p50 / p90 for a moderate-tail compromise. Rejected as a
  middle position that aligns with neither IPCC convention used in
  practice; the two AR6 brackets (17/83 and 5/95) are the established
  conventions and they're the two cal-resilience surfaces.
- 5/50/95 alone, dropping 17/83. Rejected because it severs the
  framework's alignment with AR6's "likely range" headline. The dual-overlay
  approach gives that audience their wider tail without losing the
  audience whose planning conventions key off 17/83.

### 2. Ensemble weighting: equal per GCM

**Decision**: equal weight per GCM. Where a GCM contributes multiple
initial-condition runs, use `r1i1p1f1` when available, otherwise the
median across that GCM's runs. One representative sample per model.

**Rationale**: equal-per-run over-weights GCMs with many CMIP6
initial-condition variants. Those variants capture internal
variability, not structural model disagreement; a sampling scheme that
treats them as independent votes conflates the two. This matches
Pierce et al. (2023) and most California downscaling practice; IPCC
AR6 calls it "one-model-one-vote."

**Alternatives considered**

- Equal weight per run (all 62–70 LOCA2 runs per variable treated identically).
  Viable for rare-event frequency statistics where the extra sample
  count is genuinely informative; expert review should flag any
  indicator where this applies.
- Climate-sensitivity weighting. Weights each GCM by its equilibrium
  climate sensitivity to match IPCC AR6's "assessed warming"
  convention. Rejected for v0.1 because it is non-trivial at the
  indicator level — we would be inventing a method rather than
  adopting a published one.

### 3. GCM selection: all 15 LOCA2-Hybrid GCMs

**Decision**: include all 15 LOCA2-Hybrid GCMs in the v0.1 ensemble.

**Rationale**: the hot-model question is actively debated. Hausfather
et al. 2022 ([Nature
article](https://www.nature.com/articles/d41586-022-01192-2))
recommends down-weighting or excluding GCMs with climate sensitivity
above the IPCC-assessed likely range (roughly ECS > 4.0 K). Planning
applications have a legitimate case for including these models,
because they represent physically plausible futures consistent with
some paleoclimate evidence. The v0.1 decision is to include all 15
and hand the hot-model exclusion question to the Phase B external methods
review.

**Alternatives considered**

- Exclude the highest-sensitivity GCMs (e.g. CanESM5, UKESM1,
  HadGEM3-GC31-LL, IPSL-CM6A-LR above a cutoff). Would narrow the
  ensemble range and reduce `contested` cells in the workbook. The
  Phase B review deliverable in `ARCHITECTURE.md` §6 will produce a
  recommendation with a specific list.
- Hausfather-style sensitivity weighting rather than a hard cut.
  Smoother, but requires re-deriving per-GCM weights that the IPCC
  publishes at the global-mean level, not the California-indicator
  level.

**A variable-availability limit on this decision — noted 2026-09-05.**
Decision 3 is satisfiable only for indicators built from variables the whole
ensemble publishes. LOCA2 daily does not publish every variable for every model:

| variables | models |
|---|---|
| `pr`, `tasmin`, `tasmax` | 15 |
| `rsds` | 14 |
| `hursmin`, `hursmax` | 13 |
| `wspeed` | 11 |
| all seven, intersected | **9** |

"All 15" is the historical count. Under SSP3-7.0 the ensemble is **14**:
HadGEM3-GC31-LL publishes no ssp370 run for any variable. Every projection
therefore rests on 14 models and every baseline on 15.

The first indicator found to hit the limit was the Penman-Monteith drought
companion ([`drought_spei.md`](drought_spei.md)), which needs all seven and is
therefore computable for 9 models. It is **reported and not scored**.

**Amended 2026-10-05: scoring on a disclosed reduced ensemble (dev#355).** An
earlier revision said every scored indicator draws only on the 15-model
variables, and that an indicator unable to meet decision 3 "may not be
scored without amending this decision". The first half was false: two scored
indicators already rested on fewer models. This is the amendment.

An indicator may be **scored** on fewer than the full ensemble only if all
three hold:

1. **The physics needs it.** The indicator requires a variable that not every
   model publishes.
2. **There is no all-model alternative** for the same hazard question.
3. **It is disclosed.** Provenance carries `reduced_ensemble: true`, the
   limiting variable and a note naming the missing models. The count, with a
   "(reduced: ...)" marker, appears in every output a reader uses: the
   `ensemble_gcms` column of the summary CSV and the workbook, and the
   GeoJSON's flat `ensemble_gcms_<hazard>` / `reduced_ensemble_<hazard>` keys.
   It is on the map itself, not left in a side file.

Otherwise the indicator is reported and not scored.

| indicator | models (baseline / SSP3-7.0) | limiting variable | status |
|---|---|---|---|
| everything on `pr` / `tasmin` / `tasmax` | 15 / 14 | — | scored |
| `high_wind` `annual_max_daily_wind` | 11 / 10 | `wspeed` | **scored, disclosed** — no all-model wind variable exists |
| wildfire `compound_fire_weather_days` | 9 / 8 | `wspeed`, `hursmin` | **scored, disclosed** — compound triggering is a methodological commitment (`wildfire_methodology.md`) with no all-model form |
| drought `spei_pm_drought_fraction_12mo` | 9 / 8 | all four PM extras | **reported, not scored** — Hargreaves SPEI is the all-model alternative (fails condition 2; see `drought_spei.md`, the M1 decision) |

**A likely direction for the wildfire bias.** The six models the compound
indicator loses include four with high climate sensitivity (CESM2-LENS,
IPSL-CM6A-LR, KACE-1-0-G, TaiESM1), against two lower-sensitivity models
(FGOALS-g3, MIROC6). The remaining eight are therefore likely somewhat less
sensitive than the full set, and the compound projection likely *understates*
future fire weather. This is stated in the indicator's provenance note.
Quantifying it needs a side-by-side on the shared models, which is not done
here.

Percentiles drawn from different model counts are not comparable
member-for-member. Disclosure is what keeps a workbook that mixes them honest:
the reduction is never hidden.

### 4. Output rendering on the LEED workbook

**Decision**:

- **Headline column**: the native LEED `current`, `service_life`, and
  `risk` columns carry the **median** (p50) category so the workbook
  satisfies LEED v5 at face value.
- **Ensemble Range column** per hazard: renders `[p17_cat, p50_cat,
  p83_cat]`, for example `[medium, high, high]`.
- **Ensemble Agreement column** per hazard: `robust` (all three
  percentiles in the same category), `likely` (p17–p83 span one
  category), or `contested` (span two or more).
  *Correction (2026-12-03):* through statewide-run-018 the code applied a
  different rule, the share of GCMs whose own category matched the median's
  (≥ 0.80 robust, ≥ 0.50 likely), so a range of `[low, medium, high]` could
  read `likely`. The code now applies the rule above, which always agrees
  with the Ensemble Range column; wildfire's flag is taken from its combined
  category, not from compound fire weather alone.
- **Portfolio Summary sheet** surfaces two counts per hazard:
  "High (robust + likely)" and "High (any member)". The second counts
  facilities whose p17, p50 or p83 category is `high`, not facilities
  where any single GCM reaches `high`.
- **The number behind the category (added 2026-10-08).** Every category
  travels with the quantity behind it and the bands that classified it.
  - **Nomenclature.** The **governing** indicator is the one that set a
    hazard's service-life category: the engineering sense of "the case that
    controls". For a hazard that takes the worst of several indicators, it is
    the worst one. Every indicator carries a **role**:
    - `governing`: set the category. In a tie, it is the first in output
      order, and it is the one the map shows;
    - `co-governing`: also reaches the hazard's category. The hazard would hold
      its category through it alone. Ties are common: on statewide-run-016,
      162,180 co-governing rows against 274,177 governing, and at 13,494
      facilities all five heat indicators reach `high`. Ties are named, not
      broken by comparing how far each indicator sits past its band, because
      that would compare different units;
    - `contributing`: scored, but below the hazard's category;
    - `reported (not scored)`: context only, never classified (drought SPI /
      Penman-Monteith companions, water-supply diagnostics,
      `annual_mean_max_temp`).
  - **Governing fields, per (facility, hazard):**
    - `governing_metric`;
    - `governing_also` (the co-governing indicators, comma-separated, or `—`);
    - `governing_value` (ensemble median);
    - `governing_likely_range` (p17 to p83);
    - `governing_units`;
    - `governing_bands` (e.g. `low < 15 <= medium < 30 <= high`);
    - `governing_current_value`.

    They appear in the summary CSV, the workbook (Ensemble Brackets and
    per-facility sheets), and the GeoJSON as flat keys
    `governing_<field>_<hazard>`, e.g. `governing_value_extreme_heat`. Where no
    single indicator reproduces the category, they read `—` rather than show a
    number that did not set it.
  - **Every indicator.** The hazard-metrics CSV has one row per (facility,
    hazard, indicator) at the service-life horizon: role, the category that
    indicator alone gives, value, likely range, units, bands, and current value.
    The workbook adds an **Indicator Bands** legend sheet and, for small
    portfolios, the same table on each facility sheet. The GeoJSON carries the
    governing metric only, about 150 MB statewide. The per-indicator detail is
    one join on `bldg_id` away, which keeps the map loadable.
  - **Validation.** On statewide-run-015 the governing indicator reproduces the
    published category on all 274,161 scored rows (`scoring/metric.py`).

**Rationale**: native LEED columns stay intact so the workbook remains
a valid LEED v5 deliverable. The two Arup-extended columns can be
hidden for a strict-LEED export. Readers scanning at sponsor-glance
see one category; methods reviewers scanning at depth see the
ensemble range. The two portfolio counts reflect a realistic decision-
maker question — "how many facilities are unambiguously at high risk,
and how many could plausibly be?"

**Alternatives considered**

- Twin workbooks: median workbook primary, p83 workbook supplementary.
  Viable (see `ARCHITECTURE.md` "Communicating uncertainty in a
  categorical output" Option A) and we retain it as a fallback if a
  LEED-strict compliance audit forbids extra columns.
  Rejected as primary because reviewers need inline agreement rather
  than cross-file comparison.
- Narrative-only uncertainty: summarise ensemble agreement in the
  priority-hazard narrative cells LEED already provides. Rejected as
  primary because it buries a quantitative signal in prose.

## Horizons (decided 2026-12-04)

A run assesses the three horizons in `config/scenarios.yaml`: **1961–1990**
(baseline, the "current" column), **2031–2060** (mid-century) and **2070–2099**
(end-century, the "service life" column). Every hazard has always computed its
indicators at all three. Through statewide-run-019 only the first and last were
turned into categories; the mid-century values were published in the
indicators file without one.

Since statewide-run-020 mid-century is scored like the other two:

- **Same bands.** A band belongs to an indicator, not to a horizon. Each is set
  against the 1961–1990 climate (heat 15 / 30 days, drought 0.13 / 0.27,
  compound fire weather 22 / 45 days: 2x / 4x the baseline) or is an absolute
  threshold, so a value means the same thing at any horizon.
- **Same ensemble rules.** The category is the median's; the likely range
  is the p17 / p83 categories, the overlay the p5 / p95 ones; the agreement flag
  is the span of the likely range (decision 4); the governing metric is the
  indicator that set the mid-century category, which need not be the one that
  sets the 2070–2099 category.
- **Deterministic overlays** (flood zone, ground shaking, landslide, tsunami,
  the fire hazard zone and near-field fuel when compound fire weather is
  unavailable) carry their one category to every horizon, as they already did to
  2070–2099.
- **Sea-level rise** reads the OPC 2024 High value for 2050 at mid-century and
  for 2100 at end-century (`sea_level_rise.md`).

**Outputs.** The summary CSV gains `mid_century`, `mid_century_range`,
`mid_century_agreement`, `mid_century_governing_metric`,
`mid_century_governing_value` and `mid_century_governing_likely_range`,
appended after the existing columns. The GeoJSON gains a flat
`mid_century_<hazard>` beside `risk_<hazard>`. The LEED workbook keeps the
template's two columns (`current`, `service_life`), and the hazard-metrics CSV
stays at the service-life horizon. A run that does not assess mid-century writes
`NA` / `—`, never a category carried over from another horizon.

## Worked example

Days above local Extreme Heat Threshold per year at a downtown
Sacramento site (38.58°N, -121.49°W), 2070–2099 horizon, SSP3-7.0.
Current bands (`extreme_heat_thresholds.md`): medium ≥ 15, high ≥ 30.

**Synthetic demonstration.** The GCM names are the 14 LOCA2-Hybrid
models with SSP3-7.0 (HadGEM3-GC31-LL has none); the numbers are
illustrative, not Cal-Adapt output.

| GCM | Days above EHT / yr |
|---|---|
| ACCESS-CM2 | 38 |
| CESM2-LENS | 42 |
| CNRM-ESM2-1 | 35 |
| EC-Earth3 | 41 |
| EC-Earth3-Veg | 44 |
| FGOALS-g3 | 28 |
| GFDL-ESM4 | 31 |
| INM-CM5-0 | 26 |
| IPSL-CM6A-LR | 52 |
| KACE-1-0-G | 61 |
| MIROC6 | 33 |
| MPI-ESM1-2-HR | 37 |
| MRI-ESM2-0 | 36 |
| TaiESM1 | 24 |

Summary statistics (14 GCMs, one vote each; no model average is
reported, by design):

| Statistic | Value | Category |
|---|---|---|
| p17 | 28.6 | medium |
| Median (p50) | 36.5 | high |
| p83 | 43.6 | high |
| Range | 24 – 61 | medium → high |

**Agreement**: p17 lands in `medium`, p50 and p83 in `high`. The span
covers two adjacent categories, so under decision 1 this cell is
`likely` at `high`. If p17, p50 and p83 all landed in `high` it would be
`robust`; a Sierra-foothill site at the same horizon returning p17 =
low, p50 = medium, p83 = high would be `contested`, a cell the reader
should know about.

### Reproducing this table

The table above is illustrative. The tests that exercise the same
machinery on a synthetic ensemble are
``tests.test_hazard_extreme_heat.TestExtremeHeatHazard.test_ensemble_fields_populated``:

```bash
pytest tests/test_hazard_extreme_heat.py::TestExtremeHeatHazard::test_ensemble_fields_populated -v
```

The tight-ensemble and disagreement cases are
``test_robust_agreement_for_tight_ensemble`` and
``test_disagreement_when_members_straddle_categories``. Replace the
mock with a real ``CalAdaptSource`` fetch to regenerate against
LOCA2-Hybrid once Phase B is underway.

## Dataflow

```mermaid
flowchart LR
  A[direct S3 Zarr fetch<br/>(time × simulation × y × x)] --> B[reduce_to_point<br/>(time × simulation)]
  B --> C[per-GCM indicator<br/>(one value per GCM)]
  C --> D[percentile_threshold<br/>p17 / p50 / p83]
  D --> E[classify each percentile<br/>into low/medium/high]
  E --> F[agreement<br/>robust / likely / contested]
  F --> G[IndicatorResult<br/>.ensemble dict]
  G --> H[HazardResult<br/>.ensemble_agreement]
  H --> I[LEED v5 scorer]
  I --> J[Excel workbook<br/>headline + bracket + agreement]
```

Plain text: climakitae → reduce spatial dims → keep simulation dim →
one indicator value per GCM → p17/p50/p83 → classify each percentile →
agreement flag → IndicatorResult.ensemble → HazardResult → LEED
scorer → Excel workbook with three columns.

## Implementation consequences

These changes land in code during Part 3 of the pivot:

- `IndicatorResult` gains an `ensemble` field holding per-GCM values,
  the three percentiles, the three categories, and the agreement flag.
- `HazardResult` gains `ensemble_agreement` per horizon plus per-
  percentile category scores (`current_score_p17`, `_p50`, `_p83`
  and the service-life equivalents). Legacy `current_score` and
  `service_life_score` become aliases for the `_p50` versions.
- `reduce_to_point` in `hazards/_climate_utils.py` stops averaging
  over `simulation` by default; a new helper `per_member_indicator`
  preserves the dimension.
- `scoring/leed_v5.py` routes the median through the existing column
  path and surfaces the bracket and agreement as two additional
  columns.
- `scoring/excel_writer.py` extends the per-facility sheet and the
  Portfolio Summary with the new columns.
- `config/ensemble.yaml` records percentile choices, GCM inclusion and
  the weighting rule. The agreement rule (decision 1) is in code: the
  loader refuses an `agreement_thresholds` key, and only equal-per-GCM
  weighting is accepted.

Existing hazard code (`extreme_heat.py` and the other hazard modules) is touched
only to pass the preserved `simulation` dimension through — no
scientific logic changes.

## Open questions for expert review

The v0.1 decisions above are implemented, but each remains amendable
during Phase B. The primary amendable decision is the hot-model
subset (Q3 alternative); the others are secondary.

1. **Hot-model subset (primary).** Should v0.1 exclude high-
   sensitivity GCMs? If so, which list and under what cutoff?
   This is the decision most likely to move under expert review.
2. **Climate-sensitivity weighting.** Replace equal-per-GCM with ECS-
   weighted aggregation to match IPCC AR6 "assessed warming"?
3. **WRF hourly ensemble (8 GCMs × 1 run).** Apply the same
   p17/p50/p83 rule at 8 samples, or adopt a different convention
   for the thinner ensemble?
4. **Agreement-flag rule.** Settled 2026-12-03 as the span of the
   p17/p50/p83 categories (above). A rule on the share of GCMs in the
   median's category was the code's until then; it is not used.
5. **SSP5-8.5 tail-risk runs.** Same convention as SSP3-7.0, or flag
   separately so the reader sees the tail risk is a sensitivity
   rather than a headline?
6. **Threshold-boundary cells.** A member landing within 5% of a
   threshold boundary (e.g. 29 days against the 30-day `high` band)
   could tip a cell. Round outward, keep the raw category, or surface
   a "near-boundary" flag?

Percentile choices and GCM inclusion are changes in
`config/ensemble.yaml`; ECS weighting (2) and the agreement rule (4)
are code changes, because the loader refuses anything other than
equal-per-GCM weighting and the span rule.
