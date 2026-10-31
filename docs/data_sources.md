# External Data Sources

Every external dataset used by the framework is registered in
`config/sources.yaml` and accessed through a `DataSource` subclass under
`cal_resilience/data_sources/`. This page lists what each source provides,
how it is accessed, and the known caveats.

## Climate data

| Source                                      | Vintage | Access                            | Used for                                       |
|---------------------------------------------|---------|-----------------------------------|------------------------------------------------|
| **Cal-Adapt Analytics Engine (5th CA CCA)** | 2024    | `xr.open_zarr` direct against `s3://cadcat/` (Architecture D, default since 2026-04-30); `climakitae` retained as fallback for hourly / monthly / WRF cases | Default for all climate indicators            |
| Cal-Adapt legacy (4th CA CCA LOCA)          | 2018    | `https://api.cal-adapt.org/api/`  | Fallback / continuity with CDCR+DSH roadmaps   |

**Variables supported (LOCA2-Hybrid, Statistical downscaling):** `tasmax`,
`tasmin`, `pr`, `uas`, `vas`, `huss`, `hursmin`, `hursmax`, `wspeed`, `rsds`.

**Caveats**

* The LOCA2-Hybrid catalog is daily; hourly work requires WRF (Dynamical)
  downscaling which is 9-source instead of 15-GCM (8 GCMs plus ERA5 reanalysis).
* Under Architecture D, the first `xr.open_zarr` call resolves the per-variable
  Zarr metadata against `s3://cadcat/` (anonymous) and lazy-loads chunks on
  read; expect ~3-5 s latency on the open + 30-90 s for a 30-year point fetch
  depending on contention. Subsequent calls use the on-disk cache under
  `data/interim/cal_adapt_cache/`. The pre-D `climakitae.get_data` path
  (intake-esm catalog resolution + per-simulation S3 reads) remains
  available via `CalAdaptSource(fetch_backend="climakitae")` for hourly /
  monthly / WRF cases not yet covered by the direct path.
* Variable `display_name` matching is case- and punctuation-sensitive — the
  `VARIABLE_DISPLAY_NAMES` map in `cal_adapt.py` is the canonical translation.

## Wildfire

| Source                              | Vintage | Access                                                                                  |
|-------------------------------------|---------|-----------------------------------------------------------------------------------------|
| **CAL FIRE Fire Hazard Severity Zones** | 2024    | Shapefile / GeoJSON download; combined SRA + LRA. Cached as GeoParquet in `data/interim/`. |
| Cal-Adapt modelled burn area        | 2024    | climakitae extension (future work)                                                      |

**Caveats**

* Two responsibility areas (SRA and LRA) must be unioned before classify — a
  point can be inside an LRA High polygon but outside the SRA layer, or vice
  versa. The adapter picks the worst class among overlapping polygons.

## Flooding

| Source                              | Vintage  | Access                                         |
|-------------------------------------|----------|------------------------------------------------|
| **FEMA National Flood Hazard Layer** | current | ArcGIS REST service (live) + GeoParquet cache |

**Caveats**

* FEMA omits areas classified as Zone X (minimal risk) from the REST service.
  A missing response is functionally X — the adapter returns "X" in that case.
* NFHL coverage is uneven across counties. Rural California has large
  un-mapped areas; treat "X" with suspicion in those zones.

## Sea level rise

| Source                                                     | Vintage |
|------------------------------------------------------------|---------|
| **OPC State of California Sea-Level Rise Guidance**         | 2024    |
| USGS 3DEP 1-arcsec / NED Digital Elevation Model           | current |
| Our Coast Our Future (OCOF) coastal flooding projections   | 2023    |

**Caveats**

* The OPC 2024 Table 1 values currently shipped in
  `config/opc_slr_projections.yaml` are first-order approximations and carry a
  TODO for reconciliation against the official appendix.
* The DEM-based `is_exposed` check is a first-order screen. Storm surge, wave
  runup, and topographic connectivity to the ocean are not modelled — Class 2
  coastal-engineering studies go further.

### Building a local portfolio DEM (`CAL_RESILIENCE_DEM_PATH`)

`OpcSlrSource` reads ground elevation from a local GeoTIFF when one is
available, falling back to per-point USGS EPQS web calls only when it is not.
That per-point fetch is slow and unreliable at portfolio/whole-campus scale
(hundreds of buildings, SSL-handshake timeouts), so for anything larger than a
handful of sites you want a local DEM.

`scripts/build_portfolio_dem.py` builds one for you:

```bash
# Acquire a DEM mosaic for a portfolio's coastal facilities.
python scripts/build_portfolio_dem.py --portfolio spi --agency DSH
#   or a user file:  --portfolio ./my_sites.csv
#   or judicial branch the neutral way:
#     --portfolio spi --agency "JUDICIAL COUNCIL OF CALIFORNIA"

# Point the sea-level-rise hazard at the mosaic and assess with no EPQS calls.
export CAL_RESILIENCE_DEM_PATH=data/interim/dem/portfolio_dem.vrt
cal-resilience assess --portfolio spi --agency DSH -o out.xlsx
```

The script resolves the portfolio through the shared resolver (same
`--portfolio` / `--agency` values as `assess`), keeps only facilities in the
`CA_TIDAL_COUNTIES` coastal-connectivity set (SLR needs elevation nowhere
else), and fetches **one GeoTIFF tile per county** from the USGS 3DEP
ImageServer `exportImage` endpoint — bounding each county's facilities plus a
small buffer. One tile per county keeps the mosaic sparse instead of spanning a
single huge raster from Del Norte to San Diego. Tiles are stitched into a
`.vrt` with `gdalbuildvrt`. Resolution defaults to ~1 arc-second (30 m), capped
at `--max-px` pixels per side so a large county falls back to coarser
resolution rather than requesting an unreasonable raster. Elevation stays in
metres (3DEP default); `OpcSlrSource` converts to feet.

## Seismic and geotechnical

| Source                                       | Vintage | Access                                               |
|----------------------------------------------|---------|------------------------------------------------------|
| USGS 2018 National Seismic Hazard Model      | 2018    | ASCE 7-22 design-parameter web service              |
| USGS US Landslide Susceptibility Map         | 2022    | ScienceBase raster download (stub)                  |
| CGS California Tsunami Hazard Area maps      | 2021    | Shapefile download; GeoParquet cached               |

**Caveats**

* Earthquake and landslide adapters are stubs in v0.1 — the integration tests
  fail deliberately so a contributor pays attention when picking them up.

## Geocoding

| Source                               | Access                                 |
|--------------------------------------|----------------------------------------|
| **OpenStreetMap Nominatim**          | `https://nominatim.openstreetmap.org`  |

**Caveats**

* Nominatim's usage policy caps free clients at 1 request/second. The full
  427-facility portfolio geocodes in ~8 minutes; subsequent runs hit the
  Parquet cache instantly.

## Tier 2 HAZUS flood-loss inventory defaults

The optional Tier 2 Section 11 (`HazusFloodInventory`, issue dev#86) carries the
six structural fields the FEMA HAZUS Flood consequence engine needs for
depth-based loss estimation. The geocoded portfolio itself carries none of
them (see [`reports/sphere_loss_proto/POC_REPORT.md`](../reports/sphere_loss_proto/POC_REPORT.md)),
so `cal_resilience.portfolio.hazus_enrichment.derive_hazus_inventory` fills
each field from a Tier 1 `Facility` plus the transparent, calibratable defaults
in [`config/hazus_flood_defaults.yaml`](../config/hazus_flood_defaults.yaml).

**Every derived value is an estimate.** A defaulted field is stamped
`confidence: low` with a `"Default: …"` source; a real, field-verified Tier 2
value supersedes the default and passes through with its own confidence. No real
per-facility attribute is fabricated.

| Field | Default basis | Provenance |
|---|---|---|
| `hazus_occupancy_class` | Tier 1 `property_type` → HAZUS occupancy (Courthouse→GOV1, Office→COM4, Jail→GOV2, Warehouse/Storage→IND2; else COM1). HAZUS has no detention class → GOV2 is the documented closest fit. | `low` |
| `num_stories` | Real `building.stories_above_grade` if present, else default `2` (HAZUS 1–4 story low-rise bin). | `low` default / passes real confidence |
| `foundation_type` | Real `flood.basement_present` if present (True→`basement`, False→`slab`), else default `slab` (basements rare in CA). | `low` default / passes real confidence |
| `first_floor_height_ft` | Default `1.0` ft (HAZUS slab default, height above grade). | `low` |
| `structure_replacement_value_usd` | Gross floor area (Tier 2 record preferred, else Tier 1 `building_gross_sf`) × unit cost by occupancy — GOV `$350`, COM4 `$300`, COM1 `$250`, IND2 `$150`/sf (coarse RSMeans-style, not an AACE-class estimate). Left unset with no positive area. | `low` |
| `content_value_usd` | Structure value × HAZUS content ratio (1.0 gov/com, 1.5 industrial). Left unset with no structure value. | `low` |

Sources: FEMA HAZUS Flood Technical Manual (occupancy / foundation vocabularies,
content ratios, first-floor-height default); the unit costs are coarse
order-of-magnitude replacement costs, calibratable in the YAML. A reviewer
amends `config/hazus_flood_defaults.yaml` (and this table), not the code.

## Reference frameworks

| Source                                               | Use                                      |
|------------------------------------------------------|------------------------------------------|
| LEED v5 Climate Resilience Assessment Template       | Output layout, 16-hazard taxonomy        |
| Arup Universal Taxonomy for NH & CR 2024             | Risk Class / Resilience Class annotation |
| CDCR 2023 Sustainability Roadmap                     | Threshold calibration                    |
| DSH 2024–25 Sustainability Roadmap                   | Threshold calibration                    |
| J.P. Morgan Tipping Points (2026)                    | Scenario tail-risk framing               |
