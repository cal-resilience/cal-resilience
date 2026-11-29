"""Tier 2 §6/7/8 → LEED column-6 Adaptive Capacity derivation.

Covers ``cal_resilience.hazards._tier2.derive_adaptive_capacity`` — generic
protective dimensions weakest-link (MIN), §3/§4/§5 hardening dimensions in a
top-level best-of that can lift the floor — and its application through the
pipeline. Detail-driven: no detail / no applicable dimension → ``None`` →
placeholder.
"""

from __future__ import annotations

from collections.abc import Generator
from typing import ClassVar

import pytest

from cal_resilience import load_config
from cal_resilience.hazards import load_builtin_hazards
from cal_resilience.hazards import registry as hazard_registry
from cal_resilience.hazards._tier2 import derive_adaptive_capacity
from cal_resilience.hazards.base import HazardAssessor, HazardResult
from cal_resilience.pipeline import Pipeline
from cal_resilience.portfolio.schema import Facility, Portfolio
from cal_resilience.tier2 import FacilityDetail, FieldMetadata
from cal_resilience.tier2.models import (
    EarthquakeSpecific,
    FloodAndSLR,
    HeatAndCold,
    OperationsMaintenance,
    PowerAndWater,
    WildfireFacility,
)


def _detail(
    *,
    envelope: dict | None = None,
    resilience: dict | None = None,
    operations: dict | None = None,
    earthquake: dict | None = None,
    flood: dict | None = None,
    wildfire: dict | None = None,
) -> FacilityDetail:
    """Build a FacilityDetail with the given section field values."""

    def wrap(d: dict) -> dict:
        return {k: FieldMetadata(value=v, source="test") for k, v in d.items()}

    kwargs: dict = {}
    if envelope is not None:
        kwargs["envelope"] = HeatAndCold(**wrap(envelope))
    if resilience is not None:
        kwargs["resilience_systems"] = PowerAndWater(**wrap(resilience))
    if operations is not None:
        kwargs["operations"] = OperationsMaintenance(**wrap(operations))
    if earthquake is not None:
        kwargs["earthquake"] = EarthquakeSpecific(**wrap(earthquake))
    if flood is not None:
        kwargs["flood"] = FloodAndSLR(**wrap(flood))
    if wildfire is not None:
        kwargs["wildfire"] = WildfireFacility(**wrap(wildfire))
    return FacilityDetail(bldg_id="T-1", **kwargs)


# --------------------------------------------------------------------------- #
# derive_adaptive_capacity — unit
# --------------------------------------------------------------------------- #
class TestDeriveAdaptiveCapacity:
    def test_none_and_empty_return_none(self) -> None:
        assert derive_adaptive_capacity(None, "earthquake") is None
        assert derive_adaptive_capacity(FacilityDetail(bldg_id="T-1"), "earthquake") is None

    def test_backup_power_best_of(self) -> None:
        # Generator present → high; the dimension is the only one populated.
        assert (
            derive_adaptive_capacity(
                _detail(resilience={"backup_generator_present": True}), "earthquake"
            )
            == "high"
        )
        # No generator but a battery → best-of(low, medium) = medium.
        assert (
            derive_adaptive_capacity(
                _detail(
                    resilience={"backup_generator_present": False, "battery_storage_present": True}
                ),
                "earthquake",
            )
            == "medium"
        )
        # Everything absent → low (a known gap).
        assert (
            derive_adaptive_capacity(
                _detail(resilience={"backup_generator_present": False, "microgrid_capable": False}),
                "earthquake",
            )
            == "low"
        )

    def test_backup_power_scope_excludes_drought(self) -> None:
        # backup_power applies to power-dependent hazards, not drought.
        d = _detail(resilience={"backup_generator_present": True})
        assert derive_adaptive_capacity(d, "drought") is None

    def test_thermal_envelope_worst_of(self) -> None:
        # Single-pane glazing (low) drags the worst-of envelope down even with
        # a strong redundancy class.
        d = _detail(envelope={"glazing_type": "single", "cooling_capacity_redundancy": "2n"})
        assert derive_adaptive_capacity(d, "extreme_heat") == "low"

    def test_numeric_and_count_thresholds(self) -> None:
        assert (
            derive_adaptive_capacity(
                _detail(envelope={"wall_insulation_r_value": 20.0}), "extreme_heat"
            )
            == "high"  # >= 16
        )
        assert (
            derive_adaptive_capacity(
                _detail(envelope={"roof_insulation_r_value": 10.0}), "extreme_heat"
            )
            == "low"  # < 19
        )
        assert (
            derive_adaptive_capacity(
                _detail(
                    envelope={
                        "passive_cooling_features": [
                            "operable_windows",
                            "night_purge",
                            "thermal_mass",
                        ]
                    }
                ),
                "extreme_heat",
            )
            == "high"  # len 3 >= 3
        )

    def test_operations_applies_to_all_hazards(self) -> None:
        d = _detail(operations={"building_management_system_sophistication": "digital_twin"})
        assert derive_adaptive_capacity(d, "high_wind") == "high"

    def test_weakest_link_across_dimensions(self) -> None:
        # Heat: strong backup power (high) + strong O&M (high) but a single-pane
        # envelope (low) → the MIN caps the result at low.
        d = _detail(
            resilience={"backup_generator_present": True},
            envelope={"glazing_type": "single"},
            operations={"dedicated_facilities_staff": True},
        )
        assert derive_adaptive_capacity(d, "extreme_heat") == "low"


class TestHardeningTier:
    """§3/§4/§5 hardening dimensions lift the score above the weakest-link floor."""

    def test_seismic_retrofit_lifts_above_weak_generic(self) -> None:
        # Generic earthquake capacity is weak (no backup power, no O&M), but a
        # completed seismic retrofit (hardening high) lifts the result to high.
        d = _detail(
            resilience={"backup_generator_present": False},  # generic → low
            earthquake={"seismic_retrofit_completed": True},  # hardening → high
        )
        assert derive_adaptive_capacity(d, "earthquake") == "high"

    def test_hardening_alone_produces_a_value(self) -> None:
        d = _detail(earthquake={"seismic_retrofit_completed": True})
        assert derive_adaptive_capacity(d, "earthquake") == "high"

    def test_weak_hardening_does_not_lower_strong_generic(self) -> None:
        # Best-of between tiers: hardening can only lift, never drag down.
        d = _detail(
            resilience={"backup_generator_present": True},  # backup → high
            operations={"building_management_system_sophistication": "digital_twin"},  # O&M → high
            earthquake={"seismic_retrofit_completed": False},  # hardening → low
        )
        # generic weakest-link = min(high, high) = high; hardening low can't lower it.
        assert derive_adaptive_capacity(d, "earthquake") == "high"

    def test_seismic_hardening_scoped_to_earthquake(self) -> None:
        # §3 hardening must not apply to a non-earthquake hazard.
        d = _detail(earthquake={"seismic_retrofit_completed": True})
        assert derive_adaptive_capacity(d, "flooding") is None

    def test_floodproofing_hardening(self) -> None:
        d = _detail(flood={"flood_proofing_measures": ["dry_floodproofing", "deployable_barriers"]})
        assert derive_adaptive_capacity(d, "flooding") == "high"  # count 2 → high
        # Applies to SLR too (shared §4 section).
        assert derive_adaptive_capacity(d, "sea_level_rise") == "high"

    def test_wildfire_hardening(self) -> None:
        assert derive_adaptive_capacity(_detail(wildfire={"roof_class": "a"}), "wildfire") == "high"
        # Scoped to wildfire, not wildfire_smoke.
        assert derive_adaptive_capacity(
            _detail(wildfire={"roof_class": "a"}), "wildfire_smoke"
        ) is (None)


# --------------------------------------------------------------------------- #
# Pipeline application — integration
# --------------------------------------------------------------------------- #
class _FixedHazard(HazardAssessor):
    required_sources: ClassVar[list[str]] = []

    def assess(
        self,
        facility: Facility,
        horizons: list,
        detail: FacilityDetail | None = None,
    ) -> HazardResult:
        return HazardResult(
            hazard_id=self.hazard_id,
            facility_bldg_id=facility.bldg_id,
            current_score="medium",
            service_life_score="high",
            indicator_results=[],
            risk_class=1,
        )


@pytest.fixture()
def _fake_heat() -> Generator[str, None, None]:
    # Swap a fixed hazard in under the real "extreme_heat" id (thermal +
    # power-dependent), loading builtins first so its module-level @register
    # runs once before the swap.
    load_builtin_hazards()
    saved = dict(hazard_registry._REGISTRY)  # type: ignore[attr-defined]
    hazard_registry._REGISTRY.pop("extreme_heat", None)  # type: ignore[attr-defined]
    hazard_registry.register("extreme_heat")(_FixedHazard)
    yield "extreme_heat"
    hazard_registry._REGISTRY.clear()  # type: ignore[attr-defined]
    hazard_registry._REGISTRY.update(saved)  # type: ignore[attr-defined]


def _portfolio(bldg_id: str) -> Portfolio:
    return Portfolio(
        facilities=[
            Facility(
                bldg_id=bldg_id,
                bldg_name="Fixture Facility",
                address="100 First St",
                city="Sacramento",
                county="Sacramento",
                property_type="Courthouse",
                latitude=38.58,
                longitude=-121.49,
            )
        ],
        source="test",
    )


def test_pipeline_derives_adaptive_capacity_from_fixture_detail(_fake_heat: str) -> None:
    # DEMO-A1 for extreme_heat: backup_power=high, operations=high, but the
    # thermal envelope is worst-of(glazing high, redundancy medium, wall/roof
    # high, hvac RUL=8 medium) = medium → weakest-link MIN = medium.
    pipeline = Pipeline(load_config())
    assessment = pipeline.assess_portfolio(
        _portfolio("DEMO-A1"),
        hazards=[_fake_heat],
        details_dir="tests/fixtures/tier_2",
    )
    (fa,) = assessment.facilities
    assert fa.leed_row[_fake_heat]["adaptive_capacity"] == "medium"
    assert fa.hazard_results[0].adaptive_capacity == "medium"


def test_pipeline_without_detail_leaves_placeholder(
    _fake_heat: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CAL_RESILIENCE_DETAILS_DIR", raising=False)
    pipeline = Pipeline(load_config())
    assessment = pipeline.assess_portfolio(_portfolio("DEMO-A1"), hazards=[_fake_heat])
    (fa,) = assessment.facilities
    assert fa.leed_row[_fake_heat]["adaptive_capacity"] == "requires_site_assessment"
    assert fa.hazard_results[0].adaptive_capacity is None
