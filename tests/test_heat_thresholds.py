"""The relative heat indicator's bands (#362, docs/methods/extreme_heat_thresholds.md).

``days_above_threshold`` counts days above a site's own 1961-1990 98th
percentile, so its baseline is ~7.3 days (2% of 365) everywhere by construction.
The bands must keep that baseline ``low`` (the fitting criterion shared with
drought, #275), and they are set as multiples of it because the projected change
is multiplicative.
"""

from __future__ import annotations

from cal_resilience import load_config

BASELINE_DAYS = 365.25 * 0.02  # by construction of a 98th-percentile threshold


def _bands():
    t = load_config().thresholds.get("extreme_heat", "days_above_threshold")
    assert t is not None
    return t


def test_baseline_bands_low_with_headroom() -> None:
    """statewide-run-015 measured the baseline at 6.7-7.8 days. Allow ~1.5x
    sampling spread before a site could band medium on its own baseline."""
    assert _bands().classify(BASELINE_DAYS * 1.5) == "low"


def test_bands_are_twice_and_four_times_the_baseline() -> None:
    t = _bands()
    assert t.classify(BASELINE_DAYS * 2.1) == "medium"
    assert t.classify(BASELINE_DAYS * 4.2) == "high"
    # The old additive 10/20 banded an end-century median (44.5 days) and a
    # mid-century median (23.5) both high; the recalibrated bands separate them.
    assert t.classify(23.5) == "medium"
    assert t.classify(44.5) == "high"
