# Tsunami — domain background

This is the climate-science companion to
[`cal_resilience/hazards/tsunami.py`](../../cal_resilience/hazards/tsunami.py)
and the
[walkthrough notebook](../../notebooks/04_tsunami_hazard_walkthrough.ipynb).
It explains where the data comes from, why the hazard is treated as a
single deterministic boolean, and what the framework's current
treatment leaves for follow-up work.

## What CGS publishes

The **California Geological Survey (CGS)**, in partnership with the
**California Governor's Office of Emergency Services (Cal OES)** and a
network of academic tsunami modelers (UC Berkeley, USC, Humboldt State),
publishes the official statewide *California Tsunami Hazard Areas* —
formerly called the *Tsunami Inundation Maps*. The 2022 release is the
current version and supersedes the 2009 inundation map series.

The product is a single statewide polygon layer covering 20 coastal
counties (and county-equivalents) from Del Norte at the Oregon border
to San Diego, with an inland reach extending up:

* San Francisco Bay (Alameda, Contra Costa, Marin, Napa, San Francisco,
  San Mateo, Santa Clara, Solano, Sonoma) — surge can flood low-lying
  bay margins and creek mouths well behind the immediate coastline.
* Estuaries and river mouths on the open coast (e.g. the Russian River
  in Sonoma, the Eel River in Humboldt, the Salinas River in Monterey).
* The Catalina and Channel Islands, which take the full open-ocean
  envelope.

A facility is "exposed" iff its (lat, lon) falls inside a *hazard*
polygon in the layer — specifically one whose ``Evacuate`` attribute
starts with "Yes". The CGS layer pairs each coastal county with a
"Yes, Tsunami Hazard Area" polygon and a "No, Outside Hazard Area"
polygon that together tile the county; the loader filters out the
"Outside Hazard Area" polygons so a point-in-polygon test does not
match the safe zone. Without that filter every point in every coastal
county returned True (run 007b 2026-05-18 finding, fixed in
``cal_resilience/data_sources/cgs_tsunami.py``).

## What's inside each polygon

The polygons reflect the **maximum considered tsunami** envelope, defined
as the union of:

* **Modeled inundation** from a standard suite of credible sources,
  each run through a depth-averaged numerical hydrodynamic model
  (TSUNAMI-N3, COMCOT, or similar). The modeled sources include:
  - Local thrust faults — the Cascadia Subduction Zone (M9 scenario,
    the dominant northern-California source), Aleutian and Alaska
    sources for north-coast inundation, and the regional Mexican /
    Central American sources for Southern California.
  - Submarine landslides on the continental slope (Goleta in the
    Santa Barbara Channel; the Palos Verdes complex off Los Angeles).
  - Far-field Pacific Basin events — Tōhoku-2011 class events from
    Japan, and 1700-Cascadia analogues for Southern California.
* **Evacuation planning buffer** — the local tsunami-readiness committee
  often broadens the modeled envelope by a few hundred metres inland
  to account for parameter uncertainty in the model and to ensure
  orderly evacuation routes. The result is conservative: the polygon
  reflects "evacuate this area in a tsunami warning" more strictly than
  "this exact patch will get wet."

The combined polygon is therefore a **screening envelope**, not a
probabilistic 100-year inundation isoline. A facility inside it is
"in the planning area"; a facility outside it is unambiguously not.

## Why one binary indicator

Unlike wildfire's FHSZ (four classes) or LEED's flood-zone categorisation
(several A/AE/V/X subclasses), the CGS layer carries no internal
gradation. The hazard maps that into a single boolean indicator:

```yaml
in_tsunami_hazard_area:
  categorical:
    "false": low
    "true": high
```

Two reasons that's the right modelling choice:

1. **The layer doesn't publish gradations.** Neither water depth nor
   probability is encoded per polygon, so any synthesised "medium" band
   would be guessing.
2. **The decision the screening drives is binary.** Should this facility
   carry a tsunami emergency plan? Should it have an alarmed evacuation
   route signed? Should the seismic / coastal-engineering Class 2/3
   review include a tsunami section? In each case the answer for "in
   the layer" is yes, and "outside" is no — there's no useful third
   state to model at this resolution.

A facility outside the layer is *not* tsunami-immune — a sufficiently
large source could exceed the maximum considered envelope. But for
portfolio screening (Arup Class 1) the layer is the right cutoff.

## Why the assessment is horizon-invariant

The CGS layer reflects today's modeling. Sea-level rise will plausibly
extend tsunami runup over the next century — a 3 ft Intermediate-High
SLR by 2100 raises the still-water level the wave rides on top of —
but CGS does **not** publish horizon-specific projections. The
framework therefore returns the same exposure boolean for baseline,
mid-century, and end-century. The trade-off is the same one that
applies to wildfire's FHSZ: the deterministic-categorical layer
captures geography, and the climate-driven horizon variation has to
come from a separate continuous-ensemble indicator if it lands at all.

A future version could refine this:

* Add an "SLR-adjusted" indicator that combines the CGS envelope with
  an OPC SLR projection at mid- or end-century to flag facilities
  *near* the boundary that would plausibly get pulled in.
* Add a "tsunami runup" continuous indicator from a published model
  (e.g. the USGS / NOAA PTHA coastal-runup probabilistic product) and
  scale it by the local OPC track. This is the natural ensemble
  companion to the deterministic categorical lookup.

Both are deferred to a follow-up PR; the v1 module flags
`horizon_invariant=True` in the source metadata so a downstream consumer
knows what's being asserted.

## Why "robust" with no ensemble

The CGS layer is itself a consensus product. The framework reports the
exposure flag deterministically and flags `ensemble_agreement = "robust"`
per horizon with `deterministic_categorical = True` so the LEED writer
renders the agreement column as `robust (deterministic)` rather than
implying a 100%-of-GCMs ensemble run. Same pattern as wildfire and SLR.

## How this maps to LEED v5

LEED v5 lists **tsunami** as one of the 16 climate-resilience hazards.
The Climate Resilience Assessment template asks each project to score
tsunami on the standard low/medium/high scale across seven dimensions
(current, service-life, exposure, sensitivity, adaptive capacity, risk,
potential impact). This framework's `tsunami.py` populates those columns
for every facility, anchoring the exposure-side severity to the
boolean lookup via the categorical block in `config/thresholds.yaml`:

```yaml
tsunami:
  in_tsunami_hazard_area:
    categorical:
      "false": low
      "true": high
```

There is no LEED `medium` band for tsunami. A facility is either in
the planning envelope or it isn't.

## Honest limitations of v1

* **Coordinate-only screening.** The exposure check is a single
  point-in-polygon test against the facility's geocoded lat/lon. A
  facility on a sliver of high ground inside a larger flooded polygon
  is treated as exposed; a real Class 2 study would refine.
* **No vertical evacuation analysis.** Some buildings inside the layer
  have a high enough internal-floor structure (multi-storey reinforced
  concrete with marked vertical-evacuation refuge) to be net-safe even
  under design-event flooding. Outside the scope of a Class 1 lookup.
* **No depth.** A facility in 1 ft of inundation is treated the same as
  one in 20 ft. CGS doesn't publish depth at this resolution; a Class 2
  follow-up would re-run the source models with the facility's local
  topography.
* **No horizon variation under SLR.** Discussed above — the v1 layer
  is today's modeling and stays the same for 2050 and 2100.
* **No interaction with seismic risk.** A near-source tsunami is also a
  ground-shaking event. The earthquake hazard is scored separately
  (`earthquake.py`); a portfolio deciding on a coastal facility
  should look at the joint exposure, not the marginal of either.

### Future indicators we will add

* **Tsunami-zone evacuation difficulty** — distance to nearest
  identified high-ground or multi-storey vertical evacuation refuge.
  The CGS publishes a separate evacuation-route layer that could feed
  this.
* **PTHA runup** — probabilistic tsunami hazard analysis output from
  the USGS / NOAA NTHMP partnership; gives a continuous expected runup
  height and would complement the deterministic envelope as a
  "magnitude" indicator.

## References for further reading

* CGS / Cal OES (2022), *California Tsunami Hazard Areas: Statewide
  Maps for Emergency Planning*. The reference document.
* Wilson et al. (2022), *Methodology for the 2022 Update of the
  California Tsunami Hazard Areas*, CGS Special Report.
* USGS / NOAA / NSF *National Tsunami Hazard Mitigation Program (NTHMP)*:
  <https://nws.weather.gov/nthmp/>
* Wei et al. (2008), *Real-time experimental forecast of the Peruvian
  tsunami of August 2007 for U.S. coastlines* — the modeling lineage
  underlying the CGS local-source runs.

## Sources

* CGS Tsunami Hazard Areas:
  <https://www.conservation.ca.gov/cgs/tsunami/maps>
* California State Geoportal / ArcGIS REST mirror:
  `https://services.gis.ca.gov/arcgis/rest/services/Oceans/Tsunami/MapServer`
* California Governor's Office of Emergency Services (Cal OES) tsunami
  preparedness program:
  <https://www.caloes.ca.gov/office-of-the-director/operations/response-operations/tsunami-program/>
* USGBC, *LEED v5 BD+C Climate Resilience Assessment Template*.
