"""Locks in the behaviour of NumericThreshold.classify().

The threshold-classification layer supports both ``ascending``
(higher value = worse category) and ``descending`` (lower value =
worse category) directions. The descending case is exercised in
``config/thresholds.yaml`` by ``drought.spei_12mo`` (more-negative
SPEI = drier = worse). These tests guarantee a careless future
refactor cannot quietly break either direction.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from cal_resilience.config import CategoricalThreshold, NumericThreshold


class TestAscendingDirection:
    """Higher value -> worse category. The default for most hazards."""

    @pytest.fixture()
    def t(self) -> NumericThreshold:
        return NumericThreshold(
            medium_lower_bound=10.0,
            high_lower_bound=20.0,
            direction="ascending",
        )

    def test_below_medium_bound_is_low(self, t: NumericThreshold) -> None:
        assert t.classify(0.0) == "low"
        assert t.classify(9.999) == "low"

    def test_at_medium_bound_is_medium(self, t: NumericThreshold) -> None:
        # Inclusive on the left of the medium band.
        assert t.classify(10.0) == "medium"
        assert t.classify(15.0) == "medium"
        assert t.classify(19.999) == "medium"

    def test_at_high_bound_is_high(self, t: NumericThreshold) -> None:
        # Inclusive on the left of the high band.
        assert t.classify(20.0) == "high"
        assert t.classify(100.0) == "high"

    def test_none_is_na(self, t: NumericThreshold) -> None:
        assert t.classify(None) == "NA"


class TestDescendingDirection:
    """Lower value -> worse category. Used by drought.spei_12mo."""

    @pytest.fixture()
    def t(self) -> NumericThreshold:
        # Mirrors the SPEI calibration: -1.0 medium boundary, -1.5
        # high boundary. More-negative SPEI = drier = worse.
        return NumericThreshold(
            medium_lower_bound=-1.0,
            high_lower_bound=-1.5,
            direction="descending",
        )

    def test_above_medium_bound_is_low(self, t: NumericThreshold) -> None:
        # SPEI = 0 (neutral) or positive (wetter than baseline) -> low
        assert t.classify(0.0) == "low"
        assert t.classify(0.5) == "low"
        assert t.classify(-0.999) == "low"

    def test_between_bounds_is_medium(self, t: NumericThreshold) -> None:
        # SPEI in (-1.5, -1.0] -> medium drought
        assert t.classify(-1.0) == "medium"
        assert t.classify(-1.25) == "medium"
        assert t.classify(-1.499) == "medium"

    def test_below_high_bound_is_high(self, t: NumericThreshold) -> None:
        # SPEI <= -1.5 -> high (severe drought territory)
        assert t.classify(-1.5) == "high"
        assert t.classify(-2.0) == "high"

    def test_none_is_na(self, t: NumericThreshold) -> None:
        assert t.classify(None) == "NA"


class TestDirectionDefault:
    """Missing direction in YAML defaults to ascending — backward compat."""

    def test_default_is_ascending(self) -> None:
        t = NumericThreshold(medium_lower_bound=10.0, high_lower_bound=20.0)
        assert t.direction == "ascending"
        # Confirm classification follows ascending semantics.
        assert t.classify(0.0) == "low"
        assert t.classify(15.0) == "medium"
        assert t.classify(25.0) == "high"


class TestInvalidDirection:
    """Bogus direction strings fail at config-load time, not at runtime."""

    def test_invalid_direction_raises(self) -> None:
        with pytest.raises(ValidationError):
            NumericThreshold(
                medium_lower_bound=10.0,
                high_lower_bound=20.0,
                direction="sideways",  # type: ignore[arg-type]
            )


class TestCategoricalUnaffectedByDirection:
    """Categorical thresholds (FHSZ, FEMA flood zone, tsunami in/out)
    do not carry a direction — the YAML mapping is explicit per class."""

    def test_categorical_classify_is_lookup(self) -> None:
        t = CategoricalThreshold(
            categorical={"non_classified": "low", "moderate": "medium", "high": "high"}
        )
        assert t.classify("non_classified") == "low"
        assert t.classify("moderate") == "medium"
        assert t.classify("high") == "high"
        assert t.classify(None) == "NA"
        # Unknown string falls through to NA.
        assert t.classify("some_unknown_class") == "NA"


class TestNaNIsNotAScore:
    """NaN means the indicator could not be computed. It is not a value.

    Before #196 it reached the comparison chain, where every comparison against
    NaN is False -- so it fell through every band and returned "high", in BOTH
    directions. A facility whose SPEI fit failed outright was reported as high
    drought risk with full confidence. An unusable input became a maximally
    alarming output, indistinguishable downstream from a real high score.

    Found on the CDCR rung: 2 facilities x 3 horizons scored "high" drought off
    an all-NaN SPEI series.
    """

    @pytest.mark.parametrize("direction", ["ascending", "descending"])
    def test_nan_is_na_not_high(self, direction: str) -> None:
        t = NumericThreshold(medium_lower_bound=0.20, high_lower_bound=0.30, direction=direction)
        assert t.classify(float("nan")) == "NA"

    @pytest.mark.parametrize("direction", ["ascending", "descending"])
    def test_numpy_nan_too(self, direction: str) -> None:
        """np.nan is a Python float, but np.float64('nan') is not -- and the
        hazards feed values straight out of numpy arrays."""
        import numpy as np

        t = NumericThreshold(medium_lower_bound=0.20, high_lower_bound=0.30, direction=direction)
        assert t.classify(np.nan) == "NA"
        assert t.classify(float(np.float64("nan"))) == "NA"

    def test_real_values_are_unaffected(self) -> None:
        t = NumericThreshold(medium_lower_bound=0.20, high_lower_bound=0.30, direction="ascending")
        assert t.classify(0.05) == "low"
        assert t.classify(0.25) == "medium"
        assert t.classify(0.45) == "high"
        # the boundaries still belong to the band they always did
        assert t.classify(0.20) == "medium"
        assert t.classify(0.30) == "high"

    def test_infinity_still_scores(self) -> None:
        """+/-inf is a value, however extreme, and is left alone -- only NaN
        means 'could not compute'."""
        t = NumericThreshold(medium_lower_bound=0.20, high_lower_bound=0.30, direction="ascending")
        assert t.classify(float("inf")) == "high"
        assert t.classify(float("-inf")) == "low"
