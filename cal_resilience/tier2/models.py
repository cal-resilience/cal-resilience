"""Tier 2 / Class 2 building-detail Pydantic models.

Implements the schema specified in
``docs/architecture/tier_2_schema.md``. Every field is optional and
wrapped in :class:`~cal_resilience.tier2.metadata.FieldMetadata` so
populated values carry source / confidence / last-updated /
reviewed-by / notes.

The :class:`FacilityDetail` aggregate joins to ``Facility`` (Tier 1)
by ``bldg_id``. v0.2 hazard integration consumes ``FacilityDetail``
in each hazard's ``assess()`` method to populate LEED workbook
columns 5-7 (Sensitivity, Adaptive Capacity, Potential Impact)
with provenance.

Sections
--------
1. :class:`BuildingCharacterization` — general building characterization
2. :class:`OperationalSensitivity` — supports LEED column 5
3. :class:`EarthquakeSpecific` — liquefaction, fault-rupture, retrofit
4. :class:`FloodAndSLR` — finish floor elevation, floodproofing
5. :class:`WildfireFacility` — Chapter 7A, defensible space, WUI class
6. :class:`HeatAndCold` — envelope, HVAC, passive cooling
7. :class:`PowerAndWater` — backup generation, storage, microgrid
8. :class:`OperationsMaintenance` — staffing, BMS, commissioning, audit
9. :class:`InsuranceAndIncidents` — coverage, prior incident history
10. :class:`ResilienceIntervention` — list-of-records of proposed/done
    interventions
"""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from cal_resilience.tier2.enums import (
    AACECostClass,
    APFaultZoneStatus,
    ASCE41EvaluationStatus,
    ASCE41PerformanceLevel,
    BCPStatus,
    BMSSophistication,
    BuildingHeightCategory,
    CladdingFireResistance,
    CommissioningStatus,
    ConstructionTypeIBC,
    CoolingRedundancy,
    EavesConstruction,
    EssentialServicesClass,
    FoundationType,
    GeneratorFuelType,
    GlazingType,
    HazusFoundationType,
    HazusOccupancyClass,
    HeatingSystemType,
    HumidityControlCapability,
    HVACSystemType,
    InsuranceStatus,
    InterventionStatus,
    InterventionType,
    LateralSystemType,
    LiquefactionZoneStatus,
    NonStructuralBracingStatus,
    OperationalPattern,
    RiskCategoryASCE7,
    RoofClass,
    SiteClassASCE7,
    VentScreening,
    WUIClass,
)
from cal_resilience.tier2.metadata import FieldMetadata

# ---------------------------------------------------------------------------
# Section sub-models
# ---------------------------------------------------------------------------


class BuildingCharacterization(BaseModel):
    """Section 1 — general building characterization.

    Feeds all hazard assessments. Several fields are inferable from
    Tier 1 data with low confidence (see
    ``cal_resilience.tier2.inference``).
    """

    model_config = ConfigDict(extra="forbid")

    building_footprint_geojson: FieldMetadata[dict[str, Any]] | None = None
    # Original construction year and gross floor area — the two Section-1
    # targets for authoritative agency-record enrichment (e.g. SPI ``Yr_Built``
    # and ``Qty_of_Unit``; see cal_resilience.portfolio.tier2_enrichment). These
    # are *record* fields, distinct from any property-type inference: they feed
    # building characterization only and never drive LEED columns 5-7 (which
    # stay detail-driven from §2-§10 — see docs/methods/tier2_leed_columns.md).
    year_built: FieldMetadata[int] | None = None
    gross_floor_area_sf: FieldMetadata[float] | None = None
    stories_above_grade: FieldMetadata[int] | None = None
    stories_below_grade: FieldMetadata[int] | None = None
    building_height_category: FieldMetadata[BuildingHeightCategory] | None = None
    last_major_renovation_year: FieldMetadata[int] | None = None
    construction_type_ibc: FieldMetadata[ConstructionTypeIBC] | None = None
    risk_category_asce_7: FieldMetadata[RiskCategoryASCE7] | None = None
    lateral_system_type: FieldMetadata[LateralSystemType] | None = None
    foundation_type: FieldMetadata[FoundationType] | None = None
    site_class_asce_7: FieldMetadata[SiteClassASCE7] | None = None


class OperationalSensitivity(BaseModel):
    """Section 2 — operational sensitivity (LEED column 5)."""

    model_config = ConfigDict(extra="forbid")

    operational_pattern: FieldMetadata[OperationalPattern] | None = None
    serves_detained_populations: FieldMetadata[bool] | None = None
    serves_vulnerable_populations: FieldMetadata[bool] | None = None
    peak_daily_occupancy: FieldMetadata[int] | None = None
    essential_services_classification: FieldMetadata[EssentialServicesClass] | None = None
    critical_data_systems_present: FieldMetadata[bool] | None = None
    business_continuity_plan_status: FieldMetadata[BCPStatus] | None = None
    backup_facility_designated: FieldMetadata[bool] | None = None


class EarthquakeSpecific(BaseModel):
    """Section 3 — earthquake-specific facility characteristics."""

    model_config = ConfigDict(extra="forbid")

    liquefaction_zone_status: FieldMetadata[LiquefactionZoneStatus] | None = None
    surface_fault_rupture_zone_status: FieldMetadata[APFaultZoneStatus] | None = None
    seismic_design_code_year: FieldMetadata[int] | None = None
    asce_41_evaluation_status: FieldMetadata[ASCE41EvaluationStatus] | None = None
    asce_41_performance_level: FieldMetadata[ASCE41PerformanceLevel] | None = None
    seismic_retrofit_completed: FieldMetadata[bool] | None = None
    seismic_retrofit_year: FieldMetadata[int] | None = None
    seismic_retrofit_scope: FieldMetadata[str] | None = None
    non_structural_bracing_status: FieldMetadata[NonStructuralBracingStatus] | None = None


class FloodAndSLR(BaseModel):
    """Section 4 — flood and sea-level-rise specific."""

    model_config = ConfigDict(extra="forbid")

    finish_floor_elevation_navd88_feet: FieldMetadata[float] | None = None
    basement_present: FieldMetadata[bool] | None = None
    critical_equipment_elevation_feet: FieldMetadata[float] | None = None
    flood_proofing_measures: FieldMetadata[list[str]] | None = None
    distance_from_floodway_feet: FieldMetadata[float] | None = None
    stormwater_management_design_return_period_years: FieldMetadata[int] | None = None


class WildfireFacility(BaseModel):
    """Section 5 — wildfire-specific facility characteristics."""

    model_config = ConfigDict(extra="forbid")

    wui_classification: FieldMetadata[WUIClass] | None = None
    chapter_7a_compliant: FieldMetadata[bool] | None = None
    roof_class: FieldMetadata[RoofClass] | None = None
    eaves_construction: FieldMetadata[EavesConstruction] | None = None
    vent_screening: FieldMetadata[VentScreening] | None = None
    exterior_cladding_fire_resistance: FieldMetadata[CladdingFireResistance] | None = None
    defensible_space_zone_0_compliant: FieldMetadata[bool] | None = None
    defensible_space_zone_1_compliant: FieldMetadata[bool] | None = None
    defensible_space_zone_2_compliant: FieldMetadata[bool] | None = None
    last_vegetation_management_year: FieldMetadata[int] | None = None
    fire_response_time_minutes: FieldMetadata[int] | None = None


class HeatAndCold(BaseModel):
    """Section 6 — envelope and HVAC for thermal hazards."""

    model_config = ConfigDict(extra="forbid")

    wall_insulation_r_value: FieldMetadata[float] | None = None
    roof_insulation_r_value: FieldMetadata[float] | None = None
    glazing_type: FieldMetadata[GlazingType] | None = None
    glazing_u_value: FieldMetadata[float] | None = None
    window_to_wall_ratio: FieldMetadata[float] | None = None
    building_envelope_ach50: FieldMetadata[float] | None = None
    hvac_system_type: FieldMetadata[HVACSystemType] | None = None
    hvac_age_years: FieldMetadata[int] | None = None
    hvac_remaining_useful_life_estimate: FieldMetadata[int] | None = None
    cooling_capacity_redundancy: FieldMetadata[CoolingRedundancy] | None = None
    passive_cooling_features: FieldMetadata[list[str]] | None = None
    heating_system_type: FieldMetadata[HeatingSystemType] | None = None
    humidity_control_capability: FieldMetadata[HumidityControlCapability] | None = None


class PowerAndWater(BaseModel):
    """Section 7 — power and water resilience systems."""

    model_config = ConfigDict(extra="forbid")

    backup_generator_present: FieldMetadata[bool] | None = None
    backup_generator_capacity_kw: FieldMetadata[float] | None = None
    backup_generator_runtime_hours: FieldMetadata[float] | None = None
    backup_generator_fuel: FieldMetadata[GeneratorFuelType] | None = None
    solar_pv_installed: FieldMetadata[bool] | None = None
    solar_pv_capacity_kw: FieldMetadata[float] | None = None
    battery_storage_present: FieldMetadata[bool] | None = None
    battery_storage_capacity_kwh: FieldMetadata[float] | None = None
    microgrid_capable: FieldMetadata[bool] | None = None
    potable_water_storage_gallons: FieldMetadata[int] | None = None
    greywater_or_rainwater_systems: FieldMetadata[bool] | None = None
    greywater_or_rainwater_capacity_gallons: FieldMetadata[int] | None = None


class OperationsMaintenance(BaseModel):
    """Section 8 — O&M capability."""

    model_config = ConfigDict(extra="forbid")

    dedicated_facilities_staff: FieldMetadata[bool] | None = None
    building_management_system_sophistication: FieldMetadata[BMSSophistication] | None = None
    commissioning_status: FieldMetadata[CommissioningStatus] | None = None
    last_commissioning_year: FieldMetadata[int] | None = None
    maintenance_budget_per_sf_per_year_usd: FieldMetadata[float] | None = None
    last_major_capital_improvement_year: FieldMetadata[int] | None = None
    energy_audit_completed: FieldMetadata[bool] | None = None
    energy_audit_year: FieldMetadata[int] | None = None
    energy_audit_level: FieldMetadata[int] | None = None  # ASHRAE Level 1/2/3


class IncidentRecord(BaseModel):
    """A single past hazard incident."""

    model_config = ConfigDict(extra="forbid")

    incident_date: date
    incident_type: str  # free-form: "wildfire smoke", "atmospheric river", etc.
    downtime_hours: float | None = None
    cost_usd: float | None = None
    narrative: str | None = None


class InsuranceAndIncidents(BaseModel):
    """Section 9 — insurance status and prior-incident history."""

    model_config = ConfigDict(extra="forbid")

    current_insurance_status: FieldMetadata[InsuranceStatus] | None = None
    prior_climate_or_hazard_incidents: FieldMetadata[list[IncidentRecord]] | None = None
    lessons_learned_implemented: FieldMetadata[list[str]] | None = None


class ResilienceIntervention(BaseModel):
    """Section 10 — a single proposed or implemented resilience intervention.

    A facility's interventions are a list of these. Each intervention
    targets a specific hazard, has an AACE cost-estimate class, and
    moves through a project status lifecycle.
    """

    model_config = ConfigDict(extra="forbid")

    intervention_id: str
    intervention_type: InterventionType
    target_hazard: str  # hazard id from config/hazards.yaml
    status: InterventionStatus
    aace_cost_class: AACECostClass | None = None
    estimated_cost_usd_low: float | None = None
    estimated_cost_usd_high: float | None = None
    estimated_benefit_qualitative: str | None = None
    estimated_avoided_loss_usd: float | None = None
    champion_identified: bool | None = None
    implementation_timeline_year: int | None = None
    notes: str | None = None


class HazusFloodInventory(BaseModel):
    """Section 11 — HAZUS flood-loss structural inventory (optional).

    The six structural attributes the FEMA HAZUS Flood consequence engine
    needs to turn a flood-depth raster into a per-facility loss estimate
    (see ``reports/sphere_loss_proto/POC_REPORT.md`` and issue #86). Every
    field is optional and ``FieldMetadata``-wrapped like sections 1-10, so a
    facility with no Section-11 fields is a valid, empty block.

    This section is a **flood-loss input only**. It is deliberately isolated
    from the manual/agency-verified Section 1 building characterization and
    never drives LEED columns 5-7 — those stay detail-driven
    (``docs/methods/tier2_leed_columns.md``). Values may be filled from
    documented defaults by
    :func:`cal_resilience.portfolio.hazus_enrichment.derive_hazus_inventory`;
    each such value carries ``confidence=low`` and a ``"Default: …"`` source so
    a defaulted cell is visibly distinct from a sourced one.

    ``first_floor_height_ft`` is the first-floor height **above grade** used in
    ``depth_in_structure = flood_depth - first_floor_height`` -- distinct from
    :attr:`FloodAndSLR.finish_floor_elevation_navd88_feet`, which is a NAVD88
    datum elevation. ``foundation_type`` uses the HAZUS flood foundation
    vocabulary (slab / basement / crawlspace / …), distinct from the seismic
    :attr:`BuildingCharacterization.foundation_type`.
    """

    model_config = ConfigDict(extra="forbid")

    hazus_occupancy_class: FieldMetadata[HazusOccupancyClass] | None = None
    num_stories: FieldMetadata[int] | None = None
    foundation_type: FieldMetadata[HazusFoundationType] | None = None
    first_floor_height_ft: FieldMetadata[float] | None = None
    structure_replacement_value_usd: FieldMetadata[float] | None = None
    content_value_usd: FieldMetadata[float] | None = None


# ---------------------------------------------------------------------------
# Top-level FacilityDetail aggregate
# ---------------------------------------------------------------------------


class FacilityDetail(BaseModel):
    """Tier 2 building-detail data for a single facility.

    Joined to Tier 1 (:class:`~cal_resilience.portfolio.schema.Facility`)
    by ``bldg_id``. All fields are optional; populated fields carry
    provenance via :class:`FieldMetadata`. A facility with no populated
    fields is a valid (empty) Tier 2 record — semantically equivalent
    to having no Tier 2 record at all, but the framework treats both
    paths uniformly.

    The schema_version field tracks Pydantic-model evolution; bumping
    it lets future code migrate older records.
    """

    model_config = ConfigDict(extra="forbid")

    bldg_id: str = Field(..., min_length=1)
    schema_version: str = Field(default="0.1")
    last_record_review: date | None = None

    building: BuildingCharacterization = Field(default_factory=BuildingCharacterization)
    operational: OperationalSensitivity = Field(default_factory=OperationalSensitivity)
    earthquake: EarthquakeSpecific = Field(default_factory=EarthquakeSpecific)
    flood: FloodAndSLR = Field(default_factory=FloodAndSLR)
    wildfire: WildfireFacility = Field(default_factory=WildfireFacility)
    envelope: HeatAndCold = Field(default_factory=HeatAndCold)
    resilience_systems: PowerAndWater = Field(default_factory=PowerAndWater)
    operations: OperationsMaintenance = Field(default_factory=OperationsMaintenance)
    insurance_history: InsuranceAndIncidents = Field(default_factory=InsuranceAndIncidents)
    interventions: list[ResilienceIntervention] = Field(default_factory=list)
    # Section 11 — optional HAZUS flood-loss inventory (issue #86). Isolated
    # from sections 1-10; never drives LEED columns 5-7.
    hazus_flood: HazusFloodInventory = Field(default_factory=HazusFloodInventory)

    def populated_field_count(self) -> int:
        """Return the count of populated FieldMetadata fields across sections.

        Useful for completeness reporting in the CLI ``tier2 list``
        subcommand. Counts the interventions list as one field if
        non-empty.
        """
        sections = [
            self.building,
            self.operational,
            self.earthquake,
            self.flood,
            self.wildfire,
            self.envelope,
            self.resilience_systems,
            self.operations,
            self.insurance_history,
            self.hazus_flood,
        ]
        n = 0
        for section in sections:
            for value in section.model_dump(exclude_none=False).values():
                if value is not None:
                    n += 1
        if self.interventions:
            n += 1
        return n

    def total_field_count(self) -> int:
        """Return the total number of optional FieldMetadata fields in the schema.

        Used as the denominator for completeness percentage in the CLI.
        Excludes the always-populated ``bldg_id``, ``schema_version``,
        ``last_record_review`` and counts the interventions list as one
        field. Aggregate of: 12 + 8 + 9 + 6 + 11 + 13 + 12 + 9 + 3 + 6 + 1
        = 90 (Section 11 HAZUS flood inventory adds 6).
        """
        sections = [
            BuildingCharacterization,
            OperationalSensitivity,
            EarthquakeSpecific,
            FloodAndSLR,
            WildfireFacility,
            HeatAndCold,
            PowerAndWater,
            OperationsMaintenance,
            InsuranceAndIncidents,
            HazusFloodInventory,
        ]
        n = sum(len(cls.model_fields) for cls in sections)
        n += 1  # interventions list counts as one
        return n
