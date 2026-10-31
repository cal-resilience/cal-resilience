# Prototype run 004 — Round 1 complete (five hazards × eight facilities)

**Date:** 2026-04-25
**Branch:** main
**Workbook:** `data/processed/prototype_run_v4_round1_complete.xlsx`
**Script:** `scripts/run_prototype_pipeline_v4.py`

This is the first end-to-end run with all five Round-1 hazards
implemented. The framework now covers three of the four canonical
shapes the LEED v5 climate-resilience template demands:

| Pattern | Reference module | Indicator example |
|---|---|---|
| **A — continuous-ensemble** | `extreme_heat.py` | `days_above_threshold` with 62-member LOCA2 ensemble |
| **B — deterministic-categorical** | `wildfire.py` | `fhsz_class` (4 classes); plus the `multi_ring_exposure` numerical indicator (also categorical-deterministic underneath) |
| **C — deterministic-spatial** | `sea_level_rise.py`, `tsunami.py`, `landslides.py` | `exposure_at_2050`, `in_tsunami_hazard_area`, `susceptibility_class` |

Pattern A's hazards are the ones that drive most of the future-horizon
variation; pattern B and C are the spatial filters that pick out
"is this facility *in* a fire-prone / tsunami / landslide / coastal
zone today?".

## Portfolio

The eight prototype facilities are unchanged from runs 002 and 003:

| bldg_id | name | county | profile |
|---|---|---|---|
| 38-A1 | Civic Center Courthouse | San Francisco | cool coastal bay |
| 34-C2 | Juvenile Courthouse | Sacramento | central valley hot |
| 19-AA1 | Catalina Courthouse | Los Angeles | socal coastal urban (island) |
| 33-A1 | Family Law Court | Riverside | inland desert |
| 31-F1 | Tahoe City Courthouse | Placer | sierra alpine |
| 49-A1 | Hall of Justice | Sonoma | coastal range mid-elevation |
| 09-A1 | Main St. Courthouse | El Dorado | foothills sierra |
| 37-E1 | Juvenile Court | San Diego | socal coastal urban |

These were selected by `scripts/select_prototype_facilities.py` to
sample California's hazard regimes; the selection is *deliberately*
biased toward facilities likely to score `medium` or `high` on at
least one hazard so the framework's validation surface is meaningful.

## Service-life headline scores

| bldg_id | extreme_heat | wildfire | sea_level_rise | tsunami | landslides |
|---|---|---|---|---|---|
| 38-A1 (SF) | medium | low | low | **high** | low |
| 34-C2 (Sac) | **high** | low | low | low | low |
| 19-AA1 (Catalina) | **high** | **high** | low | **high** | low |
| 33-A1 (Riverside) | **high** | low | low | low | low |
| 31-F1 (Tahoe) | **high** | **high** | low | low | low |
| 49-A1 (Sonoma) | **high** | medium | low | **high** | low |
| 09-A1 (El Dorado) | **high** | **high** | low | low | low |
| 37-E1 (SD) | **high** | **high** | low | **high** | low |

`high` is bolded. Eight facilities × five hazards = 40 cells; 17
land at `high`, 2 at `medium`, 21 at `low`. The framework
discriminates: every facility is `high` on at least one hazard;
none scores `high` on all five.

## What the new hazards add to the picture

### Sea-level rise — all `low`

The SLR hazard returns `low` for all eight facilities at end-century
under OPC Intermediate-High + 3 ft surge buffer. The lowest-elevation
facility is Catalina at ~12 ft, which sits comfortably above the
buffered 7.1 ft 2100 threshold. SF Civic Center, despite its
geographic prominence, is at ~70 ft elevation; San Diego Juvenile
Court is at ~363 ft.

This is a **legitimately negative result**, not a missing-data
artefact. California courthouses sited in the 1960s–2000s were rarely
built at literal sea level — even Catalina's Avalon Courthouse is on
a hillside above the harbor, not at the harbor. Other state facilities
are not in this prototype eight; for portfolios with
genuine coastal-zero-foot facilities (port admin buildings,
fish-and-game stations, harbour patrol) this hazard would carry
the run.

### Tsunami — coastal/bay facilities flag `high`

Four of the eight pick up `high`: SF Civic Center, Catalina, San
Diego Juvenile, and Sonoma Hall of Justice. The Sonoma result is the
most surprising — Santa Rosa is well inland from the open coast —
but the CGS 2022 layer extends up the Russian River drainage to the
~38°27′N latitude that contains Hall of Justice. That's
methodologically correct: the layer is a *planning envelope* that
reaches up low-lying riverine valleys, not a strict
mean-water-line product.

The four inland facilities (Sacramento, Riverside, Tahoe, El
Dorado) are unambiguously `low`.

### Landslides — all `low` (with caveats)

All eight courthouses return MS58 class 0 (`low`). This is **not**
a missing-data artefact — California courthouses are built in flat
valleys or urban plats, well off the steep terrain that dominates
landslide susceptibility. The walkthrough notebook supplements the
prototype eight with three reference points from California
landslide history:

| Reference point | MS58 class | Bucket |
|---|---:|---|
| Mud Creek (2017 Big Sur slide) | 10 | very_high |
| La Conchita (2005 Ventura slide) | 10 | very_high |
| Portuguese Bend, Palos Verdes | 9 | very_high |

so the hazard's calibration against textbook California landslide
sites is documented. The framework correctly distinguishes
courthouse parcels (low) from the steeper terrain that surrounds
many of them.

A v2 landslide hazard would add a **shallow earthflow / post-fire
debris flow** indicator that mixes the MS58 raster with
Cal-Adapt-projected extreme precipitation (a wet atmospheric river
on a freshly burned hillside is the recipe behind 2018 Montecito).
That would push some facilities into medium/high *because of climate
change*, not because of geography — the natural complement to MS58's
deterministic baseline.

## Performance — five hazards still cheap

```
cold: 7.8s
warm: 5.0s
```

For 8 facilities × 5 hazards × 3 horizons (120 indicator-horizons),
the warm run averages **42 ms per indicator-horizon**. The dominant
cost is `extreme_heat` (Cal-Adapt cell-level cache; ~300 ms per
facility-horizon when warm). The four deterministic-spatial / -categorical
hazards together add roughly **600 ms** to the per-facility budget on
a warm cache:

* wildfire — ~80 ms (point + multi-ring vs cached land mask)
* sea_level_rise — ~5 ms (one EPQS / DEM lookup, then cache hits)
* tsunami — ~15 ms (one point-in-polygon against ~20 polygons)
* landslides — ~120 ms first call (one HTTPS GET to CGS REST; then
  cache hits for ~0.5 ms)

For a 427-facility portfolio this implies a cold run of roughly
**three minutes** to populate every cache, and a warm-cache
re-run of roughly **one minute**. The numbers stay manageable into
the high hundreds of facilities; for thousands a parallelised
worker would help, but the prototype scale is well under that
threshold.

## Methodological highlights

* **Three deterministic-spatial reference modules** — sea-level rise,
  tsunami, and landslides — share a near-identical structure: one
  cached lookup per facility, single-or-double indicator per horizon,
  `deterministic_categorical=True`, `ensemble_agreement="robust"`.
  Each diverges only where the underlying source dictates: SLR is
  *horizon-variant* (different MSL by year), tsunami and landslides
  are *horizon-invariant*. Future hazards in this shape (liquefaction
  zones, FEMA flood zones in the existing flooding stub, Coastal
  Erosion / OCOF) can copy the pattern verbatim.

* **Schema relaxation in `ThresholdsConfig`** — `thresholds.thresholds`
  is now `dict[str, dict[str, Any]]` rather than
  `dict[str, dict[str, dict[str, Any]]]`. The relaxation lets a hazard
  park scalar tuning knobs (storm-surge buffer, OPC scenario) at the
  same level as indicator blocks. The typed `get()` method filters via
  `isinstance(raw, dict)` so scalar siblings are silently ignored at
  classification time. Discussed in commit 97bc35a.

* **EPQS fallback for SLR ground elevation.** When no DEM is
  configured, `OpcSlrSource.elevation_feet` issues one HTTPS GET per
  facility against the USGS Elevation Point Query Service, JSON-cached
  at `data/interim/elevations/epqs_cache.json`. Suitable for portfolios
  up to ~500 facilities; beyond that, downloading a USGS 3DEP raster
  is the supported alternative.

* **Canonical CGS tsunami zip.** The ArcGIS REST mirror at
  `services.gis.ca.gov/Oceans/Tsunami` consistently fails to page
  through the largest counties (Mendocino, Marin, Sonoma — each
  contains millions of vertices). The acquisition path falls back
  to the ~125 MB statewide zip
  (`conservation.ca.gov/.../CGS_Tsunami_Hazard_Area_for_Emergency_Planning.zip`)
  with a sha256 check; the `cgs_tsunami` processor unpacks it and
  writes the GeoParquet the adapter loads. Discussed in commit 4a6ed39.

* **CGS MS58 raster via REST identify.** The full MS58 raster is
  ~2 GB — too heavy for a build artefact at this scale. Instead the
  adapter samples per-facility via the ArcGIS REST `identify`
  endpoint and JSON-caches results. One HTTPS GET per cache miss.
  Discussed in commit 3735732.

## Per-cell results (selected)

Full data is in
`data/processed/prototype_run_v4_round1_complete.xlsx` (LEED
workbook, 7-dimension table per hazard per facility) and
`data/processed/prototype_run_v4_round1_complete.csv` (flat
per-cell summary). Indicator-level provenance is in
`data/processed/prototype_run_v4_round1_complete_inspect.json`.

A few representative cells:

* **SF Civic Center / extreme_heat / end_century** — service_life
  `medium` with p50 ~14 days/year above local EHT, p83 ~22 days/year.
  This is the climate-driven horizon where the bay's marine-layer
  cooling weakens enough to push days-above-EHT into the medium
  bucket. The `current_score` (1961–1990 baseline) was `low`.
* **Sacramento / extreme_heat / end_century** — service_life `high`
  with p50 ~35 days/year above local EHT. The cental valley signal
  is the strongest in the prototype set.
* **Catalina / wildfire** — at-point FHSZ=`very_high`, multi-ring
  score 0.42 → `high`. The island sees aggressive fire-country
  multi-ring exposure because most of the surrounding land is
  shrub-covered hillside.
* **Tahoe / wildfire** — at-point FHSZ=`very_high`, multi-ring
  score 0.93 → `high`. Sierra fuel and slope dominate every ring.

## Next steps

1. **Round 2 hazards.** The remaining six stubs — extreme_cold,
   drought, flooding, wildfire_smoke, earthquake, high_wind — divide
   roughly along the existing pattern boundary:
   * Pattern A (continuous-ensemble): extreme_cold, drought,
     wildfire_smoke, high_wind. Each follows the extreme_heat
     reference verbatim with a different Cal-Adapt variable
     (tasmin_count_below, SPEI_12mo / consecutive_dry_days, smoke
     PM2.5 from the Cal-Adapt smoke product, sfcWind_max).
   * Pattern C (deterministic-spatial): flooding (FEMA NFHL via
     `fema_nfhl` source — already adapted, just needs a hazard
     module), earthquake (USGS NSHM 2023). The `fema_nfhl` source
     adapter already exists and is wired through `sources.yaml`;
     the hazard module follows the tsunami template.
2. **Adaptive-capacity heuristic into the LEED writer.** The
   heuristic in `config/thresholds.yaml::adaptive_capacity_heuristic`
   is loaded and tested but not yet emitted as a column in the LEED
   workbook. Round 2 should wire it in.
3. **Combined-hazard scoring.** LEED v5 asks for an aggregate
   resilience score per facility, weighted across hazards. The
   framework's `HazardResult.risk_class=1` carries the Arup taxonomy
   marker; a follow-up should add a portfolio-level aggregator.
4. **Real LEED workbook validation.** A single completed LEED v5
   Climate Resilience Assessment template (from a reference USGBC
   project) would let us validate the workbook output structure
   end-to-end, beyond the unit-level shape tests.

The framework remains **Arup Class 1**: portfolio-screening at
moderate spatial resolution. Every output cell carries the
`risk_class=1` marker; no facility-level result should be read as a
substitute for a Class 2 site-specific study or a Class 3
engineering analysis. The notebooks (`02`–`05`) and the domain docs
in `docs/hazards/` keep that boundary visible to a reader.

### Post-scope-refactor (2026-04-25)

The 2026-04-25 scope-clarification refactor replaced the adaptive-
capacity heuristic with the `requires_site_assessment` placeholder
for LEED columns 5-7 (Sensitivity, Adaptive Capacity, Potential
Impact). Columns 1-4 (Current, Service Life, Exposure, Risk) remain
unchanged from the values reported in this document — every Class 1
service-life headline above is byte-for-byte the same after the
refactor; the framework's hazard library was not touched.

The workbook now distinguishes Class 1 evidence (columns 1-4) from
Class 2 placeholders (columns 5-7) visually: placeholder cells
render with italic mid-grey font on a light-grey fill, while
Class 1 score cells render with the existing red/yellow/green fill
based on category. A reader scanning a facility sheet sees at a
glance which cells are public-data evidence and which require
follow-up Class 2 assessment.

Risk modification was also suspended in v0.1: with sensitivity and
adaptive capacity now placeholders, the LEED conceptual model's
exposure × likelihood × consequence multiplication can't be honestly
computed, so `risk` reduces to the service-life category derived
from Class 1 hazard indicators alone. The Portfolio Summary tally
(Tsunami 4 high / 4 low; Extreme Heat 7 high / 1 medium; Wildfire
4 high / 1 medium / 3 low; SLR + Landslides all low) is therefore
identical to the per-facility service-life headlines in the table
above.

The post-refactor workbook lives at
`data/processed/prototype_run_v5_post_scope_refactor.xlsx`. See
[`docs/scope.md`](../scope.md) for the framework's stance on
assessment depth and
[`docs/architecture/tier_2_schema.md`](../architecture/tier_2_schema.md)
for the v0.2 Tier 2 implementation roadmap that will fill columns
5-7 honestly.
