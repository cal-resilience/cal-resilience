# Tier 2 schema — building-detail data for Class 2 assessment

This document specifies the Tier 2 building-detail schema that lets
Cal Resilience populate LEED v5 columns 5-7 (Sensitivity, Adaptive
Capacity, Potential Impact) honestly. It is the v0.2 plan; v0.1
ships with placeholder values for those columns and the schema in
this document drives the v0.2 implementation.

The Class 1 / Class 2 boundary the framework respects is documented
in [`docs/scope.md`](../scope.md). This document complements that one
by saying *how* the framework will move from Class 1 to Class 2 work
on a per-facility basis when Tier 2 data is available.

## Architecture overview

The framework uses a **two-tier data model**:

* **Tier 1** is the existing `Facility` model
  ([`cal_resilience/portfolio/schema.py`](../../cal_resilience/portfolio/schema.py)).
  It carries portfolio metadata: `bldg_id`, `bldg_name`, address,
  city, county, `property_type`, `construction_year`, lat/lon, and
  geocoding provenance. Tier 1 data is what the portfolio's
  property-list spreadsheet contains.

* **Tier 2** is the new `FacilityDetail` model, specified here, with
  v0.2 implementation. It carries building-level characteristics:
  envelope properties, mechanical systems, operational patterns,
  retrofit history, resilience interventions. Tier 2 data lives in
  whatever record system the portfolio owner maintains — capital
  planning, O&M, security, business continuity. The framework does
  not generate Tier 2 data; it ingests it.

Tier 1 and Tier 2 join by `bldg_id` (`Facility.bldg_id` ↔
`FacilityDetail.bldg_id`). A Tier 2 record is **optional and
partial**: facilities can have zero, some, or all fields populated.
Each populated field carries metadata:

* `source` — where the value came from (e.g. "AECOM 2023 condition
  assessment, p.42"; "owner FMS 2024-Q3"; "manual inspection,
  2026-03-15")
* `last_updated` — ISO date the source was last refreshed
* `last_reviewed_by` — name/role of the person who last verified
  the value
* `confidence` — `high` / `medium` / `low` / `unknown`

Hazard scoring uses whatever Tier 2 fields are available and
produces a best-available assessment with provenance surfaced to
the LEED output. The pattern is parallel to the framework's
ensemble-uncertainty work: explicit propagation of confidence
through assessment, surfaced to the reader rather than hidden
behind defaults.

## Storage convention

Tier 2 data lives **outside the framework repo** for the same
reasons a portfolio property list does: it may be operationally
sensitive (security, capital planning), and it varies by portfolio.

The framework reads Tier 2 records from a directory specified by the
`CAL_RESILIENCE_DETAILS_DIR` environment variable. The convention
is **one YAML file per facility, named by `bldg_id`**:

```
$CAL_RESILIENCE_DETAILS_DIR/
  38-A1.yaml
  34-C2.yaml
  19-AA1.yaml
  ...
```

For a 423-facility reference portfolio, this directory would contain
up to 423 files. A facility with no file is treated as having an empty
Tier 2 record; the LEED row falls back to `requires_site_assessment`
for columns 5-7.

The YAML format mirrors the section structure below. Each populated
field is either a scalar (with implicit `confidence: medium` and the
source's `last_updated` carried at the section level) or a mapping
with explicit per-field provenance:

```yaml
bldg_id: 38-A1
last_updated: 2026-01-15
last_reviewed_by: "Facilities FMS, J. Smith"

building_general:
  stories_above_grade: 4
  stories_below_grade: 1
  last_major_renovation_year:
    value: 2014
    source: "capital projects 2014-12"
    confidence: high

operational:
  operational_pattern: court_hours
  serves_detained_populations: false
  business_continuity_plan_exists:
    value: true
    last_review_date: 2024-09-01
    confidence: high
```

## Field inventory

Ten structural sections. For each field: name, type, units (if
applicable), description, source conventions, inference rules (when
a value is plausibly derivable from Tier 1 with low confidence), and
references to relevant standards.

### Section 1 — Building characterization (general)

Fields describing the building as a whole, feeding all hazard
assessments.

| Field | Type | Description / source convention |
|---|---|---|
| `building_footprint_geojson` | Polygon | Building footprint in WGS84. Source: county assessor parcel data, on-site survey, or owner CAD. Used for ring-overlap calculations and for distinguishing building from parcel. |
| `stories_above_grade` | int | Above-grade stories. Source: original drawings, assessor data. |
| `stories_below_grade` | int | Basement / sub-grade stories. Critical for flood and SLR assessment. |
| `building_height_category` | enum (`low_rise` / `mid_rise` / `high_rise`) | Per Arup 2024 taxonomy. Inferable from `stories_above_grade` (low ≤ 3, mid 4-7, high ≥ 8). |
| `last_major_renovation_year` | int | Year of last gut renovation. Distinct from `construction_year`. |
| `construction_type_ibc` | enum (`Type I` / `II` / `III` / `IV` / `V`) | International Building Code construction type. **Inferable** from era and `property_type` with `confidence: low`. |
| `risk_category_asce_7` | enum (`II` / `III` / `IV`) | ASCE 7 risk category for design-load determination. **Inferable** from `property_type` (Jail → IV, Courthouse → III, Office → II). |
| `lateral_system_type` | enum (`moment_frame` / `braced_frame` / `shear_wall` / `wood_frame_diaphragm` / `urm` / `unknown`) | Lateral force-resisting system. **Inferable with low confidence** from era. |
| `foundation_type` | enum (`spread_footing` / `mat` / `pile` / `caisson` / `unknown`) | Source: structural drawings or geotechnical report. |
| `site_class_asce_7` | enum (`A` / `B` / `C` / `D` / `E` / `F`) | Site soil class. Source: site-specific geotechnical study; default to `D` if unknown is the ASCE 7 convention. |

### Section 2 — Operational sensitivity

Supports LEED column 5 (Sensitivity). Operational data has
**portfolio-specific provenance**: for a judicial-branch portfolio it
is court-administration records; for hospitals it is hospital-system
data; for REITs it is tenant data. The schema is portfolio-agnostic;
the acquisition path varies by owner.

| Field | Type | Description |
|---|---|---|
| `operational_pattern` | enum (`24_7` / `business_hours` / `court_hours` / `mixed`) | Hours of operation. Drives heat-event sensitivity (a 24/7 facility with no AC is acutely sensitive; a closed-on-weekends facility is less so). |
| `serves_detained_populations` | bool | Jails, juvenile detention, holding facilities. Heightens sensitivity for any hazard with evacuation difficulty. |
| `serves_vulnerable_populations` | bool | Family courts, children's services, mental health facilities. |
| `peak_daily_occupancy` | int | Headcount. Source: facility log, security records. |
| `essential_services_classification` | enum (`emergency_response` / `judicial_continuity` / `administrative` / `support`) | Per LEED v5 Risk Category and Cal OES essential services. |
| `critical_data_systems_present` | bool | Hosts case management systems, evidence storage, security operations. |
| `business_continuity_plan_exists` | bool + `last_review_date` | A current BCP raises adaptive capacity; a missing or stale BCP lowers it. |
| `backup_facility_designated` | bool | Whether operations can be redirected to another facility during a hazard event. |

### Section 3 — Earthquake-specific

| Field | Type | Description |
|---|---|---|
| `liquefaction_zone_status` | enum (`outside` / `inside` / `unknown`) | Per CGS Seismic Hazards Mapping Program. Layer name: "Liquefaction Zones". |
| `surface_fault_rupture_zone_status` | enum (`outside` / `inside_ap_zone` / `unknown`) | Per California Alquist-Priolo Earthquake Fault Zone Act. |
| `seismic_design_code_year` | int | Year of governing seismic design code. **Inferable** from `construction_year` and `last_major_renovation_year`. |
| `asce_41_evaluation_status` | enum (`none` / `tier_1` / `tier_2` / `tier_3`) | ASCE 41 seismic evaluation depth completed. |
| `asce_41_performance_level` | enum (`operational` / `immediate_occupancy` / `life_safety` / `collapse_prevention` / `unknown`) | Documented post-event performance target. |
| `seismic_retrofit_completed` | bool + year + scope | Retrofit history. |
| `non_structural_bracing_status` | enum (`compliant` / `partial` / `none` / `unknown`) | ASCE 41 §13 nonstructural bracing of mechanical / electrical / plumbing. |

### Section 4 — Flood and SLR

| Field | Type | Description |
|---|---|---|
| `finish_floor_elevation_navd88_feet` | float | **Most important Tier 2 flood field.** Surveyed FFE in NAVD88. Source: as-built survey or LiDAR-derived. |
| `basement_present` | bool | Drives flood vulnerability when FFE is high but basement equipment is below grade. |
| `critical_equipment_elevation_feet` | float | Elevation of switchgear, transformers, IT systems above NAVD88. |
| `flood_proofing_measures` | list | Dry/wet floodproofing, levees, deployable barriers, sump systems. |
| `distance_from_floodway_feet` | float | Per FEMA NFHL floodway boundary. |
| `stormwater_management_design_return_period_years` | int | Design return period for on-site drainage (typical: 10, 25, 100). |

### Section 5 — Wildfire

| Field | Type | Description |
|---|---|---|
| `wui_classification` | enum (`urban` / `interface` / `intermix` / `outside_wui`) | Wildland-Urban Interface category per CAL FIRE / Forest Service. |
| `chapter_7a_compliant` | bool | California Building Code Chapter 7A WUI compliance. **Inferable false** for buildings constructed before 2008 globally. |
| `roof_class` | enum (`A` / `B` / `C` / `unrated`) | Roof fire-resistance class. Class A is required for WUI buildings post-2008. |
| `eaves_construction` | enum (`enclosed` / `open` / `unknown`) | Open eaves accumulate embers. |
| `vent_screening` | enum (`ember_resistant` / `mesh_only` / `none` / `unknown`) | Vent screening per CBC §7A. |
| `exterior_cladding_fire_resistance` | enum (`noncombustible` / `ignition_resistant` / `combustible` / `unknown`) | Wall cladding category. |
| `defensible_space_zone_0_compliant` | bool | 0-5 ft non-combustible immediate zone (per AB 3074). |
| `defensible_space_zone_1_compliant` | bool | 5-30 ft "lean clean and green" zone. |
| `defensible_space_zone_2_compliant` | bool | 30-100 ft reduced-fuel zone. |
| `last_vegetation_management_year` | int | Most recent dated defensible-space maintenance. |
| `fire_response_time_minutes` | int | Nearest CAL FIRE / municipal fire engine response time. |

### Section 6 — Heat and cold

| Field | Type | Description |
|---|---|---|
| `wall_insulation_r_value` | float | Wall assembly R-value. **Inferable** from era and Title 24 vintage with `confidence: low` (pre-1978: ~R-7; 1978-2008: ~R-13; post-2008: ~R-19). |
| `roof_insulation_r_value` | float | Roof assembly R-value. **Inferable** similarly. |
| `glazing_type` | enum (`single` / `double_clear` / `double_lowE` / `triple_lowE`) | Window assembly. |
| `glazing_u_value` | float | Window U-value (Btu/hr·ft²·°F). |
| `window_to_wall_ratio` | float | Glazing area / wall area. |
| `building_envelope_ach50` | float | Air leakage at 50 Pa pressurization. |
| `hvac_system_type` | enum (`central_vav` / `package_rtu` / `chiller_boiler` / `vrf` / `radiant_hydronic` / `none` / `mixed` / `unknown`) | Mechanical system family. |
| `hvac_age_years` | int | Years since major HVAC replacement. |
| `hvac_remaining_useful_life_estimate` | int | Years to expected next replacement. |
| `cooling_capacity_redundancy` | enum (`n` / `n_plus_1` / `2n` / `unknown`) | Redundancy class for critical cooling. |
| `passive_cooling_features` | list (e.g. `operable_windows`, `night_purge`, `thermal_mass`, `external_shading`) | Reduce mechanical-cooling dependence. |
| `heating_system_type` | enum | Mechanical heating family. |
| `humidity_control_capability` | enum (`none` / `dehumidification_only` / `full_rh_control`) | Important for archive / evidence storage. |

### Section 7 — Power and water resilience

| Field | Type | Description |
|---|---|---|
| `backup_generator_present` | bool + capacity_kw + runtime_hours + fuel | Emergency generator capacity, fuel type (diesel / NG / propane), and runtime at full load. |
| `solar_pv_installed` | bool + capacity_kw | Rooftop PV. |
| `battery_storage_present` | bool + capacity_kwh | Battery energy storage. |
| `microgrid_capable` | bool | Capability to island from the grid. |
| `potable_water_storage_gallons` | int | On-site potable storage. |
| `greywater_or_rainwater_systems` | bool + capacity_gallons | On-site water reuse. |

### Section 8 — Operations and maintenance capability

| Field | Type | Description |
|---|---|---|
| `dedicated_facilities_staff` | bool | On-site facilities staff vs. on-call only. |
| `building_management_system_sophistication` | enum (`none` / `basic_thermostat` / `programmable` / `bms_with_analytics` / `digital_twin`) | BMS depth. |
| `commissioning_status` | enum (`none` / `original_only` / `recent_recomissioning`) | Last commissioning event. |
| `maintenance_budget_per_sf_per_year_usd` | float | Annual maintenance budget per square foot. |
| `last_major_capital_improvement_year` | int | Most recent capital project. |
| `energy_audit_completed` | bool + year + level | ASHRAE Level 1/2/3 audit. |

### Section 9 — Insurance and incident history

| Field | Type | Description |
|---|---|---|
| `current_insurance_status` | enum (`fully_insured` / `partial` / `self_insured` / `uninsured` / `unknown`) | Coverage class. |
| `prior_climate_or_hazard_incidents` | list of `{date, type, downtime_hours, cost_usd, narrative}` | Site-specific incident history. The most powerful predictor of future incidents. |
| `lessons_learned_implemented` | list | Mitigations adopted in response to past incidents. |

### Section 10 — Resilience interventions (Class 2 resilience)

List of proposed or implemented resilience interventions per
facility. Each entry:

| Field | Type | Description |
|---|---|---|
| `intervention_id` | str | Stable id for tracking through PR cycles. |
| `intervention_type` | enum (`hardening` / `redundancy` / `relocation` / `procedural` / `policy`) | Intervention class. |
| `target_hazard` | str | Hazard id from `config/hazards.yaml`. |
| `status` | enum (`proposed` / `funded` / `under_construction` / `complete` / `rejected`) | Project status. |
| `aace_cost_class` | enum (`Class_1` / `Class_2` / `Class_3` / `Class_4` / `Class_5`) | Per AACE 56R-08 cost-estimate classification. |
| `estimated_cost_usd_low_high` | tuple(float, float) | Cost range. |
| `estimated_benefit_qualitative` | str | Narrative benefit description. |
| `estimated_avoided_loss_usd` | float | Where quantifiable. |
| `champion_identified` | bool | Whether an internal sponsor is committed. |
| `implementation_timeline_year` | int | Target completion year. |

### Section 11 — HAZUS flood-loss inventory (optional; issue dev#86)

The six structural attributes the FEMA HAZUS Flood consequence engine
needs to turn a flood-depth raster into a per-facility loss estimate.
Added as an optional, additive block (Pydantic
`HazusFloodInventory`, attr `hazus_flood`) so the portfolio can later
drive a flood-loss stage — see
[`reports/sphere_loss_proto/POC_REPORT.md`](../../reports/sphere_loss_proto/POC_REPORT.md).
This section is a **flood-loss input only**: it is isolated from the
manual/agency-verified sections 1-10 and **never drives LEED columns
5-7** (those stay detail-driven — see
[`docs/methods/tier2_leed_columns.md`](../methods/tier2_leed_columns.md)).

| Field | Type | Description |
|---|---|---|
| `hazus_occupancy_class` | enum (`gov1` / `gov2` / `com1` / `com4` / `ind2` / `res1` / `other` / `unknown`) | HAZUS specific-occupancy code selecting the depth-damage curve. |
| `num_stories` | int | Stories above grade (HAZUS low/mid/high-rise bin). |
| `foundation_type` | enum (`slab` / `basement` / `crawlspace` / `pier` / `pile` / `solid_wall` / `fill` / `unknown`) | HAZUS flood foundation — sets the basement flag. Distinct from the seismic `building.foundation_type`. |
| `first_floor_height_ft` | float | First-floor height **above grade** (ft), used in `depth_in_structure = flood_depth - first_floor_height`. Distinct from `flood.finish_floor_elevation_navd88_feet` (a NAVD88 datum elevation). |
| `structure_replacement_value_usd` | float | Structure replacement cost (`loss = damage% x value`). |
| `content_value_usd` | float | Contents replacement value. |

Every field is optional and `FieldMetadata`-wrapped like sections
1-10. A documented derivation
(`cal_resilience.portfolio.hazus_enrichment.derive_hazus_inventory`)
fills each field from Tier 1 data + the calibratable defaults in
[`config/hazus_flood_defaults.yaml`](../../config/hazus_flood_defaults.yaml),
stamping **real-vs-defaulted provenance**: a defaulted value carries
`confidence: low` and a `"Default: …"` source, while a real Tier 2
value (e.g. `building.stories_above_grade`) passes through with its own
confidence. See [`docs/data_sources.md`](../data_sources.md) for each
default's basis. No real per-facility attribute is invented.

## Inference layer

A subset of Tier 2 fields are plausibly inferable from Tier 1 data
with `confidence: low`. The inference layer is implemented in v0.2
alongside Tier 2 itself and runs only when the explicit Tier 2 field
is absent. Inference rules:

* **Title 24 envelope vintages by `construction_year`**:
  pre-1978 → R-7 walls / R-11 roof / single-pane;
  1978-1992 → R-11 / R-19 / double-pane clear;
  1992-2008 → R-13 / R-19 / double-pane low-E;
  post-2008 → R-19 / R-30 / double-pane low-E with thermal break.
* **ASCE 7 risk category by `property_type`**:
  Jail → IV; Courthouse, hospital, fire station → III; Office,
  Modular, Warehouse → II.
* **Construction type by `property_type` and era**: jails and
  courthouses post-1980 → Type I or II; pre-1933 government
  buildings → Type III with URM walls; modular → Type V.
* **Approximate seismic design level by `construction_year`**:
  pre-1933 (no code, often URM); 1933-1971 (Field Act for schools
  only); 1971-1976 (post-Sylmar SEAOC requirements); 1976-1997
  (UBC-era); post-1997 (1997 UBC and successors with proper
  ductile detailing).
* **Chapter 7A compliance by `construction_year`**: strictly false
  for buildings constructed before 2008; possibly true for buildings
  in WUI built 2008+, requires explicit Tier 2 confirmation.

Every inferred value is stamped `confidence: low` and
`source: "inferred from construction_year and property_type"` so
the LEED output cells are visibly distinct from values that came
from explicit Tier 2 records.

## Mapping to Arup Class 2 categories

Arup's hazard taxonomy splits each hazard into hazard, exposure, and
vulnerability components. Tier 2 sections feed those components:

| Arup hazard | Hazard (where) | Exposure (what's there) | Vulnerability (how easily damaged) |
|---|---|---|---|
| Earthquake | Section 3 (liquefaction, fault zone) | Section 1 (foundation, site class) | Section 1 (lateral system, era), Section 3 (retrofit) |
| Flood | Section 4 (FEMA zone via Tier 1) | Section 4 (FFE, basement) | Section 4 (floodproofing) |
| Wind | (FHSZ analog: high-wind exposure surface) | Section 1 (height, footprint) | Section 1 (construction type) |
| Heat / Cold | (climate via Tier 1) | Section 6 (HVAC, envelope) | Section 6 (passive features, age) |

## Mapping to LEED v5 columns 5-7

This table reflects the implemented derivations
(`cal_resilience/hazards/_tier2.py`; see `docs/methods/tier2_leed_columns.md`).

| LEED column | Primary Tier 2 sections | Supporting sections |
|---|---|---|
| Sensitivity | Section 2 (Operational) + Section 3/4/5 (hazard-specific siting: liquefaction / fault zone, basement, WUI) | — |
| Adaptive Capacity | Section 6 / 7 / 8 (envelope, power, O&M) + Section 3/4/5 (hazard-specific hardening) | Section 10 (completed interventions — planned) |
| Potential Impact | Section 9 (incidents, insurance) + Section 2 (essential services), over a formula base of service-life × sensitivity reduced by adaptive capacity | Section 10 (interventions — planned) |

**Note (§9 placement):** Section 9 incident history feeds **Potential Impact**
(the consequence dimension), not Sensitivity — a prior incident is demonstrated
impact, not occupant susceptibility. An earlier draft of this table listed §9
as a supporting input to Sensitivity; the implementation places it under
Potential Impact, and this table now matches the code. Section 10 (completed /
proposed interventions) is specified here but not yet consumed by any column —
a documented follow-up.

## Data acquisition strategy

Four categories in increasing effort:

1. **Inferable from Tier 1** (low effort, low confidence). The
   inference layer above. No external data needed; runs at
   pipeline time.
2. **Public records research** (medium effort, suitable for student
   contributors). County assessor parcel data, CGS hazard zone
   layers, FEMA NFHL polygons, building code adoption-year
   histories. Each is a small, bounded research deliverable
   producing a curated lookup table the framework can consume.
3. **Agency cooperation** (high effort, requires partnership with
   the portfolio owner). HVAC age, last major renovation,
   operational pattern, BCP status, incident history. These
   typically come from the owner's facilities-management system
   under MoU or research agreement.
4. **Site visit / inspection** (highest effort, reserved for
   priority facilities post-screening). Roof class, eaves
   construction, vent screening, defensible-space compliance,
   non-structural bracing — fields that are visible only on-site.
   Best done after Class 1 screening identifies the priority
   subset.

## Fragility curves are out of scope

The schema captures **building characteristics** that map to
standard fragility curves (HAZUS, ASCE 41, FEMA P-58) rather than
the curves themselves. Curves come from published sources and are
domain-expert deliverables, not framework deliverables. A future
Class 2 risk assessment using cal-resilience would apply published
curves to facility characterizations from this schema; the
framework's value is in standardizing characterization, not in
computing damage probabilities.

## v0.2 implementation roadmap

1. **`FacilityDetail` Pydantic model** at
   `cal_resilience/portfolio/detail.py`, with all fields optional and
   per-field provenance carried via `Annotated` value objects.
2. **Storage layer** reading YAML from `CAL_RESILIENCE_DETAILS_DIR`,
   one file per `bldg_id`, missing files treated as empty
   `FacilityDetail`.
3. **Inference layer** producing low-confidence defaults from Tier 1
   for the fields named in the inference section above.
4. **Per-hazard scoring updates** that consume Tier 2 when present.
   Each hazard module's `assess()` already accepts a
   `detail: FacilityDetail | None = None` parameter (added in the
   v0.1 scope refactor); v0.2 fills in the body.
5. **LEED workbook columns 5-7** populated from Tier 2 with
   provenance annotation: each cell shows the value and a
   confidence badge (high / medium / low) that the workbook reader
   can hover or click to see the underlying source field.
6. **Tests** asserting facilities without Tier 2 still produce valid
   LEED rows (placeholder behavior preserved); facilities with
   partial Tier 2 produce partial column-5-7 answers; facilities
   with full Tier 2 produce fully-evidenced rows.
7. **Worked example documentation** showing a hand-populated Tier 2
   record for one prototype facility (e.g. Sacramento Juvenile
   Courthouse) and the resulting LEED row before/after.

The roadmap is intentionally not on a calendar. v0.2 begins after
Round 5 closes and the framework is feature-complete for Class 1.

## References

* [`docs/scope.md`](../scope.md) — Class 1 / Class 2 / Class 3
  boundary statement.
* Arup (2024). *A Universal Taxonomy for Natural Hazard and Climate
  Risk and Resilience Assessments.*
* USGBC, *LEED v5 BD+C Climate Resilience Assessment Template.*
* AACE International. *Cost Estimate Classification System,
  Recommended Practice 56R-08.*
* California Building Code Chapter 7A (WUI construction).
* ASCE 7 / ASCE 41 — load and seismic-evaluation standards.
* FEMA P-58, HAZUS — published fragility curves applied to
  characterizations from this schema in Class 2 work.
