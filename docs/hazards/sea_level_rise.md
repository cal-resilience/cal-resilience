# Sea-level rise — domain background

This is the climate-science companion to
[`cal_resilience/hazards/sea_level_rise.py`](../../cal_resilience/hazards/sea_level_rise.py)
and the
[walkthrough notebook](../../notebooks/03_sea_level_rise_walkthrough.ipynb).
It explains where the projections come from, what the four scenario
tracks mean, and where the framework's current treatment is incomplete.

## What OPC 2024 publishes

The **California Ocean Protection Council (OPC)** publishes the official
state guidance for sea-level rise planning. The 2024 update, *State of
California Sea-Level Rise Guidance: 2024 Science and Policy Update*,
replaced the 2018 edition and is now the reference for any
state-funded capital project, coastal commission permit, or
local-coastal-program update.

The guidance distils a large body of literature (the IPCC AR6 sea-level
chapter, the NOAA 2022 *Global and Regional Sea Level Rise Scenarios for
the United States*, the SROCC report, expert elicitation studies on
ice-sheet dynamics) into **four scenario tracks** for each of California's
12 active tide gauges, in feet above year-2000 mean sea level by decade
out to 2150. The four tracks are not sampled from a posterior; each is a
percentile of an expert-elicited distribution that reflects uncertainty
in greenhouse-gas trajectories, ocean-thermal-expansion response, and —
most importantly — the rate of Antarctic and Greenland ice-sheet mass
loss.

| Track | Intent | 2050 (ft) | 2100 (ft) |
|---|---|---:|---:|
| Low | Lower-bound, climate-mitigation-success scenario | ~0.5 | ~1.1 |
| Intermediate | Median outcome under a moderate emissions path | ~0.8 | ~2.5 |
| Intermediate-High | OPC's recommendation for new long-life capital projects | ~1.1 | ~4.1 |
| High | Worst-case envelope; ice-sheet instability dominates | ~1.8 | ~7.4 |

(Values are statewide reference; gauge-specific projections vary
slightly. The framework loads the statewide table from
[`config/opc_slr_projections.yaml`](../../config/opc_slr_projections.yaml).)

OPC explicitly recommends **Intermediate-High** as the design track for
new public capital projects with a 50+ year design life — courthouses,
hospitals, water-treatment plants, transit stations.

The framework default was raised to **High** during the run 007b
calibration review (2026-05-18) because
long-lived public buildings meet OPC's stated criterion for the High track —
"very long design lives and low risk tolerance" — more squarely than
the generic 50+-year capital project criterion that motivates
Intermediate-High. Both tracks are loaded; the choice lives in
`config/thresholds.yaml::sea_level_rise.opc_scenario` and can be
overridden per run.

The High track is also published for *adaptation pathways* analysis:
what trigger points and contingencies should a project plan for, given
that ice-sheet behaviour is the deepest uncertainty in the entire
projection?

## What the framework does

The hazard's exposure logic is intentionally simple:

```
projected_msl   = OPC[year, scenario]                   # feet
threshold       = projected_msl + storm_surge_buffer    # default surge = 6 ft
datum           = finish_floor_navd88 or ground_elevation_ft  # Tier 2 refines
exposed         = datum <= threshold
```

For each horizon the hazard:

1. Picks an evaluation year. Baseline (1961–1990) → year 2000 (the OPC
   reference epoch — projected SLR is 0 by definition); mid-century
   (2031–2060) → 2050; end-century (2070–2099) → 2100.
2. Looks up the OPC track value for that year.
3. Adds the storm-surge buffer.
4. Compares against the facility's ground elevation, sourced from a
   USGS DEM if a GeoTIFF is present at
   `data/interim/dem/portfolio_dem.tif`, otherwise from the USGS
   Elevation Point Query Service (EPQS) over HTTPS, with a JSON cache.
5. Records the categorical result `not_exposed` / `exposed_over_design_life`,
   which the threshold table maps to LEED `low` / `high` (no `medium` —
   exposure is binary in this v1 model).

The two indicators per horizon — `exposure_at_2050` and
`exposure_at_2100` — both populate to match the LEED template, but
each horizon has exactly one *applicable* indicator (picked by horizon
end year). The combined per-horizon rating is the worst across the
applicable indicators.

## Tier 2 refinement — finished-floor elevation as the exposure datum

Step 4 compares an **exposure datum** against the buffered threshold. By
default that datum is bare **ground** elevation (DEM / EPQS). But a
building's flood/SLR exposure is really governed by the height of its
**finished floor**, not the dirt it sits on — a structure whose ground
floor is raised on a plinth, on piers, or above a parking podium floods
later than the ground grade implies.

When a Tier 2 [`FacilityDetail`](../architecture/tier_2_schema.md)
supplies `flood.finish_floor_elevation_navd88_feet`, the SLR hazard uses
that finished-floor elevation as the datum in place of ground elevation
for that facility (`SeaLevelRiseHazard._exposure_datum`). This follows
the framework's **detail-driven, not inferred** principle
([`tier2_leed_columns.md`](../methods/tier2_leed_columns.md)):

* **Only when present.** The substitution fires only if a facility has a
  `FacilityDetail` *and* its finish-floor field is populated (a
  `FieldMetadata` carrying a value and its provenance). With no detail —
  or a detail whose flood section is empty — behaviour is unchanged:
  the datum is ground elevation, exactly as before. The framework never
  guesses a finished floor from property type or construction era.
* **It only refines.** A raised finished floor makes a building *less*
  exposed than its ground grade suggests; a low reported finished floor
  keeps or creates exposure. The datum reflects the reported number
  literally — it is not used to overstate safety, and it does not clamp
  to ground elevation.
* **The gate is untouched.** The finished-floor datum is applied on the
  live exposure path only. It never re-opens the coastal-connectivity
  gate: a facility in a non-tidal county stays `not_exposed` regardless
  of any supplied finished floor.
* **Provenance is recorded.** Each per-horizon `source_metadata` carries
  an `elevation_datum` key —
  `"finish_floor_navd88_ft (Tier 2)"` when the Tier 2 value drove the
  comparison, else `"ground_dem_or_epqs_ft"` — plus the finish-floor
  value and its `FieldMetadata` source/confidence, and the ground
  elevation is still recorded alongside as context.

This is distinct from LEED columns 5-7 (Sensitivity / Adaptive Capacity /
Potential Impact), which are derived generically in the pipeline from the
same Tier 2 record; here the finished floor refines the **Class-1 SLR
hazard score** itself (`current` / `service_life` exposure). One caveat:
OPC projections are above **MSL** while `finish_floor_elevation_navd88_feet`
is **NAVD88** — the same station-specific MSL↔NAVD88 offset noted under
"Honest limitations" applies, and the storm-surge buffer absorbs the slop
at this screening tier.

## Why the storm-surge buffer

Mean sea level rises slowly; the failure mode for most coastal
facilities is a **storm event riding on top of risen MSL**. A facility
at 4 ft above year-2000 MSL is fine in calm weather under a 2 ft 2100
projection — but the same facility under a Pacific storm with 3 ft of
surge plus 2 ft of SLR sees water cresting at +5 ft, well above its
ground floor.

The 6 ft default buffer is a **first-order calibration** anchored to:

* NOAA storm surge atlas exceedance probabilities for the California
  coast (roughly the 1–2% annual exceedance level outside protected
  bays).
* Regional sea-level rise guidance from the BCDC (San Francisco Bay
  Conservation and Development Commission) and the California Coastal
  Commission, both of which add 2–4 ft of surge / wave runup to mean
  SLR in their planning maps.
* The OPC 2024 walkthrough notebook explicitly exercises 6 ft as the
  alternative to the original 3 ft starting value. Raised to 6 ft as
  the framework default during the run 007b calibration review
  (2026-05-18) on the basis that elevation-comparison alone — without
  the NOAA inundation-polygon connectivity that a 1.8 m NOAA SLR
  product gives you — under-counts the design-event envelope at the
  Bay-shoreline 10–13 ft elevation band where a prior 2022 portfolio
  vulnerability memo recorded its flagged exposures.

The buffer is configurable in
`config/thresholds.yaml::sea_level_rise.storm_surge_buffer_ft`. The
walkthrough notebook has an exercise that recomputes the eight-facility
table at 0 ft and 3 ft.

This is **not** a substitute for site-specific coastal engineering. A
real surge analysis would account for:

* Local bathymetry (Catalina is open-coast, San Francisco Bay is
  enclosed — surge magnitudes differ by 2–3×).
* Wave runup over the actual building's nearshore profile (a building
  at the back of a wide beach sees less runup than one on a riprap
  seawall).
* Tidal range (mean higher-high water vs mean sea level — the
  difference is ~2.5 ft on the California coast).
* Connectivity to the ocean (a building at 4 ft elevation behind a
  6 ft levee is not exposed to surge at all).

The framework is **Arup Class 1**: portfolio-scale screening to flag
which facilities need a Class 2/3 follow-up. The buffer is the
appropriate first-order check for that.

## Why "robust" with no ensemble

OPC's four scenarios are themselves percentiles of an expert-elicited
distribution. By picking one and reporting it deterministically, the
framework is treating the chosen track as the reference value and
treating per-percentile fields (`p17` / `p83`) as collapsed to the same
category. This is the same pattern as wildfire's FHSZ classification:
the underlying scientific product encodes uncertainty in the *map*, not
in a model ensemble layered on top of the map.

Each `IndicatorResult` carries `source_metadata.deterministic_categorical = True`
so downstream code (the LEED workbook writer, the agreement classifier)
can annotate cells appropriately. `ensemble_agreement` is reported as
`"robust"` per horizon — formally true under the
`agreement_thresholds.robust_min_fraction` rule when the sole "member"
is the deterministic lookup, and the "deterministic_categorical" flag
keeps the LEED writer honest about *why* the agreement is robust.

## How this maps to LEED v5

LEED v5 lists **sea-level rise and storm surge** together as one of the
16 climate-resilience hazards. The Climate Resilience Assessment template
asks each project to score sea-level rise on the standard low/medium/high
scale across seven dimensions (current, service-life, exposure,
sensitivity, adaptive capacity, risk, potential impact). This framework's
`sea_level_rise.py` populates those columns, anchoring the exposure-side
severity to the categorical block in `config/thresholds.yaml`:

```yaml
exposure_at_2100:
  categorical:
    not_exposed: low
    exposed_over_design_life: high
```

There is no `medium` band. A facility either floods at the
service-life horizon or it doesn't. A `medium` band could be added to
flag *near-misses* (within 2 ft of the threshold, say) but the v1 model
keeps the binary classification to match the underlying physics: the
ground floor is below water or above it.

## Honest limitations of v1

* **Coarse connectivity check.** A coastal-county allowlist
  (`CA_TIDAL_COUNTIES` in `cal_resilience/hazards/sea_level_rise.py`)
  short-circuits facilities in non-tidal counties — Imperial,
  Coachella-side Riverside, and the rest of inland California — to
  `not_exposed` regardless of elevation, since they are
  hydrologically disconnected from the Pacific even when elevations
  are low (Imperial Valley sits below MSL but is not tidally affected).
  Within tidal counties, however, the framework still has no
  sub-county connectivity check: a facility at 4 ft elevation a
  kilometre inland of the coast behind a 6 ft levee is treated the
  same as one at 4 ft on an exposed pier. v0.2 should replace the
  county-level gate with a proper distance-to-tidal-water layer
  (NOAA mean-higher-high-water coastal mask + Delta tidal-zone
  polygon) so partial-coastal counties resolve per-facility.
* **No tidal datum correction.** OPC reports above year-2000 *mean*
  sea level (MSL). EPQS / DEM elevations are typically referenced to
  NAVD88, which differs from MSL by a station-specific offset (1–2
  ft on the California coast). The v1 model ignores the offset; the
  buffered threshold absorbs the resulting slop. A site-specific
  Class 2/3 study would correct.
* **No subsidence.** Several California regions (the Sacramento-San
  Joaquin Delta most notably) are subsiding at meaningful rates;
  Foster City has lost ~1 ft to subsidence since 1980. OPC's gauge
  records include subsidence implicitly, but the projections are
  applied uniformly across California. A real study would add a
  subsidence term per facility.
* **No wave runup or wind setup.** The 3 ft buffer is a single
  catch-all for surge + waves + setup. A breaker zone facility on the
  open coast might need 6 ft; a building deep inside SF Bay needs
  closer to 1 ft.
* **EPQS as default.** The fallback path issues one HTTPS GET per
  cache miss. For portfolios over a few hundred facilities, prefer
  downloading a bounding-box DEM via USGS 3DEP and pointing
  `OpcSlrSource(dem_path=…)` at it.

### Future indicators we will add

* **Tidal-flood frequency.** Days/year with high tide above ground
  elevation, a metric the NOAA `nuisance flooding` literature uses.
  OPC publishes a derived projection.
* **Coastal-erosion exposure.** USGS publishes a separate hazard
  product (`Coastal Storm Modeling System / CoSMoS`) for shoreline
  retreat under sea-level rise scenarios. A future indicator could
  ingest this for cliff-top facilities.
* **Saltwater intrusion to groundwater wells.** Some inland facilities
  rely on aquifers vulnerable to saline intrusion at coastal
  boundaries; the USGS California Water Science Center publishes
  saltwater-intrusion projections.

## References for further reading

* Ocean Protection Council (2024), *State of California Sea-Level Rise
  Guidance: 2024 Science and Policy Update*. The reference document.
* IPCC AR6 WG1, Chapter 9 ("Ocean, Cryosphere, Sea Level Change") —
  the underlying science.
* Sweet et al. (2022), *Global and Regional Sea Level Rise Scenarios
  for the United States*, NOAA Technical Report NOS 01.
* DeConto & Pollard (2016), *Contribution of Antarctica to past and
  future sea-level rise*, Nature — the basis for the High track's
  ice-sheet-instability tail.

## Sources

* OPC SLR Guidance (2024):
  <https://opc.ca.gov/sea-level-rise/>
* NOAA Tides and Currents (tide-gauge records used as the OPC reference epoch):
  <https://tidesandcurrents.noaa.gov/>
* USGS Elevation Point Query Service:
  <https://epqs.nationalmap.gov/v1/json>
* USGS 3D Elevation Program (downloadable DEM tiles):
  <https://www.usgs.gov/3d-elevation-program>
* USGBC, *LEED v5 BD+C Climate Resilience Assessment Template*.
