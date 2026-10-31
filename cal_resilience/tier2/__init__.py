"""Tier 2 / Class 2 building-detail framework.

The :mod:`cal_resilience.tier2` package implements the framework
foundation for Class 2 assessment: the :class:`FacilityDetail`
Pydantic model, YAML storage, in-memory registry, and minimal
inference layer.

The schema specification lives in
``docs/architecture/tier_2_schema.md``; the implementation companion
is ``docs/architecture/tier_2_implementation.md``.

Hazard integration — consuming :class:`FacilityDetail` in each
hazard's ``assess()`` method to populate LEED workbook columns 5-7
(Sensitivity, Adaptive Capacity, Potential Impact) — remains v0.2
proper work. Each hazard module's ``assess()`` already accepts the
``detail`` parameter from the v0.1 scope refactor with
``# TODO(v0.2)`` comments; v0.2 cashes those TODOs.

Public surface
--------------
* :class:`FacilityDetail` — the Tier 2 aggregate.
* :class:`FieldMetadata` — provenance-carrying value wrapper.
* :class:`Tier2Storage` — YAML reader/writer.
* :class:`Tier2Registry` — in-memory cache of loaded records.
* :class:`Tier2Inferencer` / :class:`Tier2Resolver` — minimal
  inference layer + explicit-vs-inferred resolution.
* All enums under :mod:`cal_resilience.tier2.enums`.
"""

from __future__ import annotations

from cal_resilience.tier2.exceptions import (
    Tier2ConfigError,
    Tier2Error,
    Tier2ParseError,
)
from cal_resilience.tier2.inference import Tier2Inferencer, Tier2Resolver
from cal_resilience.tier2.metadata import FieldMetadata
from cal_resilience.tier2.models import (
    BuildingCharacterization,
    EarthquakeSpecific,
    FacilityDetail,
    FloodAndSLR,
    HazusFloodInventory,
    HeatAndCold,
    IncidentRecord,
    InsuranceAndIncidents,
    OperationalSensitivity,
    OperationsMaintenance,
    PowerAndWater,
    ResilienceIntervention,
    WildfireFacility,
)
from cal_resilience.tier2.registry import Tier2Registry
from cal_resilience.tier2.storage import DETAILS_DIR_ENV, Tier2Storage

__all__ = [
    "DETAILS_DIR_ENV",
    "BuildingCharacterization",
    "EarthquakeSpecific",
    "FacilityDetail",
    "FieldMetadata",
    "FloodAndSLR",
    "HazusFloodInventory",
    "HeatAndCold",
    "IncidentRecord",
    "InsuranceAndIncidents",
    "OperationalSensitivity",
    "OperationsMaintenance",
    "PowerAndWater",
    "ResilienceIntervention",
    "Tier2ConfigError",
    "Tier2Error",
    "Tier2Inferencer",
    "Tier2ParseError",
    "Tier2Registry",
    "Tier2Resolver",
    "Tier2Storage",
    "WildfireFacility",
]
