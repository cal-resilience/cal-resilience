# Earthquake — domain background

This document explains what the framework's earthquake hazard
captures, what it deliberately leaves out, and why most California
facilities will score `high` on this indicator. It complements the
methods note
[`docs/methods/earthquake_indicator_choice.md`](../methods/earthquake_indicator_choice.md)
which covers the technical choice between alternative PGA flavours.

## What the indicator means

The framework reports a single earthquake indicator:

* **`pga_2pct_50yr`** — Peak Ground Acceleration at 2% probability
  of exceedance in 50 years, in units of g (gravitational
  acceleration). Reference site class Vs30 = 760 m/s (the boundary
  between NEHRP B and C).

The 2%/50yr level is the shaking that has a 2% probability of being
exceeded over the typical 50-year design life of a building. Equivalent
return period: ~2,475 years (−50 / ln 0.98); the often-quoted 475 years
is the 10%-in-50-years level. In ASCE 7 this is the Maximum Considered
Earthquake (MCE) ground-motion level, from which seismic design values
for new construction are derived. Source: the USGS 2018 National
Seismic Hazard Model, the model behind ASCE 7-22, read through the
ASCE 7-22 design-parameter service. The framework moves to the 2023
model when California adopts ASCE 7-28
([`earthquake_indicator_choice.md`](../methods/earthquake_indicator_choice.md)).

## Why most California facilities will score high

California's seismic hazard is genuinely high-to-very-high across
most of the state. The default thresholds in
`config/thresholds.yaml` (low ≤ 0.10 g, medium 0.10-0.40 g, high ≥
0.40 g) reflect this: any facility within 10-30 km of an active
fault will typically return PGA ≥ 0.40 g and score `high`.

The Round 4 prototype run results illustrate the pattern:

| Facility | County | PGA (g) | Score |
|---|---|---:|---|
| SITE-08 Santa Rosa | Sonoma | 0.87 | high |
| SITE-06 San Diego (Linda Vista) | San Diego | 0.67 | high |
| SITE-03 Tahoe City | Placer | 0.59 | high |
| SITE-04 Riverside (downtown) | Riverside | 0.57 | high |
| SITE-07 SF Civic Center | San Francisco | 0.54 | high |
| SITE-02 Avalon (Catalina) | Los Angeles | 0.48 | high |
| SITE-05 Sacramento | Sacramento | 0.25 | medium |
| SITE-01 Placerville | El Dorado | 0.23 | medium |

Six of eight prototype facilities score `high`; two (Sacramento
and Placerville, both inland from the Sierra crest in the Central
Valley / Sierra foothills) score `medium`. **Zero facilities
score `low`** — California has essentially no `low`-PGA areas at
the 2%/50yr return period.

This is a feature of the indicator, not a calibration error.
California is California.

## What the framework does *not* capture

Three known limitations of the baseline (site-class-BC) earthquake
hazard. Site amplification is now addressed when Tier 2 detail is
available; liquefaction and fault rupture are not sampled (Tier 2 can
record them, but they are not yet used in scoring).

### 1. Site amplification — addressed with Tier 2 detail

PGA values are reported for reference site class Vs30 = 760 m/s
(stiff soil / soft rock). A facility on softer soil (NEHRP D —
loose sand and clay; NEHRP E — soft clay or peat) experiences
higher PGA than the BC reference value. The amplification factor
is typically 1.2x to 1.6x for NEHRP D and 1.7x to 2.5x for NEHRP
E, depending on the level of shaking.

This matters for California facilities on alluvial valley fill
(Sacramento Delta, San Joaquin Valley, Bay margins, LA Basin).
When a Tier 2 record supplies `building.site_class_asce_7`, the
assessor now applies the ASCE 7 site coefficient F_PGA to the
BC-reference PGA before classifying (site class F is flagged for a
site-specific study, not amplified). With no Tier 2 record the
BC-reference value is used unchanged. See
[`docs/methods/earthquake_indicator_choice.md`](../methods/earthquake_indicator_choice.md)
"Site-class amplification (NEHRP)" for the factor table and
provenance.

### 2. Liquefaction

Liquefaction is the loss of soil strength under earthquake shaking
of saturated, loose, sandy soils. Buildings on liquefiable ground
suffer disproportionately during earthquakes — the 1989 Loma
Prieta Marina District flooding, the 1995 Kobe disaster, the 2010
Christchurch CBD damage are textbook examples.

CGS publishes the California Liquefaction Hazard Zones map, which
overlays at-point liquefaction susceptibility on the seismic
hazard. The framework does not consult this map. The Tier 2
schema can record `liquefaction_zone_status`, but scoring does not
use it yet.

### 3. Surface fault rupture

Buildings straddling an active fault trace experience extreme
localized damage from ground displacement during a rupture. The
1971 Sylmar event and the 1992 Landers event left buildings
literally torn in two by surface displacement. The Alquist-Priolo
Earthquake Fault Zoning Act (1972) maps California's mapped
active faults into Earthquake Fault Zones with regulated setback
requirements.

The earthquake hazard does not flag fault-rupture zones. The Tier 2
schema can record `surface_fault_rupture_zone_status`, but scoring
does not use it yet.

## Building implications

For facilities scoring `high` on earthquake (most of California):

* **Code compliance is the floor, not the ceiling.** ASCE 7 and
  the California Building Code prescribe minimum design loads,
  but courthouses, hospitals, and emergency operations centers
  typically design to higher standards (Risk Category III or IV)
  with shorter return-period or stricter performance objectives.
* **Older construction is the risk.** Buildings predating modern
  seismic codes (pre-1976 in California for ductile detailing
  requirements; pre-2010 for some retrofit triggers) may not
  meet current minimum standards. Construction year is captured
  in the input property-list workbook and feeds into the v0.2 Adaptive
  Capacity scoring.
* **Non-structural is the dominant damage source.** Even
  code-compliant new buildings suffer expensive non-structural
  damage (suspended ceilings, glass curtain walls, mechanical
  rooftop equipment, contents) at design-basis shaking. Tier 2
  data on non-structural anchorage and seismic ratings of
  critical equipment is the natural extension of the earthquake
  hazard for portfolio managers.

## Tier 2 enhancement path

With Tier 2 facility detail, the earthquake hazard already applies
NEHRP site-class amplification: when `site_class_asce_7` is
populated, the reference PGA is multiplied by the ASCE 7-16 Table
11.8-1 `F_PGA` before it is classified (site class F is flagged for
a site-specific study, not amplified). Without a site class, the
reference-Vs30 PGA passes through unchanged.

Still to come:

1. Score liquefaction-zone facilities with a separate indicator
   when `liquefaction_zone_status` is populated.
2. Flag fault-rupture-zone facilities when
   `surface_fault_rupture_zone_status` is populated.
3. Optionally apply ASCE 7 Risk Category III/IV rules when the
   facility's importance category is known.

## References

* Petersen, M.D., et al. (2020), *The 2018 update of the US
  National Seismic Hazard Model: Overview of model and
  implications*, Earthquake Spectra 36(1), 5-41. The model behind
  ASCE 7-22 and the values used here.
* Petersen, M.D., et al. (2024), *The 2023 US 50-State National
  Seismic Hazard Model: Overview and implications*, Earthquake
  Spectra, https://doi.org/10.1177/87552930231215428. Not yet used
  (see above).
* ASCE 7-22 — Minimum Design Loads for Buildings and Other
  Structures, Chapter 11 (Seismic Design Criteria).
* California Geological Survey — Earthquake Hazard Zones
  Application (Alquist-Priolo and seismic hazard zones map).
  https://maps.conservation.ca.gov/cgs/EQZApp/
* `docs/methods/earthquake_indicator_choice.md` — the methodology
  memo for the indicator choice.
* `cal_resilience/data_sources/usgs_nshm.py` — the source adapter.
* `cal_resilience/hazards/earthquake.py` — the hazard module.
