# Wildfire — domain background

This is the climate-science companion to
[`cal_resilience/hazards/wildfire.py`](../../cal_resilience/hazards/wildfire.py)
and the
[walkthrough notebook](../../notebooks/02_wildfire_hazard_walkthrough.ipynb).
It explains where the data comes from, what the categories mean, and
where the framework's current treatment is incomplete.

## What CAL FIRE FHSZ is

The **Fire Hazard Severity Zone** (FHSZ) map is California's official
inventory of land where wildland fire is a meaningful hazard to people
and property. It is published by the **CAL FIRE Office of the State
Fire Marshal (OSFM)** under California Public Resources Code §4201–4204
(SRA) and §51175 (LRA), with the most recent updates adopted on
April 1, 2024 (SRA) and recommended March 24, 2025 (LRA).

The map is a polygon layer covering each parcel; every polygon carries
a `HAZ_CLASS` of `Moderate`, `High`, or `Very High`. Areas with no
polygon are labelled `non_classified` here — that does **not** mean
"no fire risk", only that they fall outside FHSZ jurisdiction (more on
that below).

## What the four classes mean

CAL FIRE derives the class from a multi-factor model rather than a
single criterion. Every cell on the statewide grid is scored on:

* **Vegetation type and density** — fuel beds the fire would consume.
  Chaparral, oak-pine woodland, and conifer slash all rate higher than
  irrigated grass or bare rock.
* **Topographic slope** — steeper terrain accelerates fire spread.
  Slopes above ~30% materially raise the score.
* **Climate (fire weather)** — long-term average frequency of hot, dry,
  windy days. Foehn-wind regimes (Diablo north of the Bay, Santa Ana
  south of the Tehachapis) drive scores up.
* **Historical fire frequency** — the empirical record over the prior
  several decades.
* **Burning conditions and ember exposure** — proximity to other
  high-severity polygons that could throw embers a kilometre or more.

| Class            | Rough meaning                                                                            |
|------------------|------------------------------------------------------------------------------------------|
| `non_classified` | Outside SRA + LRA jurisdiction (federal lands; urban LRA with no VHFHSZ recommendation). |
| `moderate`       | Significant exposure; mitigation expected (defensible space + non-combustible siding).   |
| `high`           | Major exposure; building-code §7A wildland-urban-interface requirements apply.           |
| `very_high`      | Extreme exposure; densest combination of fuel, slope, weather, and history.              |

## State Responsibility Area (SRA) vs Local Responsibility Area (LRA)

California assigns wildland-fire suppression responsibility to one of
three jurisdictions:

* **SRA** — state-owned wildlands, suppression responsibility of CAL
  FIRE. Mostly unincorporated, vegetated land outside cities. The SRA
  FHSZ map covers all three classes (Moderate, High, Very High).
* **LRA** — incorporated cities and unincorporated pockets within
  county fire-protection districts. The LRA FHSZ map historically
  publishes only **Very High** zones (the recommendations forwarded to
  city councils for adoption); Moderate and High in LRA are typically
  unmapped.
* **FRA** — federal lands (national forests, BLM, military). Not
  mapped by CAL FIRE; suppression handled by the federal agencies. A
  facility in FRA usually returns `non_classified` from this adapter
  even when it is in obvious wildfire territory (e.g. Big Bear Lake
  inside San Bernardino National Forest).

Both SRA and LRA layers ship through `CalFireFhszSource` as a single
combined GeoParquet. When multiple polygons overlap a point, the worst
class wins.

## What FHSZ does NOT capture

FHSZ is a **hazard map**: probability of wildfire reaching a location
given typical fuel, slope, and weather. It is *not* a **risk map**:
hazard × consequence × vulnerability of the building itself. A
facility in `very_high` FHSZ with 100 ft of cleared defensible space,
a Class A roof, and ember-resistant vents may have a lower expected
loss than a facility in `moderate` FHSZ with cedar shake roofing
abutting unmanaged vegetation. CAL FIRE addresses building
vulnerability separately through California Building Code Chapter 7A
(WUI construction); this framework's wildfire indicator does not yet
ingest 7A compliance data.

FHSZ also does not capture **wildfire smoke exposure**. Smoke-related
PM2.5 health risk frequently dominates building-occupant exposure in
California — a Sacramento facility classified `non_classified` for
direct burn risk routinely sees hundreds of hours of unhealthy AQI
from fires hundreds of kilometres upwind. That hazard belongs in a
separate module (`wildfire_smoke.py`, currently a stub).

## How this maps to LEED v5

LEED v5 lists **wildfire** as one of 16 climate-resilience hazards.
The Climate Resilience Assessment template asks each project to score
wildfire on the standard low/medium/high scale across seven dimensions
(current, service-life, exposure, sensitivity, adaptive capacity,
risk, potential impact). This framework's `wildfire.py` populates
those columns for every facility in the portfolio, anchoring the
exposure-side severity to the facility's FHSZ class via the
categorical block in `config/thresholds.yaml`.

## How the near-field exposure indicator works

At-point FHSZ captures only the parcel the building sits on. A
building at the edge of a zone is exposed to the fire-prone land
next to it, by radiant heat and embers. The near-field indicator
(`near_field_exposure_500m`) measures that land within **500 m**,
the outer bound of building-scale exposure in the literature.

It splits the 500 m into three tiers after Beverly et al. (2010):
radiant heat (0–30 m, weight 0.5), short-range embers (30–100 m,
0.3) and long-range embers (100–500 m, 0.2). In each tier it takes
the share of land in each FHSZ class (very high 1.0, high 0.5,
moderate 0.2). The score is the weighted average class of the land
around the building, from 0 to 1:

* **≥ 0.20 → medium:** on average at least as hazardous as land that
  is entirely Moderate;
* **≥ 0.50 → high:** on average at least as hazardous as land that is
  entirely High.

Ocean is clipped out with the California land mask. The wildfire
rating is the worst of the at-point class, the near-field category
and compound fire-weather days.

**It replaced the 0–20 km multi-ring score** (dev#375). The rings were
added after prototype run 002 to catch buildings such as the downtown Santa
Rosa prototype site, at-point `non_classified` with the 2017 Tubbs
fire ~6 km away. No published research characterises building-scale
exposure at 2–20 km, though: those distances describe fire reaching a
community, not exposure at a building. The full reasoning, tiers,
bands and the measured effect on the statewide portfolio are in
[`docs/methods/wildfire_methodology.md`](../methods/wildfire_methodology.md),
Indicator 2.

### Honest limitations

* **FHSZ is the hazard surface,** so the score inherits its
  resolution and its federal-land gap. It does not see fuel load,
  defensible space or building hardening.
* **No terrain or wind.** Upslope and upwind land counts the same as
  downslope and downwind.
* **No urban-fabric discounting.** Paved or irrigated land inside an
  FHSZ polygon counts at the polygon's class.
* **Coordinate precision matters at 30 m.** A geocode on the wrong
  side of a street changes the radiant tier.

### References for further reading

* Beverly, J. L., et al. (2010), three-tier wildfire exposure
  framework (radiant heat 0–30 m; short-range spotting to 100 m;
  long-range spotting 100–500 m).
* Caton et al. (2017), *Review of pathways for building fire spread
  in the wildland urban interface*: typology of WUI ignition modes.
* CAL FIRE post-2017-fire reviews: operational context for the LRA
  vs SRA jurisdictional gap.

## How to read the wildfire column

The rating is the worst of three parts:

* the CAL FIRE fire hazard severity zone at the building;
* the share of fire-prone land within 500 m;
* compound fire-weather days: hot, dry, windy and fuel-dry days at
  once, projected by 8 climate models.

The first two come from today's map, which CAL FIRE does not project
forward, so they are the same in every period. Only fire weather
changes. In statewide run 020 (26,285 buildings):

| | low | medium | high |
|---|---|---|---|
| 1961–1990 | 18,073 | 1,550 | 6,662 |
| 2031–2060 | 8,319 | 11,304 | 6,662 |
| 2070–2099 | 2,129 | 16,574 | 7,582 |

* **The `high` group barely moves until late century.** Its 6,662
  buildings are high because of the fire hazard zone, in every period.
* **The climate signal is in `medium`.** By mid-century, fire
  weather moves about 9,800 buildings up from `low`.
* **Fire weather reaches `high` only late in the century**, at 920
  buildings by 2070–2099.

So a flat `high` count does not mean wildfire risk stays the same:
it means today's map sets the top category. The fire-weather
projection likely understates the change, because the models that
supply all four variables leave out several of the most
climate-sensitive ones. Details and the planned burned-area
indicator are in
[`docs/methods/wildfire_methodology.md`](../methods/wildfire_methodology.md),
"Limitations".

## Future indicators we will add

* **`hectares_burned`** — mean annual modelled burn area within a
  ~10 km buffer, derived from a Cal-Adapt fire-area projection
  (Williams or Westerling). This indicator carries a real GCM ensemble
  and produces horizon-specific values, complementing FHSZ's
  current-state-only framing.
* **Wildfire smoke days** — count of days/year with PM2.5 above the
  EPA "Unhealthy" threshold, attributed to wildfire emissions. Likely
  via the Cal-Adapt smoke product or NOAA HRRR-Smoke historicals plus
  a downscaled future projection. Implemented as a separate hazard
  (`wildfire_smoke`), not a wildfire indicator, because the spatial
  scale and the relevant interventions (filtration, IAQ) differ.

## Sources

* CAL FIRE OSFM, *Fire Hazard Severity Zones*:
  <https://osfm.fire.ca.gov/what-we-do/community-wildfire-preparedness-and-mitigation/fire-hazard-severity-zones>
* California Public Resources Code §4201–4204, §51175.
* California Building Code Chapter 7A (WUI construction).
* USGBC, *LEED v5 BD+C Climate Resilience Assessment Template*.
