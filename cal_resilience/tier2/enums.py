"""Enum vocabulary referenced by the Tier 2 schema.

Each enum's value set comes from the relevant industry standard or
agency reference; the docstrings cite the source. Snake_case Python
values keep things consistent across the framework.

See ``docs/architecture/tier_2_schema.md`` for the schema-level
context of each field that uses these enums.
"""

from __future__ import annotations

from enum import StrEnum


class BuildingHeightCategory(StrEnum):
    """Per Arup 2024 universal-taxonomy height bands.

    low ≤ 3 stories above grade; mid 4-7; high ≥ 8.
    """

    LOW_RISE = "low_rise"
    MID_RISE = "mid_rise"
    HIGH_RISE = "high_rise"


class ConstructionTypeIBC(StrEnum):
    """International Building Code construction types I through V."""

    TYPE_I_A = "type_i_a"
    TYPE_I_B = "type_i_b"
    TYPE_II_A = "type_ii_a"
    TYPE_II_B = "type_ii_b"
    TYPE_III_A = "type_iii_a"
    TYPE_III_B = "type_iii_b"
    TYPE_IV = "type_iv"
    TYPE_V_A = "type_v_a"
    TYPE_V_B = "type_v_b"


class RiskCategoryASCE7(StrEnum):
    """ASCE 7 risk categories (Table 1.5-1).

    II = ordinary buildings (most offices, commercial).
    III = buildings whose failure poses substantial risk to human
    life (courthouses, schools, jails up to medium occupancy).
    IV = essential facilities (hospitals, fire stations, EOCs,
    high-occupancy detention).
    """

    II = "ii"
    III = "iii"
    IV = "iv"


class LateralSystemType(StrEnum):
    """Lateral force-resisting system family."""

    MOMENT_FRAME = "moment_frame"
    BRACED_FRAME = "braced_frame"
    SHEAR_WALL = "shear_wall"
    WOOD_FRAME_DIAPHRAGM = "wood_frame_diaphragm"
    URM = "urm"  # Unreinforced masonry — pre-1933 hazard category
    UNKNOWN = "unknown"


class FoundationType(StrEnum):
    SPREAD_FOOTING = "spread_footing"
    MAT = "mat"
    PILE = "pile"
    CAISSON = "caisson"
    UNKNOWN = "unknown"


class SiteClassASCE7(StrEnum):
    """NEHRP / ASCE 7 site soil class."""

    A = "a"
    B = "b"
    C = "c"
    D = "d"  # ASCE 7 default when site-specific data absent
    E = "e"
    F = "f"


class OperationalPattern(StrEnum):
    """Hours / occupancy pattern of the facility."""

    TWENTY_FOUR_SEVEN = "24_7"
    BUSINESS_HOURS = "business_hours"
    COURT_HOURS = "court_hours"  # court-facility-typical
    MIXED = "mixed"


class EssentialServicesClass(StrEnum):
    """Per LEED v5 Risk Category alignment with Cal OES essential services."""

    EMERGENCY_RESPONSE = "emergency_response"
    JUDICIAL_CONTINUITY = "judicial_continuity"
    ADMINISTRATIVE = "administrative"
    SUPPORT = "support"


class BCPStatus(StrEnum):
    """Business continuity plan status."""

    CURRENT = "current"  # reviewed within ~24 months
    STALE = "stale"  # exists but not recently reviewed
    NONE = "none"
    UNKNOWN = "unknown"


class LiquefactionZoneStatus(StrEnum):
    """Per CGS Seismic Hazards Mapping Program — Liquefaction Zones."""

    OUTSIDE = "outside"
    INSIDE = "inside"
    UNKNOWN = "unknown"


class APFaultZoneStatus(StrEnum):
    """Alquist-Priolo Earthquake Fault Zone status."""

    OUTSIDE = "outside"
    INSIDE_AP_ZONE = "inside_ap_zone"
    UNKNOWN = "unknown"


class ASCE41EvaluationStatus(StrEnum):
    """ASCE 41 seismic evaluation tier completed."""

    NONE = "none"
    TIER_1 = "tier_1"
    TIER_2 = "tier_2"
    TIER_3 = "tier_3"


class ASCE41PerformanceLevel(StrEnum):
    """ASCE 41 documented performance target."""

    OPERATIONAL = "operational"
    IMMEDIATE_OCCUPANCY = "immediate_occupancy"
    LIFE_SAFETY = "life_safety"
    COLLAPSE_PREVENTION = "collapse_prevention"
    UNKNOWN = "unknown"


class NonStructuralBracingStatus(StrEnum):
    """ASCE 41 §13 non-structural bracing compliance."""

    COMPLIANT = "compliant"
    PARTIAL = "partial"
    NONE = "none"
    UNKNOWN = "unknown"


class WUIClass(StrEnum):
    """Wildland-Urban Interface category per CAL FIRE / Forest Service."""

    URBAN = "urban"
    INTERFACE = "interface"
    INTERMIX = "intermix"
    OUTSIDE_WUI = "outside_wui"


class RoofClass(StrEnum):
    """Roof fire-resistance class per CBC."""

    A = "a"
    B = "b"
    C = "c"
    UNRATED = "unrated"


class EavesConstruction(StrEnum):
    ENCLOSED = "enclosed"
    OPEN = "open"
    UNKNOWN = "unknown"


class VentScreening(StrEnum):
    EMBER_RESISTANT = "ember_resistant"
    MESH_ONLY = "mesh_only"
    NONE = "none"
    UNKNOWN = "unknown"


class CladdingFireResistance(StrEnum):
    NONCOMBUSTIBLE = "noncombustible"
    IGNITION_RESISTANT = "ignition_resistant"
    COMBUSTIBLE = "combustible"
    UNKNOWN = "unknown"


class GlazingType(StrEnum):
    SINGLE = "single"
    DOUBLE_CLEAR = "double_clear"
    DOUBLE_LOW_E = "double_low_e"
    TRIPLE_LOW_E = "triple_low_e"


class HVACSystemType(StrEnum):
    """Mechanical-system family per ASHRAE 90.1 categorisation."""

    CENTRAL_VAV = "central_vav"
    PACKAGE_RTU = "package_rtu"
    CHILLER_BOILER = "chiller_boiler"
    VRF = "vrf"
    RADIANT_HYDRONIC = "radiant_hydronic"
    NONE = "none"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class HeatingSystemType(StrEnum):
    GAS_FURNACE = "gas_furnace"
    BOILER = "boiler"
    HEAT_PUMP = "heat_pump"
    ELECTRIC_RESISTANCE = "electric_resistance"
    DISTRICT_STEAM = "district_steam"
    NONE = "none"
    UNKNOWN = "unknown"


class CoolingRedundancy(StrEnum):
    N = "n"
    N_PLUS_1 = "n_plus_1"
    TWO_N = "2n"
    UNKNOWN = "unknown"


class HumidityControlCapability(StrEnum):
    NONE = "none"
    DEHUMIDIFICATION_ONLY = "dehumidification_only"
    FULL_RH_CONTROL = "full_rh_control"


class GeneratorFuelType(StrEnum):
    DIESEL = "diesel"
    NATURAL_GAS = "natural_gas"
    PROPANE = "propane"
    DUAL_FUEL = "dual_fuel"


class BMSSophistication(StrEnum):
    NONE = "none"
    BASIC_THERMOSTAT = "basic_thermostat"
    PROGRAMMABLE = "programmable"
    BMS_WITH_ANALYTICS = "bms_with_analytics"
    DIGITAL_TWIN = "digital_twin"


class CommissioningStatus(StrEnum):
    NONE = "none"
    ORIGINAL_ONLY = "original_only"
    RECENT_RECOMMISSIONING = "recent_recommissioning"


class InsuranceStatus(StrEnum):
    FULLY_INSURED = "fully_insured"
    PARTIAL = "partial"
    SELF_INSURED = "self_insured"
    UNINSURED = "uninsured"
    UNKNOWN = "unknown"


class InterventionType(StrEnum):
    HARDENING = "hardening"
    REDUNDANCY = "redundancy"
    RELOCATION = "relocation"
    PROCEDURAL = "procedural"
    POLICY = "policy"


class InterventionStatus(StrEnum):
    PROPOSED = "proposed"
    FUNDED = "funded"
    UNDER_CONSTRUCTION = "under_construction"
    COMPLETE = "complete"
    REJECTED = "rejected"


class AACECostClass(StrEnum):
    """AACE International 56R-08 cost-estimate classification."""

    CLASS_1 = "class_1"  # ±5% — definitive
    CLASS_2 = "class_2"  # ±10% — bid/tender
    CLASS_3 = "class_3"  # ±15% — budget
    CLASS_4 = "class_4"  # ±25% — feasibility
    CLASS_5 = "class_5"  # ±50% — concept screening


class ConfidenceLevel(StrEnum):
    """Per-field provenance confidence."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNKNOWN = "unknown"


# ---------------------------------------------------------------------------
# HAZUS flood inventory vocabularies (Section 11)
# ---------------------------------------------------------------------------
# These vocabularies belong to the FEMA HAZUS Flood Technical Manual, not to
# the seismic taxonomy above. HAZUS *specific occupancy* codes and *foundation
# type* codes select the depth-damage function for a building; they are kept
# distinct from the seismic ``FoundationType`` (spread_footing / mat / …) and
# from LEED/ASCE occupancy notions because the semantics differ (a HAZUS "slab"
# vs "basement" foundation is a flood-loss distinction, not a structural one).
# Only the codes reachable from this framework's Tier 1 ``property_type`` set
# are enumerated; ``OTHER`` / ``UNKNOWN`` catch anything unmapped.


class HazusOccupancyClass(StrEnum):
    """HAZUS Flood specific-occupancy code.

    Values follow the FEMA HAZUS Flood Technical Manual specific-occupancy
    scheme (the ``Occ`` field consumed by the depth-damage cross-reference).
    Only the subset reachable from this framework's ``property_type`` literals
    is enumerated. HAZUS has no dedicated detention class; ``GOV2`` (emergency
    response) is the documented closest fit for a jail (see POC_REPORT §3).
    """

    RES1 = "res1"  # single-family residential
    COM1 = "com1"  # retail / general commercial
    COM4 = "com4"  # professional / technical / office
    IND2 = "ind2"  # light industrial / warehouse
    GOV1 = "gov1"  # general services (courthouse, general government)
    GOV2 = "gov2"  # emergency response (closest HAZUS fit for detention)
    OTHER = "other"  # mapped Tier 1 type with no clean HAZUS occupancy
    UNKNOWN = "unknown"


class HazusFoundationType(StrEnum):
    """HAZUS Flood foundation type.

    Values follow the FEMA HAZUS Flood Technical Manual foundation-type codes
    (used to set the basement flag and align the depth-damage curve). Snake_case
    names map to the manual's numbered codes: 1 pile, 2 pier, 3 solid_wall,
    4 basement, 5 crawlspace, 6 fill, 7 slab.
    """

    PILE = "pile"
    PIER = "pier"
    SOLID_WALL = "solid_wall"
    BASEMENT = "basement"
    CRAWLSPACE = "crawlspace"
    FILL = "fill"
    SLAB = "slab"  # slab-on-grade, no basement — the CA default
    UNKNOWN = "unknown"
