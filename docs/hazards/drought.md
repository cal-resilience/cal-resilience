# Drought — domain background

This is the climate-science companion to
[`cal_resilience/hazards/drought.py`](../../cal_resilience/hazards/drought.py)
and the
[walkthrough notebook](../../notebooks/07_drought_walkthrough.ipynb).
The methodology memo at
[`docs/methods/drought_spei.md`](../methods/drought_spei.md) covers
SPEI, Hargreaves PET, and the calibration choices in detail; this
document covers the operational meaning of the hazard's output for
a building portfolio.

## What drought means for buildings

For a courthouse, a hospital, or any institutional building,
drought is **rarely a direct structural hazard** — buildings do
not collapse from too little rain. The exposure pathway is
operational, and it acts through several distinct mechanisms:

* **Cooling-tower makeup water.** Large institutional HVAC plants
  use evaporative cooling towers; in extended drought, water
  agencies routinely mandate makeup-water restrictions or full
  curtailment. A facility with redundant air-cooled chillers can
  weather this; one fully reliant on evaporative cooling cannot.
* **Landscape and grounds irrigation.** Mandatory cutbacks under
  state Drought Emergency proclamations limit non-essential
  outdoor water use first. Not life-safety, but operationally
  visible (brown lawns, dead trees, eventual loss of stormwater-
  shading benefits from canopy).
* **Fire-season risk amplification.** Drought is the multi-month
  upstream of wildfire-season fuel-moisture. Cal Resilience scores
  drought separately from wildfire so this amplification surfaces
  in the workbook even though the wildfire FHSZ map itself is
  geographic.
* **Embedded operational risk for water-dependent tenants.** Some
  buildings host court-ordered water-rights hearings, water-
  agency offices, or detained populations whose water needs are
  inelastic. Their tenants' service capacity declines under
  drought even if the building itself functions normally.

## What the indicator reports

Single indicator: `spei_drought_fraction_12mo` — the fraction of
months in the horizon period during which 12-month SPEI is below
-1.5 (McKee "severe" drought). Higher fraction = more time in
drought = worse exposure.

Three categorical bands (see
[`config/thresholds.yaml::drought`](../../config/thresholds.yaml)):

| Band | Fraction of horizon months in drought |
|---|---|
| low | < 13% |
| medium | 13-27% |
| high | ≥ 27% |

A standard normal index puts 6.7% of baseline (1961-1990) months
below -1.5. The fitted index measures a little less: across all 43,002
land cells the ensemble median baseline is 6.0% (10th-90th percentile
5.4-6.6%). Either way every building is `low` at baseline by
construction. The bands are twice and four times the 6.7% rate (the rule the extreme-heat
bands use): `medium` and `high` flag horizons that spend markedly more
time in severe drought than the baseline. They are screening
conventions; see
[`docs/methods/drought_spei.md`](../methods/drought_spei.md).

## What the framework's output means for a planner

A facility that scores `low` on drought today and `high` at end-
century is one whose **future water-supply environment is
shifting toward chronic drought** — the climate trend, not a
single dry year. The recommended Class 2 follow-up examines:

* The facility's HVAC water dependency. Does it use evaporative
  cooling? What's the makeup-water budget?
* The serving water agency's drought-response plan. Does it have
  Tier 3 / Tier 4 cutbacks defined?
* Whether resilience interventions (greywater capture, dual-
  tower air-cooled backup, native landscape conversion) are
  capital-planned or reactive.

A facility that scores `low` everywhere across the horizon series
is one whose climate-supply environment looks broadly stable —
still subject to single-year variability but not on a worsening
trend. Limited Class 2 follow-up needed.

## What the indicator does *not* capture

* **Snowpack-driven hydrology.** Sierra facilities are
  groundwater + snowmelt-dependent; SPEI's water-balance
  formulation does not model snowpack. Sierra results may
  underestimate drought stress.
* **Multi-year drought intensity.** The 12-month aggregation
  smooths over the worst single-year extremes; California's 2012-
  2016 drought and 2020-2022 sequence both produced multi-year
  effects that a 24-month SPEI would catch better.
* **Groundwater drawdown.** Long-term aquifer depletion (Central
  Valley, Salinas Valley) is not modeled; the indicator is
  climatic, not hydrologic.
* **Within-month patterns.** A month with one big storm and
  three dry weeks shows the same total as four wet weeks.

For the snowpack and multi-year-drought concerns, the v0.2
enhancement plan (see the methods memo's "v0.2 enhancements"
section) is to report SPEI at multiple scales (3, 12, 24 months)
and to chain a simple snow-balance correction for Sierra
facilities. Both are deferred to v0.2.

## How this maps to LEED v5

LEED v5 lists drought as one of the 16 climate-resilience
hazards. The framework populates the four Class 1 columns
(Current, Service Life, Exposure, Risk) from the SPEI fraction
indicator; columns 5-7 (Sensitivity, Adaptive Capacity, Potential
Impact) emit the v0.1 placeholder until Tier 2 building-detail
data is available (see [`docs/scope.md`](../scope.md) for the
boundary statement).

A facility's drought sensitivity depends on its operational
water dependence (cooling type, landscape, irrigation, tenant
mix); its adaptive capacity depends on capital-planned
resilience interventions and water-storage redundancy. Both are
Class 2 work that v0.2's Tier 2 schema captures explicitly.

## References

See the [methods memo](../methods/drought_spei.md) for the full
literature trail. Operational-impact background:

* California Department of Water Resources, *Drought Risk
  Assessment Toolkit*, 2023 update.
* Cal OES, *State of California Multi-Hazard Mitigation Plan*,
  2023 — the California state-government framing of drought as a
  natural hazard with budgetary implications.
* CDCR (2023), *Sustainability Roadmap* — drought-related
  facility reporting conventions for state institutions.
