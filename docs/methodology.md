# Methodology

This document describes how the Cal Resilience Framework combines the Arup
Universal Taxonomy, the LEED v5 Climate Resilience Assessment template, and
California's 5th Climate Change Assessment data into a single reproducible
pipeline for any California building portfolio. The default source is the
DGS State Property Inventory (SPI), scoped to a state agency via `--agency`;
users can also supply their own locations file via `--portfolio`.

## 1. Scoping: Arup Class 1 screening

The Arup _Universal Taxonomy for Natural Hazard and Climate Risk and Resilience
Assessments_ (2024) organises climate risk work into three progressively deeper
classes:

| Class | Scope                                                          | Spatial resolution              | Typical use                                |
|-------|----------------------------------------------------------------|----------------------------------|--------------------------------------------|
| 1     | Basic risk **screening**                                       | Portfolio-level, moderate (1-3 km) | Triage / early budget shaping              |
| 2     | Detailed site-specific **assessment**                          | Facility-level, fine (< 100 m)  | Capital project scoping, resilience plans  |
| 3     | Engineered **quantitative** / fragility study                  | Component-level                 | Structural upgrades, insurance conversations |

This framework targets **Arup Class 1** for the entire portfolio. It is
appropriate for prioritising which facilities need a Class 2 study, comparing
regions, and feeding executive-level capital planning — but it is **not** a
substitute for the engineering studies that must inform final capital decisions.

Every output produced by this package stamps the Arup Risk Class on each row so
consumers cannot misread a screening-grade result as facility-specific.

## 2. Hazard taxonomy: LEED v5 with California pruning

The LEED v5 Climate Resilience Assessment template enumerates 16 natural hazards
that a BD+C project should evaluate. For California, the materially-relevant
subset is narrower; hazards marked `ca_material: false` in `config/hazards.yaml`
(hurricanes, tornadoes, tropical cyclones, hail, winter storms at most sites)
are still enumerated so the LEED row stays structurally complete — they just
come out as NA/NA/NA.

Hazard modules live in `cal_resilience/hazards/`. Each module subclasses
`HazardAssessor` and computes one or more **indicators** from its configured
data source(s). Indicators are mapped through the calibrated thresholds in
`config/thresholds.yaml` to the LEED low/medium/high scale. The hazard-level
score for a horizon is the worst of its indicator scores.

The seven LEED columns that appear in every output workbook are:

| Column             | Definition in this framework                                                   |
|--------------------|--------------------------------------------------------------------------------|
| Current            | Baseline-horizon hazard score                                                  |
| Service Life       | End-of-design-life (usually end-century) hazard score                          |
| Exposure           | Same as Current — "is the facility exposed to this hazard today?"              |
| Sensitivity        | From a Tier 2 `FacilityDetail` record; otherwise `requires_site_assessment`    |
| Adaptive Capacity  | From a Tier 2 `FacilityDetail` record; otherwise `requires_site_assessment`    |
| Risk Rating        | Same as Service Life (no sensitivity or adaptive-capacity modification)        |
| Potential Impact   | From a Tier 2 `FacilityDetail` record; otherwise `requires_site_assessment`    |

Columns 5–7 are never inferred from era or property type; see
[`docs/methods/tier2_leed_columns.md`](methods/tier2_leed_columns.md).

## 3. Climate data: Cal-Adapt Analytics Engine (5th Assessment)

Climate indicators are read from the [Cal-Adapt Analytics
Engine](https://analytics.cal-adapt.org) data on AWS, directly from its public S3
Zarr stores (`xr.open_zarr` on `s3://cadcat/`; see
[`docs/methods/cal_adapt_data_acquisition.md`](methods/cal_adapt_data_acquisition.md)),
with the [`climakitae`](https://github.com/cal-adapt/climakitae) Python client kept
as a fallback for cases the direct path does not cover. The
engine hosts California's 5th Climate Change Assessment downscaled outputs:

* **LOCA2-Hybrid** — statistical downscaling of 15 GCMs at 3 km daily
  resolution. This is the default for long-timeseries work (heat days, CDD,
  precipitation extremes).
* **WRF** — dynamical downscaling of 8 GCMs at 3 km hourly resolution. Used
  by the California Future Weather Library (hourly weather files); no scored
  hazard reads it. High wind uses LOCA2-Hybrid daily-mean `wspeed`.

All fetches go through `cal_resilience.data_sources.cal_adapt.CalAdaptSource`,
which handles CMIP6 short-name → climakitae display-name translation, scenario
id canonicalisation, and point-bounding-box construction. Every response is
cached as NetCDF under `data/interim/cal_adapt_cache/` so re-runs are instant.

### Scenario and horizon convention

| Role        | Emission Scenario | Years       |
|-------------|-------------------|-------------|
| Baseline    | historical        | 1961–1990   |
| Mid-century | SSP3-7.0          | 2031–2060   |
| End-century | SSP3-7.0          | 2070–2099   |

SSP3-7.0 is California's recommended planning scenario for most state-agency
resilience work. SSP2-4.5 and SSP5-8.5 are supported for sensitivity testing —
override with the CLI `--scenario` flag.

## 4. Non-climate and geospatial hazards

Hazards that are not climate-driven, or that need a point-in-polygon lookup
rather than a timeseries, go through dedicated `DataSource` subclasses:

* **Wildfire** — worst of the CAL FIRE 2024 Fire Hazard Severity Zone at the
  point (SRA + LRA combined), a 0–500 m near-field score on the same zones, and
  compound fire-weather days from LOCA2-Hybrid (8 GCMs)
* **Flooding** — FEMA National Flood Hazard Layer (offline GeoParquet + live REST fallback)
* **Tsunami** — CGS 2021 tsunami hazard areas
* **Sea-level rise** — OPC 2024 projection table + USGS 3DEP DEM lookup
* **Landslides** — CGS Map Sheet 58 (deep-seated landslide susceptibility)
* **Earthquake** — USGS 2018 National Seismic Hazard Model, via the ASCE 7-22 design-parameter service

See `docs/data_sources.md` for the full list with citations and known
limitations.

## 5. Reporting format

The output workbook clones the official LEED v5 BD+C Climate Resilience
Assessment template when one is supplied; otherwise the writer falls back to a
self-contained layout. Every workbook ships with a Portfolio Summary sheet
that tallies high/medium/low risk counts by hazard across the portfolio.

Every indicator-level result carries a `source_metadata` dictionary so the
final workbook cells can be traced back to `(source, scenario, horizon,
variable, aggregation)`. That is what makes the assessment byte-for-byte
reproducible from the same inputs.

## 5.5. Geocoding providers

Every hazard in this framework requires a latitude/longitude for the facility,
so the portfolio geocoder sits in the pipeline's critical path. Three paths
resolve a facility to coordinates, in precedence order:

1. **Pre-existing coordinates.** If the ingested workbook already carries
   `latitude`/`longitude` columns, nothing is recomputed.
2. **Manual override** (`data/raw/manual_coordinates.yaml`). A human-edited
   YAML keyed on `bldg_id` that short-circuits the network. Use this for
   addresses that consistently fail a geocoder, for parcels with multiple
   valid entrances, or anywhere an analyst has hand-verified the pin against
   Google Maps / county APN data. Each entry carries a free-form `source`
   string that ends up in the facility's `geocoding_source` so the choice is
   auditable.
3. **Live geocoder call.** Two implementations ship with the framework, each
   rate-limited to one request per second so free-tier users do not hit
   provider-side limits by accident:

   | Provider | Class | When to use |
   |---|---|---|
   | **Nominatim** (OpenStreetMap) | `NominatimGeocoder` | The default. Free, no account required, unlimited in aggregate. Suitable for full-portfolio runs but has an elevated failure rate on workbook addresses with suite numbers, multi-address entries, or government-specific landmarks. |
   | **Mapbox** (v5 `/geocoding/places`) | `MapboxGeocoder` | Opt-in paid fallback. Requires `MAPBOX_TOKEN` in the environment and a Mapbox account (generous free tier, paid beyond ~100k req/mo). Generally higher success rate on the hard addresses Nominatim misses. Invoke via `cal-resilience geocode --provider mapbox ...`. |

Use Nominatim by default for the full portfolio; capture what it returns in
the Parquet cache; then promote the addresses that still failed into
`manual_coordinates.yaml` (cheapest path) or rerun only the failures
against Mapbox (faster than hand-verification at scale, but billable).
Either path ends up in the same cache, so downstream runs are indistinguishable.

## 6. Calibration and governance

Thresholds, sensitivity defaults, and adaptive-capacity heuristics are stored
in YAML, not code. Calibration decisions go through pull-request review so the
audit trail is separate from analytics changes. First-order defaults are based
on:

* CDCR 2023 Sustainability Roadmap, Table 3 (heat and precipitation bands)
* DSH 2024–25 Sustainability Roadmap (facility-class sensitivities)
* OPC 2024 Sea-Level Rise Guidance (SLR scenarios)
* ASCE 7 convention (high-wind thresholds)
* US Drought Monitor cut-offs (SPEI thresholds)

All defaults are marked `calibratable: true` or accompanied by a `# TODO:
calibrate` comment where no authoritative number was available.
