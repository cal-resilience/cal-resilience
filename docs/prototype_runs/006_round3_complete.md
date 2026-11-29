# Prototype run 006 — Round 3: flooding hazard live

**Date:** 2026-04-25
**Branch:** main
**Workbook:** *not generated this session — combined run sequenced for after Round 4 closes*
**Slow integration test:** `tests/test_hazard_flooding.py::TestFloodingLive::test_known_v_polygon_classifies_high`

Round 3 brought the flooding hazard live against the cached FEMA NFHL
California GeoParquet. The framework is now at **9 of 11 LEED v5
California-material hazards implemented**; the remaining stubs are
`earthquake` and `wildfire_smoke`, both Round 4 deliverables.

## What landed

* **FEMA NFHL data acquisition** clipped to California's bbox and
  filtered to Special Flood Hazard Areas (`SFHA_TF='T'`). 44,960
  polygons (V=1,407, A=43,553) at
  `data/interim/fema_nfhl/nfhl_ca.geoparquet` (401 MB). One
  polygon (OBJECTID 23180704) was unfetchable from FEMA's REST
  endpoint despite multiple retry strategies — recorded count is
  44,960 of 44,961.
* **Adapter URL refresh** — the framework's `FemaNfhlSource` was
  pointing at `hazards.fema.gov/gis/nfhl/...` which returns 404
  today; corrected to `hazards.fema.gov/arcgis/...` (also fixed
  the same path in `config/sources.yaml`).
* **Flooding hazard module** with two separate boolean indicators
  (`fema_sfha_coastal_vve` for V/VE; `fema_sfha_riverine_ae` for
  A/AE/AH/AO/AR/A99), worst-of combined. Pattern B
  deterministic-categorical, horizon-invariant. The split surfaces
  the physical driver in the LEED workbook so a reviewer sees
  whether a high rating is storm-surge-driven or
  riverine-driven.
* **Walkthrough notebook + domain doc** covering the V vs A
  distinction, California's coastal-V reality (Pacific lacks the
  surge regime that drives Atlantic / Gulf V coverage), and the
  v0.1 limitations.

## Per-facility live results — eight prototype facilities

| bldg_id | name | county | FLD_ZONE | coastal_vve | riverine_ae | flooding |
|---|---|---|---|---|---|---|
| SITE-07 | SF Civic Center | San Francisco | X | false | false | low |
| SITE-05 | Sacramento | Sacramento | X | false | false | low |
| SITE-02 | Avalon (Catalina) | Los Angeles | **AE** | false | **true** | **high** |
| SITE-04 | Riverside (downtown) | Riverside | X | false | false | low |
| SITE-03 | Tahoe City | Placer | **A** | false | **true** | **high** |
| SITE-08 | Santa Rosa | Sonoma | X | false | false | low |
| SITE-01 | Placerville | El Dorado | X | false | false | low |
| SITE-06 | San Diego (Linda Vista) | San Diego | X | false | false | low |

Two of eight prototype facilities trigger the riverine indicator:

* **Avalon (Catalina) (SITE-02)** lands in an **AE zone** that covers
  Avalon's harborfront and the drainage behind it. The harbor itself is
  the obvious flood pathway for a small island town.
* **Tahoe City (SITE-03)** lands in an **A zone** that covers
  the Lake Tahoe shoreline. Lake-rim buildings are exposed to lake
  inundation during high-water events.

Both flags are real and consistent with the operational reality of
their sites. **Zero facilities trigger the coastal V/VE indicator**
— this is consistent with California's coastal-V reality (limited V
coverage outside specific shoreline pockets; the prototype sites are
civic-center sited, not oceanfront).

## Reference-point validation

`tests/test_data_source_fema_nfhl.py::TestOfflineParquetReferencePoints`
validates the offline path against five known California polygons:

| Reference point | Coordinates | FLD_ZONE | Expected |
|---|---|---|---|
| VE polygon near Newport Beach | 33.591, -117.876 | VE | VE |
| VE polygon near Stinson Beach | 37.900, -122.651 | VE | VE |
| A polygon in Sacramento basin | 38.426, -121.610 | A | A |
| A polygon near LA River corridor | 33.845, -118.282 | A | A |
| Sacramento State Capitol (inland) | 38.577, -121.494 | X | X |

All five pass. The reference coordinates are centroids of actual
polygons in the cached layer (sampled at acquisition time) so the
tests deterministically pass regardless of polygon-shape edge
cases that arbitrary lat/lon points often miss.

## Why no combined-run workbook this session

The Round 3 prototype-run report is documentation-only by explicit
sequencing decision: producing an incremental 9-hazard combined
workbook now would be wasted effort against producing a single
11-hazard combined workbook after Round 4 closes. The Cal-Adapt
fetch budget that constrained Round 2's combined run remains in
play — fresh-cache fetches dominate wall-clock through climakitae's
S3 access path; a comprehensive combined run requires a prefetched
cache per
[`docs/runbook/full_portfolio_prefetch.md`](../runbook/full_portfolio_prefetch.md).

The flooding hazard itself is fast — the GeoParquet loads in 0.7 s
and per-facility queries are sub-millisecond. So flooding is **not**
the bottleneck for any combined run; it is bundled into the Round 4
sequencing decision because that's where the all-hazards artifact
naturally lands.

## Limitations carried forward to Round 4

* **Horizon-invariance.** FEMA NFHL is current-state mapping. The
  v0.2 continuous-precipitation indicator (proposal 0003 scope)
  closes the riverine-intensification gap. The framework's
  separate `sea_level_rise` hazard already captures the
  SLR-expanding-coastal-V piece.
* **Polygon-only.** No depth or velocity at the design event
  reaches the v0.1 indicator. STATIC_BFE is preserved in the
  GeoParquet for v0.2 use.
* **One feature dropped.** OBJECTID 23180704 returns HTTP 500
  even individually. Recorded at-acquisition; rare-edge polygon
  unlikely to overlap any specific facility coordinate.
* **Coverage vintage.** Some California counties have older
  effective NFHL panels. A v0.3 refresh would re-acquire when
  FEMA publishes a new vintage.

## Next steps

* **Round 4** — `earthquake` (USGS NSHM 2023; Pattern B
  point-in-polygon similar to landslides) and `wildfire_smoke`
  (Cal-Adapt PM2.5 wildfire-smoke product; Pattern A
  continuous-ensemble similar to extreme_heat). After Round 4 the
  framework is feature-complete for v0.1 across all 11 LEED v5
  California-material hazards.
* **Combined warm-cache prototype run 007** sequenced after Round 4
  closes. A single 11-hazard × 8-facility × 3-horizon workbook
  rather than incremental artifacts after each round.
