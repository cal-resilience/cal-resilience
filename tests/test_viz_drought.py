"""Smoke tests for cal_resilience.viz.drought.

Headless (Agg backend), synthetic inputs, no S3 / no live data. These
validate the plotting scaffolding runs against the v0.1 result schema;
visual validation against real portfolio output happens once the
Cal-Adapt prefetch completes.
"""

from __future__ import annotations

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pytest

from cal_resilience.hazards._drought_utils import compute_spei_series
from cal_resilience.hazards.base import HazardResult, IndicatorResult
from cal_resilience.viz.drought import (
    GRADE_COLORS,
    plot_drought_fraction_by_horizon,
    plot_drought_fraction_map,
    plot_spei_timeseries,
)


@pytest.fixture(autouse=True)
def _close_figs():
    yield
    plt.close("all")


def _drought_result() -> HazardResult:
    horizons = {
        "baseline": [0.10, 0.14, 0.18, 0.12],
        "mid_century": [0.22, 0.28, 0.25, 0.31],
        "end_century": [0.35, 0.42, 0.38, 0.55],
    }
    irs = [
        IndicatorResult.from_ensemble(
            indicator_name="spei_drought_fraction_12mo",
            horizon_id=hid,
            values=vals,
            units="fraction",
        )
        for hid, vals in horizons.items()
    ]
    return HazardResult(
        hazard_id="drought",
        facility_bldg_id="SITE-09",
        current_score="low",
        service_life_score="high",
        indicator_results=irs,
        risk_class=1,
    )


def test_plot_spei_timeseries_returns_axes():
    n = 30 * 12
    rng = np.random.default_rng(0)
    spei = compute_spei_series(
        monthly_precip_mm=np.clip(50 + rng.normal(0, 10, n), 0, None),
        monthly_pet_mm=np.full(n, 55.0),
        data_start_year=1961,
        scale=12,
        calibration_year_initial=1961,
        calibration_year_final=1990,
    )
    ax = plot_spei_timeseries(spei, data_start_year=1961)
    # one SPEI line plus two reference axhlines (zero, cutoff)
    assert len(ax.lines) >= 2
    assert ax.get_ylabel() == "SPEI-12"


def test_plot_spei_timeseries_accepts_existing_axes_and_label():
    _, ax = plt.subplots()
    out = plot_spei_timeseries(
        np.array([np.nan, -0.5, -1.2, 0.3, -2.0]),
        data_start_year=2001,
        label="EC-Earth3",
        ax=ax,
    )
    assert out is ax
    labels = [ln.get_label() for ln in ax.lines]
    assert "EC-Earth3" in labels


def test_plot_drought_fraction_by_horizon_uses_ensemble_spread():
    result = _drought_result()
    ax = plot_drought_fraction_by_horizon(result)
    # three horizons on the x axis
    assert list(ax.get_xticks()) == [0, 1, 2]
    assert [t.get_text() for t in ax.get_xticklabels()] == [
        "baseline",
        "mid_century",
        "end_century",
    ]
    # an errorbar container exists (the p17-p83 spread)
    assert len(ax.containers) >= 1


def test_plot_drought_fraction_by_horizon_raises_without_indicator():
    empty = HazardResult(
        hazard_id="drought",
        facility_bldg_id="SITE-09",
        current_score="NA",
        service_life_score="NA",
        indicator_results=[],
        risk_class=1,
    )
    with pytest.raises(ValueError, match="no 'spei_drought_fraction_12mo'"):
        plot_drought_fraction_by_horizon(empty)


def test_plot_drought_fraction_map_continuous():
    records = [
        {"latitude": 37.8, "longitude": -122.3, "fraction": 0.15},
        {"latitude": 34.05, "longitude": -118.25, "fraction": 0.42},
        {"latitude": 38.58, "longitude": -121.49, "fraction": 0.28},
    ]
    ax = plot_drought_fraction_map(records, grade_key=None)
    assert len(ax.collections) >= 1
    # clamped to the California bounding box
    assert ax.get_xlim()[0] == pytest.approx(-124.5)


def test_plot_drought_fraction_map_grades():
    records = [
        {"latitude": 37.8, "longitude": -122.3, "grade": "low"},
        {"latitude": 34.05, "longitude": -118.25, "grade": "high"},
        {"latitude": 38.58, "longitude": -121.49, "grade": "medium"},
    ]
    ax = plot_drought_fraction_map(records)
    # discrete grade legend present
    legend = ax.get_legend()
    assert legend is not None
    assert legend.get_title().get_text() == "drought grade"


def test_grade_colors_cover_all_levels():
    assert set(GRADE_COLORS) >= {"low", "medium", "high", "NA"}
