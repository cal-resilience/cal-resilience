# Landslides — domain background

This is the climate-science companion to
[`cal_resilience/hazards/landslides.py`](../../cal_resilience/hazards/landslides.py)
and the
[walkthrough notebook](../../notebooks/05_landslides_hazard_walkthrough.ipynb).
It explains where the data comes from, what the four susceptibility
classes mean, and where the framework's current treatment is incomplete.

## What CGS Map Sheet 58 is

The **California Geological Survey (CGS) Map Sheet 58** —
*Susceptibility to Deep-Seated Landslides in California*, published
in May 2011 — is California's official statewide deep-seated landslide
susceptibility map. It is published by CGS within the California
Department of Conservation and is the standard reference for
landslide susceptibility on California Class 1 portfolio screenings,
local-coastal-program updates, and CEQA-track environmental documents.

The map is a **statewide raster** (not a vector polygon layer) at
roughly 30 m resolution, encoding susceptibility on an integer
**0–10 scale** (0 = low, 10 = high). It covers all 58 California
counties.

## How CGS derives the 0–10 scale

The susceptibility model combines two raster inputs through the
**Wilson & Keefer (1985)** framework — first developed for
earthquake-induced landsliding and adapted for static gravity-driven
deep-seated failure by **Ponti et al. (2008)**:

* **Rock strength.** Each lithologic unit on the CGS statewide
  geology layer is assigned a strength class (high / medium / low)
  based on bedrock type. Hard granite and basalt are high-strength;
  shale, mudstone, and serpentinite are low-strength; everything
  else is medium-strength.
* **Slope.** The slope angle at each pixel, derived from a 30 m DEM.
  Slopes <10° contribute essentially zero to landslide susceptibility
  even in the weakest rock; slopes >40° push toward the highest
  classes regardless of rock strength.

The 0–10 integer encodes the joint outcome — coarsely, "rock
strength × slope" — through the lookup table in CGS Map Sheet 58.
The output is then publicly served as a single statewide raster
through the CGS ArcGIS server.

## What the four LEED-aligned classes mean

The framework buckets the 0–10 raster scale into four LEED-aligned
classes using the bucket map in
[`cgs_landslide.py:class_value_to_label`](../../cal_resilience/data_sources/cgs_landslide.py):

| MS58 0–10 | Bucket label    | LEED severity | Rough meaning                              |
|----------:|-----------------|---------------|--------------------------------------------|
| 0–2       | `low`           | low           | Flat or low-slope; bedrock not particularly weak. |
| 3–5       | `moderate`      | medium        | Moderate slopes, mid-strength rock; possible localised slides. |
| 6–8       | `high`          | high          | Steep slopes or weak rock; common slide initiation. |
| 9–10      | `very_high`     | high          | Steep slopes *and* weak rock; landslide-prone terrain. |

The categorical mapping `low → low`, `moderate → medium`,
`high → high`, `very_high → high` lives in
`config/thresholds.yaml::landslides.susceptibility_class`. The
framework's walkthrough notebook has an exercise that explores
tighter bands.

## What MS58 does NOT capture

MS58 is a **deep-seated landslide susceptibility** product — slow
rotational and translational failures of bedrock on slope, often
moving metres per day at peak and reactivating after wet winters.
That is not the only landslide-class hazard in California. The
following are explicitly *outside* MS58's scope:

* **Shallow earthflows** — surficial soil and weathered-bedrock
  failures triggered by atmospheric-river precipitation. The 2023
  Highway 1 closures north of San Luis Obispo are recent examples
  this framework would currently misclassify as low risk.
* **Post-fire debris flows** — flash mudflows down freshly burned
  slopes after a heavy storm, usually within the first 1–2 winters
  after a major fire. The 2018 Montecito event (which killed 23 in
  Santa Barbara County) is the canonical case. USGS publishes a
  separate post-fire debris-flow hazard map per significant fire
  perimeter; integrating it would be a separate hazard module.
* **Rockfall.** Discrete block detachment from cliff faces under
  freeze-thaw cycling and root wedging, especially in Sierra granite
  terrain. CGS publishes inventory-based rockfall layers per highway
  corridor, but no statewide raster.
* **Lateral spreads on liquefaction-prone soil.** Earthquake-driven
  lateral movements of saturated sandy soils on gentle slopes near
  bay margins. The CGS Seismic Hazards Mapping Program publishes a
  separate **liquefaction-zone** layer that the earthquake hazard
  module could ingest in a future release.

## Why "deterministic-categorical" with no ensemble

Same reasoning as wildfire FHSZ and the CGS tsunami layer — the
input is a deterministic geographic product. Per-percentile fields
on the `IndicatorResult` are `None` (no ensemble dimension);
`source_metadata.deterministic_categorical = True`;
`ensemble_agreement = "robust"` per horizon with the
"deterministic" sub-state implicit. The LEED writer renders the
agreement column as `robust (deterministic)` as for any other
categorical-no-ensemble hazard.

Layering an ensemble on top of MS58 wouldn't help: the inputs (rock
strength, slope) don't change under climate scenarios; the climatic
trigger (saturating rainfall) does, but that is what a future
"shallow earthflow" or "post-fire debris flow" hazard module would
capture, not a perturbation of the deterministic susceptibility
raster.

## Why horizon-invariant

The map is geographic and current-state. Climate change will
plausibly alter landslide frequency through wetter atmospheric
rivers, longer wildfire seasons, and changing snowmelt patterns — but
CGS does not publish horizon-specific projections of the MS58 layer.
The framework therefore returns the same class for baseline,
mid-century, and end-century, with `horizon_invariant=True` flagged
in the source metadata. Same trade-off as the other deterministic
categorical hazards.

A future enhancement would be a separate **shallow earthflow
indicator** that combines the MS58 raster with a Cal-Adapt-projected
extreme-precipitation series — a slope steeper than X is at higher
risk only if the local precipitation regime is wetter. That indicator
*would* carry a real horizon-dependent ensemble.

## How this maps to LEED v5

LEED v5 lists **landslides** as one of the 16 climate-resilience
hazards. The Climate Resilience Assessment template asks each
project to score landslides on the standard low/medium/high scale
across seven dimensions (current, service-life, exposure,
sensitivity, adaptive capacity, risk, potential impact). This
framework's `landslides.py` populates those columns for every
facility, anchoring the exposure-side severity to the bucket label
via the categorical block in `config/thresholds.yaml`.

## How the data is delivered

CGS publishes the MS58 raster through their ArcGIS server at:

```
https://gis.conservation.ca.gov/server/rest/services/CGS/MS58_LandslideSusceptibility_Classes/MapServer
```

The full raster is roughly 2 GB. For a Class 1 portfolio screening
we don't need it — the `CgsLandslideSource` adapter samples the
ArcGIS REST `identify` endpoint per facility and JSON-caches the
result at `data/interim/cgs_landslide/identify_cache.json`. One
HTTPS GET per cache miss; subsequent runs are local. For portfolios
larger than a few hundred facilities, downloading a California-
clipped raster and pointing the adapter at it via `raster_path` is
the supported alternative.

## Honest limitations of v1

* **Deep-seated only.** Discussed above — shallow earthflows,
  post-fire debris flows, and rockfall are missing.
* **2011 vintage.** CGS has not republished MS58 since 2011. The
  2017–18 Big Sur slides, the 2023 Salinas County winter slides,
  and the 2024 Highway 1 closures all happened on terrain MS58
  scored correctly, but a refresh with newer DEMs and post-fire
  inventory data would tighten the upper bands.
* **30 m resolution.** A facility on a small flat patch within a
  generally landslide-prone area may sample the adjacent steep
  pixel rather than the buildable parcel itself. A real Class 2
  study would re-sample at 1 m using the modern USGS 3DEP DEM.
* **No vegetation or land-use overlay.** A 30° slope kept under
  irrigated vineyard with active root systems is materially
  different from the same slope cleared and grazed; MS58 does not
  distinguish.
* **No structural engineering inference.** A facility on
  `very_high` terrain with engineered retaining walls and pile
  foundations may have lower expected loss than one on
  `moderate` terrain with no slope stabilisation. The framework's
  hazard module is exposure-only; foundations and walls are
  caught by the **adaptive capacity** dimension, not the hazard
  exposure score.

### Future indicators we will add

* **Shallow earthflow / post-fire debris flow.** A continuous
  ensemble indicator combining slope, rock strength, and projected
  Cal-Adapt extreme-precipitation series, with a multiplier for
  recently-burned area from the `wildfire` hazard's FHSZ + recent
  perimeter overlay.
* **Liquefaction zone.** Categorical lookup against the CGS
  Seismic Hazards Mapping Program's liquefaction layer, parked
  inside the **earthquake** hazard rather than landslides
  (the geophysics is shaking-driven, not gravity-driven).

## References for further reading

* California Geological Survey (2011), *Map Sheet 58 — Susceptibility
  to Deep-Seated Landslides in California*.
* Wilson, R.C. and Keefer, D.K. (1985), *Predicting areal limits of
  earthquake-induced landsliding*, USGS Professional Paper 1360.
* Ponti, D.J., Tinsley III, J.C., Treiman, J.A., and Reichle, M.S.
  (2008), implementation framework underlying CGS MS58.
* Mirus, B.B., Belair, G.M., Wood, N.J., Jones, J., Martinez, S.N.
  (2024), *Slope-Relief Threshold Landslide Susceptibility Models
  for the United States and Puerto Rico*, AGU Advances.
* USGS NLAPS post-fire debris-flow hazard maps:
  <https://www.usgs.gov/natural-hazards/landslide-hazards/science/post-fire-debris-flow-hazard-assessment>

## Sources

* CGS Map Sheet 58 ArcGIS Hub:
  <https://gis-cnra.hub.arcgis.com/maps/cadoc::cgs-map-sheet-58-deep-seated-landslide-susceptibility>
* CGS Seismic Hazards Mapping Program (liquefaction + landslide
  zones for the earthquake-induced hazards):
  <https://www.conservation.ca.gov/cgs/Pages/Seismic-Hazards-Mapping-Program.aspx>
* USGBC, *LEED v5 BD+C Climate Resilience Assessment Template*.
