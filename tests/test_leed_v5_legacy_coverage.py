"""Direct unit tests for the retained-but-unused LEED v5 helpers.

The scoring pipeline made LEED columns 5-7 (Sensitivity, Adaptive
Capacity, Potential Impact) *detail-driven only* — see the
``cal_resilience.scoring.leed_v5`` module docstring ("Detail-driven, not
inferred"). The property-type-inference helpers ``lookup_sensitivity`` /
``apply_adaptive_capacity`` and the small score-arithmetic helpers
(``_min_score`` / ``_max_score`` / ``_downgrade_one_step`` / ``_coerce``)
are kept importable for backward compatibility but are **not** wired into
``assess_to_leed_row``. These tests exercise those legacy helpers (and a
couple of internal edge branches on the live ensemble path) directly,
asserting their documented fallback behavior. They do not re-wire the
helpers into the pipeline.
"""

from __future__ import annotations

import logging

from cal_resilience.config import (
    AdaptiveCapacityDowngrade,
    AdaptiveCapacityHeuristic,
)
from cal_resilience.hazards.base import HazardResult, IndicatorResult
from cal_resilience.portfolio.schema import Facility
from cal_resilience.scoring.leed_v5 import (
    _coerce,
    _downgrade_one_step,
    _is_deterministic_categorical,
    _max_score,
    _min_score,
    apply_adaptive_capacity,
    lookup_sensitivity,
)


# --------------------------------------------------------------------------- #
# Score arithmetic helpers (_min_score / _max_score / _downgrade_one_step)
# --------------------------------------------------------------------------- #
class TestScoreArithmetic:
    def test_min_score_picks_lower(self) -> None:
        # NA < low < medium < high
        assert _min_score("high", "low") == "low"
        assert _min_score("medium", "high") == "medium"
        assert _min_score("NA", "high") == "NA"
        assert _min_score("medium", "medium") == "medium"

    def test_max_score_picks_higher(self) -> None:
        assert _max_score("high", "low") == "high"
        assert _max_score("medium", "high") == "high"
        assert _max_score("NA", "low") == "low"
        assert _max_score("low", "low") == "low"

    def test_downgrade_one_step_lowers_by_a_notch(self) -> None:
        assert _downgrade_one_step("high") == "medium"
        assert _downgrade_one_step("medium") == "low"

    def test_downgrade_one_step_floor_is_low(self) -> None:
        # low and NA cannot be downgraded further.
        assert _downgrade_one_step("low") == "low"
        assert _downgrade_one_step("NA") == "NA"


# --------------------------------------------------------------------------- #
# _coerce — string normalization into a ScoreLevel
# --------------------------------------------------------------------------- #
class TestCoerce:
    def test_na_variants_map_to_uppercase_na(self) -> None:
        assert _coerce("na") == "NA"
        assert _coerce("NA") == "NA"
        assert _coerce("  Na ") == "NA"

    def test_valid_levels_pass_through_lowercased(self) -> None:
        assert _coerce("low") == "low"
        assert _coerce("MEDIUM") == "medium"
        assert _coerce("High") == "high"

    def test_unknown_input_falls_back_to_medium(self) -> None:
        # Conservative fallback for anything that isn't NA/low/medium/high.
        assert _coerce("bogus") == "medium"
        assert _coerce(None) == "medium"
        assert _coerce(42) == "medium"


# --------------------------------------------------------------------------- #
# lookup_sensitivity — three-level resolution + last-resort default
# --------------------------------------------------------------------------- #
class TestLookupSensitivityFallbacks:
    def test_exact_property_type_hazard_hit(self) -> None:
        defaults = {
            "default": "medium",
            "by_property_type": {"Jail": {"default": "high", "drought": "low"}},
        }
        # Level 1: by_property_type[type][hazard]
        assert lookup_sensitivity(defaults, "Jail", "drought") == "low"

    def test_falls_back_to_property_type_default(self) -> None:
        defaults = {
            "default": "medium",
            "by_property_type": {"Jail": {"default": "high"}},
        }
        # Level 2: by_property_type[type].default (hazard not listed)
        assert lookup_sensitivity(defaults, "Jail", "unlisted_hazard") == "high"

    def test_unknown_property_type_falls_back_to_toplevel_default(self) -> None:
        defaults = {
            "default": "low",
            "by_property_type": {"Jail": {"default": "high"}},
        }
        # Level 3: property type absent from by_property_type -> top-level default.
        # (property_type is neither None nor "Other", so no per-type block matches.)
        assert lookup_sensitivity(defaults, "NoSuchType", "anything") == "low"

    def test_last_resort_default_when_toplevel_missing(self) -> None:
        # No top-level "default" key at all and an unknown property type:
        # the hard-coded "medium" last-resort keeps the pipeline robust.
        defaults: dict = {"by_property_type": {}}
        assert lookup_sensitivity(defaults, "NoSuchType", "anything") == "medium"

    def test_toplevel_default_is_coerced(self) -> None:
        # A top-level default of "na" is normalized through _coerce.
        defaults = {"default": "na", "by_property_type": {}}
        assert lookup_sensitivity(defaults, "NoSuchType", "anything") == "NA"

    def test_missing_by_property_type_key_is_tolerated(self) -> None:
        defaults = {"default": "high"}
        assert lookup_sensitivity(defaults, "Jail", "drought") == "high"


# --------------------------------------------------------------------------- #
# apply_adaptive_capacity — downgrade branches + unknown-condition handling
# --------------------------------------------------------------------------- #
def _facility(**kwargs) -> Facility:
    base = dict(
        bldg_id="B-1",
        bldg_name="Test Building",
        address="1 Test St",
        city="Somewhere",
        county="Somewhere",
        property_type="Office",
        construction_year=2000,
        latitude=37.0,
        longitude=-122.0,
    )
    base.update(kwargs)
    return Facility(**base)  # type: ignore[arg-type]


class TestApplyAdaptiveCapacity:
    def test_no_downgrades_returns_default(self) -> None:
        heuristic = AdaptiveCapacityHeuristic(default="high", downgrades=[])
        assert apply_adaptive_capacity(heuristic, _facility()) == "high"

    def test_construction_year_before_downgrade_matches(self) -> None:
        heuristic = AdaptiveCapacityHeuristic(
            default="high",
            downgrades=[
                AdaptiveCapacityDowngrade(
                    condition="construction_year_before", value=1950, capacity="low"
                )
            ],
        )
        assert apply_adaptive_capacity(heuristic, _facility(construction_year=1920)) == "low"
        # A modern building is not caught by the year threshold.
        assert apply_adaptive_capacity(heuristic, _facility(construction_year=2005)) == "high"

    def test_construction_year_none_does_not_match(self) -> None:
        heuristic = AdaptiveCapacityHeuristic(
            default="high",
            downgrades=[
                AdaptiveCapacityDowngrade(
                    condition="construction_year_before", value=1950, capacity="low"
                )
            ],
        )
        assert apply_adaptive_capacity(heuristic, _facility(construction_year=None)) == "high"

    def test_property_type_in_downgrade_matches(self) -> None:
        heuristic = AdaptiveCapacityHeuristic(
            default="high",
            downgrades=[
                AdaptiveCapacityDowngrade(
                    condition="property_type_in", value=["Modular", "Tent"], capacity="low"
                )
            ],
        )
        assert apply_adaptive_capacity(heuristic, _facility(property_type="Modular")) == "low"
        assert apply_adaptive_capacity(heuristic, _facility(property_type="Office")) == "high"

    def test_most_severe_matching_downgrade_wins(self) -> None:
        # An old modular building matches both downgrades; the lower capacity wins.
        heuristic = AdaptiveCapacityHeuristic(
            default="high",
            downgrades=[
                AdaptiveCapacityDowngrade(
                    condition="property_type_in", value=["Modular"], capacity="medium"
                ),
                AdaptiveCapacityDowngrade(
                    condition="construction_year_before", value=1950, capacity="low"
                ),
            ],
        )
        f = _facility(property_type="Modular", construction_year=1900)
        assert apply_adaptive_capacity(heuristic, f) == "low"

    def test_higher_capacity_downgrade_does_not_raise_current(self) -> None:
        # A matching downgrade whose capacity is >= current must not upgrade.
        heuristic = AdaptiveCapacityHeuristic(
            default="low",
            downgrades=[
                AdaptiveCapacityDowngrade(
                    condition="property_type_in", value=["Office"], capacity="high"
                )
            ],
        )
        assert apply_adaptive_capacity(heuristic, _facility(property_type="Office")) == "low"

    def test_unknown_condition_is_logged_and_skipped(self, caplog) -> None:
        heuristic = AdaptiveCapacityHeuristic(
            default="high",
            downgrades=[
                AdaptiveCapacityDowngrade(
                    condition="not_a_real_condition", value="whatever", capacity="low"
                )
            ],
        )
        with caplog.at_level(logging.WARNING):
            result = apply_adaptive_capacity(heuristic, _facility())
        # The unknown condition is skipped (continue), so default is retained.
        assert result == "high"
        assert any("unknown adaptive-capacity condition" in rec.message for rec in caplog.records)


# --------------------------------------------------------------------------- #
# _is_deterministic_categorical — internal branches on the live ensemble path
# --------------------------------------------------------------------------- #
def _hazard_result(indicator_results: list[IndicatorResult]) -> HazardResult:
    return HazardResult(
        hazard_id="wildfire",
        facility_bldg_id="B-1",
        current_score="high",
        service_life_score="high",
        indicator_results=indicator_results,
        risk_class=1,
    )


def _indicator(horizon_id: str, *, deterministic: bool) -> IndicatorResult:
    return IndicatorResult(
        indicator_name="in_hazard_zone",
        horizon_id=horizon_id,
        value=True,
        units=None,
        source_metadata={"deterministic_categorical": deterministic},
        ensemble=None,
    )


class TestIsDeterministicCategorical:
    def test_none_horizon_id_returns_false(self) -> None:
        result = _hazard_result([_indicator("baseline", deterministic=True)])
        assert _is_deterministic_categorical(result, None) is False

    def test_no_indicator_at_horizon_returns_false(self) -> None:
        # Indicators exist, but none carry the requested horizon_id.
        result = _hazard_result([_indicator("baseline", deterministic=True)])
        assert _is_deterministic_categorical(result, "end_of_century") is False

    def test_all_deterministic_categorical_returns_true(self) -> None:
        result = _hazard_result(
            [
                _indicator("baseline", deterministic=True),
                _indicator("baseline", deterministic=True),
            ]
        )
        assert _is_deterministic_categorical(result, "baseline") is True

    def test_ensemble_indicator_is_not_deterministic(self) -> None:
        ir = IndicatorResult(
            indicator_name="days_above",
            horizon_id="baseline",
            value=5.0,
            units="days",
            source_metadata={"deterministic_categorical": True},
            ensemble=(1.0, 2.0, 3.0),  # has an ensemble -> not deterministic-categorical
        )
        result = _hazard_result([ir])
        assert _is_deterministic_categorical(result, "baseline") is False
