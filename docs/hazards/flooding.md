# Flooding — domain background

This is the climate-science companion to
[`cal_resilience/hazards/flooding.py`](../../cal_resilience/hazards/flooding.py)
and the
[walkthrough notebook](../../notebooks/10_flooding_walkthrough.ipynb).
The data source is the FEMA National Flood Hazard Layer (NFHL),
clipped to California; see
[`methods/fema_nfhl_acquisition.md`](../methods/fema_nfhl_acquisition.md)
for how the layer is acquired (it lands in `data/interim/fema_nfhl/`, which
is not tracked).

## The V vs A distinction

FEMA NFHL classifies flood-prone land into **Special Flood Hazard
Areas (SFHAs)** and non-SFHAs. Within SFHAs there are two
fundamentally different physical drivers, and the v0.1 hazard reports
them separately:

* **Coastal V zones (V, VE, V1-V30)** — Coastal High Hazard Areas
  driven by **storm surge**, **wave action**, and **coastal
  erosion**. Velocity-induced damage from breaking waves dominates.
  The engineering response is fundamentally structural: building
  elevation above design flood elevation (DFE), breakaway walls
  below DFE, deep pile foundations driven below scour depth, no
  enclosed below-DFE space.
* **Riverine A zones (A, AE, AH, AO, AR, A99, A1-A30)** —
  river-flooding, lake inundation, and sheet-flow on alluvial fans.
  Slow-rise inundation dominates; wave action is minimal. The
  engineering response is site- and MEP-focused: site drainage,
  finished-floor elevation above DFE, floodproofing of mechanical
  / electrical / plumbing systems, sealing of below-DFE openings.
  AO is sheet flow; AH is shallow ponding; AR is post-restoration
  protected; A99 is currently protected by under-construction
  flood control.

The interventions don't transfer. A V-zone facility upgraded with
breakaway walls and a pile foundation is still vulnerable to slow
inundation if it's also in an A zone. A reviewer flagged "high"
under flooding needs to know which physical driver triggered the
flag to commission the appropriate Class 2 study.

## What it means for buildings

A facility flagged `high` on the **coastal V/VE indicator** faces
storm surge and wave loading. The Class 2 follow-up examines:

- Building elevation above DFE per FEMA Technical Bulletin 2.
- Foundation type — pile vs. mat — and scour-depth analysis.
- Below-DFE space treatment (breakaway walls, parking, storage).
- Building envelope wave-resistance.
- Coastal evacuation route resilience.

A facility flagged `high` on the **riverine A/AE indicator** faces
slow-rise inundation. The Class 2 follow-up examines:

- Finished-floor elevation versus mapped Base Flood Elevation
  (BFE) — Tier 2's `finish_floor_elevation_navd88_feet` field.
- Below-grade equipment vulnerability (basement HVAC, electrical
  rooms, IT closets).
- Site drainage capacity, particularly stormwater outfall during
  flood events.
- Operational redundancy: backup facility designation, evacuation
  capacity for detained populations.

Tier 2 fields specifically designed to make these flooding
columns more granular than at-point-in-polygon are listed in
[`docs/architecture/tier_2_schema.md` §Section 4](../architecture/tier_2_schema.md).
v0.2 will consume them when present.

## California's coastal V-zone reality

California has limited V-zone coverage compared to the Atlantic
and Gulf coasts. **Pacific storms generally don't drive the
storm-surge volumes that V zones are mapped against** — the
Pacific lacks the warm-water hurricane regime and the broad
continental shelf that amplifies surge on the Eastern Seaboard.
Most California coastal flooding is **wave-runup and
erosion-driven**, not surge-driven, and is mapped under different
methodologies (CGS coastal cliff retreat layer; OPC SLR guidance;
USGS CoSMoS coastal erosion projections — none of which are part
of FEMA NFHL).

The California V zones that do exist concentrate in localised
shoreline pockets:

* San Francisco Bay shoreline (mostly VE on bay frontage rather
  than open-Pacific coast).
* Stinson Beach, Bolinas (Marin coast).
* Newport Beach, Huntington Beach, Long Beach (Orange / LA county
  coastal plain).
* Parts of San Diego County coast (Mission Beach, La Jolla
  Shores, Imperial Beach).

The acquired California NFHL has 1,407 V-prefix polygons (mostly
VE) versus 43,553 A-prefix polygons — a ~31:1 riverine-to-coastal
ratio.

## Why the courthouse portfolio shows few V flags

Courthouses are downtown civic facilities, sited inland of any V
zone. Of the eight prototype facilities none trigger the V/VE
indicator. Two trigger the riverine A indicator: Catalina
Courthouse (AE zone covers Avalon's harborfront and the drainage
behind it) and Tahoe City Courthouse (A zone covers the
lakeshore). Both are real flood exposures.

The other six prototype facilities — SF Civic Center, Sacramento
Juvenile, Riverside Family Law, Sonoma Hall of Justice, El Dorado
Main, San Diego Juvenile — sit in non-SFHA areas (zone X). For
the v0.1 indicator they score `low`.

## Limitations

* **Horizon invariance.** FEMA NFHL is **current-state mapping**.
  Climate-driven changes to flood frequency / intensity (more
  atmospheric rivers driving riverine A; sea-level rise expanding
  coastal V) are not reflected. The framework's separate
  `sea_level_rise` hazard captures the SLR-driven coastal piece.
  The continuous-precipitation indicator that would address the
  riverine intensification gap is deferred to v0.2 per
  [proposal 0003 v2](../proposals/0003-future-weather-library-and-site-screening.md).
* **Polygon-only, no depth.** A V or A flag tells you the
  facility is inside an SFHA; it does not tell you the depth or
  velocity at the design event. STATIC_BFE is preserved in the
  GeoParquet but the v0.1 indicator does not consume it.
* **NFHL coverage gaps.** Some California counties have older
  effective NFHL panels (1980s-2000s vintage) that haven't been
  refreshed. Recent climate-driven flood events may be excluded
  from the still-effective mapping.
* **One feature dropped at acquisition time.** OBJECTID
  23180704 returned HTTP 500 from FEMA's REST endpoint even for
  single-id queries; the recorded California polygon count is
  44,960 of 44,961.

## How this maps to LEED v5

LEED v5 lists flooding as one of the 16 climate-resilience
hazards. The framework populates the four Class 1 columns
(Current, Service Life, Exposure, Risk) from the worst-of of the
two indicators; columns 5-7 (Sensitivity, Adaptive Capacity,
Potential Impact) emit the v0.1 placeholder until Tier 2
building-detail data is available
(see [`docs/scope.md`](../scope.md)). With Tier 2 in hand,
sensitivity scales with operational pattern (24/7 jails are more
flood-sensitive than business-hours offices) and adaptive
capacity scales with floodproofing and building-elevation
interventions.

## References

* FEMA, *National Flood Hazard Layer (NFHL)*. Federal Emergency
  Management Agency. https://www.fema.gov/flood-maps/national-flood-hazard-layer
  Public domain (US federal government work).
* FEMA Technical Bulletin 2 — *Flood Damage-Resistant Materials
  Requirements*.
* FEMA Technical Bulletin 9 — *Foundation Walls in Coastal SFHA*.
* California Department of Water Resources, *Atlas of California
  Flood Hazards*, 2023 update.
* OPC (2024), *State of California Sea-Level Rise Guidance* — for
  the SLR component the framework's `sea_level_rise` hazard
  picks up.
