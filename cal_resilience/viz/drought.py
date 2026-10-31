"""Drought (SPEI-12) visualisation scaffolding.

Three plotters, all matplotlib-only and offline:

* :func:`plot_spei_timeseries` — a monthly SPEI series (the output of
  ``_drought_utils.compute_spei_series``) with the drought threshold
  shaded, optionally overlaying the per-GCM ensemble envelope.
* :func:`plot_drought_fraction_by_horizon` — the per-horizon
  ``spei_drought_fraction_12mo`` median with the p17-p83 ensemble
  spread and the medium/high threshold bands, read straight off a
  drought ``HazardResult``.
* :func:`plot_drought_fraction_map` — a portfolio scatter of facilities
  coloured by drought fraction or grade on a plain lon/lat axis.

These are written against the v0.1 result schema
(``IndicatorResult`` ensemble fields, indicator name
``spei_drought_fraction_12mo``) and the drought_spei.md threshold
convention (medium 0.20, high 0.30, SPEI cutoff -1.0). They are
exercised by tests on synthetic inputs now and intended for validation
against real portfolio output once the Cal-Adapt prefetch completes.

Nothing here fetches data or touches S3.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

import numpy as np

from cal_resilience.hazards._drought_utils import (
    DEFAULT_DROUGHT_CUTOFF,
    DEFAULT_SPEI_SCALE,
)

if TYPE_CHECKING:  # avoid importing matplotlib / heavy types at module load
    from matplotlib.axes import Axes

    from cal_resilience.hazards.base import HazardResult, IndicatorResult

# Indicator this module visualises.
DROUGHT_FRACTION_INDICATOR = "spei_drought_fraction_12mo"

# Grade palette, aligned with the workbook fills in
# scoring/excel_writer.py::SCORE_FILLS (green / amber / red / grey).
GRADE_COLORS: dict[str, str] = {
    "low": "#63BE7B",
    "medium": "#FFD666",
    "high": "#F8696B",
    "NA": "#D9D9D9",
}

# Default threshold bands for the fraction indicator (drought_spei.md
# §"Threshold values"). Overridable so a recalibrated config can drive
# the plot.
_DEFAULT_MEDIUM = 0.20
_DEFAULT_HIGH = 0.30


def _require_axes(ax: Axes | None) -> Axes:
    if ax is not None:
        return ax
    import matplotlib.pyplot as plt

    _, ax = plt.subplots(figsize=(9, 4))
    return ax


# --------------------------------------------------------------------------- #
# 1. SPEI monthly time series
# --------------------------------------------------------------------------- #
def plot_spei_timeseries(
    spei_values: Sequence[float] | np.ndarray,
    *,
    data_start_year: int,
    cutoff: float = DEFAULT_DROUGHT_CUTOFF,
    scale: int = DEFAULT_SPEI_SCALE,
    label: str | None = None,
    ax: Axes | None = None,
) -> Axes:
    """Plot a monthly SPEI series with the drought threshold shaded.

    Parameters
    ----------
    spei_values
        One value per month from January of ``data_start_year`` onward —
        i.e. the array returned by
        ``_drought_utils.compute_spei_series``. Leading NaN burn-in
        months are tolerated and simply leave a gap.
    data_start_year
        Calendar year of the first month in ``spei_values``.
    cutoff
        Drought threshold; months below it are shaded (default -1.0).
    scale
        SPEI scale in months, used only for the default title.
    label
        Optional series label (e.g. a GCM name) for the legend.
    ax
        Existing axis to draw on; a new figure is created if omitted.
    """
    import pandas as pd

    arr = np.asarray(spei_values, dtype=float)
    ax = _require_axes(ax)
    months = pd.date_range(f"{data_start_year}-01-01", periods=arr.size, freq="MS")

    ax.axhline(0.0, color="0.6", lw=0.8)
    ax.axhline(
        cutoff, color=GRADE_COLORS["high"], lw=1.0, ls="--", label=f"drought cutoff ({cutoff:g})"
    )
    ax.plot(months, arr, lw=1.0, color="#1f4e79", label=label or f"SPEI-{scale}")
    # Shade the drought excursions (below cutoff).
    ax.fill_between(
        months,
        arr,
        cutoff,
        where=arr < cutoff,
        color=GRADE_COLORS["high"],
        alpha=0.35,
        interpolate=True,
    )

    ax.set_ylabel(f"SPEI-{scale}")
    ax.set_xlabel("year")
    ax.set_title(f"SPEI-{scale} monthly series")
    ax.legend(loc="lower left", fontsize="small")
    return ax


# --------------------------------------------------------------------------- #
# 2. Per-horizon drought fraction with ensemble spread
# --------------------------------------------------------------------------- #
def _drought_indicators(result: HazardResult) -> list[IndicatorResult]:
    return [
        ir for ir in result.indicator_results if ir.indicator_name == DROUGHT_FRACTION_INDICATOR
    ]


def plot_drought_fraction_by_horizon(
    result: HazardResult,
    *,
    medium_threshold: float = _DEFAULT_MEDIUM,
    high_threshold: float = _DEFAULT_HIGH,
    ax: Axes | None = None,
) -> Axes:
    """Plot per-horizon SPEI-12 drought fraction with the p17-p83 spread.

    Reads the ``spei_drought_fraction_12mo`` ``IndicatorResult`` for each
    horizon off a drought ``HazardResult`` and draws the median (p50) as
    a marker with a p17-p83 error bar, over shaded medium/high threshold
    bands. This is the ensemble spread that the official-template
    workbook export currently omits (see the working-dir scoring
    review), surfaced for inspection.
    """
    indicators = _drought_indicators(result)
    if not indicators:
        raise ValueError(f"HazardResult carries no {DROUGHT_FRACTION_INDICATOR!r} indicators")

    ax = _require_axes(ax)
    x = np.arange(len(indicators))
    p50 = np.array([ir.p50 if ir.p50 is not None else np.nan for ir in indicators])
    p17 = np.array([ir.p17 if ir.p17 is not None else np.nan for ir in indicators])
    p83 = np.array([ir.p83 if ir.p83 is not None else np.nan for ir in indicators])
    labels = [ir.horizon_id for ir in indicators]

    # Threshold bands (low / medium / high).
    ax.axhspan(0.0, medium_threshold, color=GRADE_COLORS["low"], alpha=0.15)
    ax.axhspan(medium_threshold, high_threshold, color=GRADE_COLORS["medium"], alpha=0.20)
    ax.axhspan(high_threshold, 1.0, color=GRADE_COLORS["high"], alpha=0.18)

    lower = np.clip(p50 - p17, 0, None)
    upper = np.clip(p83 - p50, 0, None)
    ax.errorbar(
        x,
        p50,
        yerr=[lower, upper],
        fmt="o",
        color="#1f4e79",
        capsize=4,
        lw=1.2,
        label="median (p50), p17-p83 spread",
    )

    ax.set_xticks(x)
    ax.set_xticklabels(labels, rotation=20, ha="right")
    ax.set_ylim(0, 1)
    ax.set_ylabel("fraction of months SPEI-12 < -1.0")
    ax.set_title("Drought fraction by horizon")
    ax.legend(loc="upper left", fontsize="small")
    return ax


# --------------------------------------------------------------------------- #
# 3. Portfolio drought-fraction map
# --------------------------------------------------------------------------- #
# Rough California bounding box (lon_min, lon_max, lat_min, lat_max).
CALIFORNIA_EXTENT = (-124.5, -114.0, 32.5, 42.1)


def plot_drought_fraction_map(
    records: Sequence[Mapping[str, Any]],
    *,
    value_key: str = "fraction",
    grade_key: str | None = "grade",
    lat_key: str = "latitude",
    lon_key: str = "longitude",
    california_extent: bool = True,
    ax: Axes | None = None,
) -> Axes:
    """Scatter facilities on a plain lon/lat axis, coloured by drought risk.

    Parameters
    ----------
    records
        Iterable of mappings, each with latitude / longitude plus either
        a numeric ``value_key`` (continuous colouring) or a categorical
        ``grade_key`` ("low"/"medium"/"high"/"NA", discrete colouring
        from :data:`GRADE_COLORS`). Grade takes precedence when present
        on a record.
    value_key, grade_key, lat_key, lon_key
        Field names to read from each record.
    california_extent
        Clamp the axis to California's bounding box.
    ax
        Existing axis to draw on; a new square figure is created if
        omitted.
    """
    if ax is None:
        import matplotlib.pyplot as plt

        _, ax = plt.subplots(figsize=(6, 7))

    lons = np.array([float(r[lon_key]) for r in records], dtype=float)
    lats = np.array([float(r[lat_key]) for r in records], dtype=float)

    use_grades = grade_key is not None and all(
        grade_key in r and r[grade_key] is not None for r in records
    )
    if use_grades:
        colors = [GRADE_COLORS.get(str(r[grade_key]), GRADE_COLORS["NA"]) for r in records]
        ax.scatter(lons, lats, c=colors, s=40, edgecolor="0.3", linewidth=0.4)
        # Discrete legend.
        from matplotlib.lines import Line2D

        handles = [
            Line2D(
                [0],
                [0],
                marker="o",
                linestyle="",
                markerfacecolor=GRADE_COLORS[g],
                markeredgecolor="0.3",
                markersize=8,
                label=g,
            )
            for g in ("low", "medium", "high")
        ]
        ax.legend(handles=handles, title="drought grade", loc="lower left", fontsize="small")
    else:
        values = np.array([float(r[value_key]) for r in records], dtype=float)
        scat = ax.scatter(
            lons,
            lats,
            c=values,
            s=40,
            cmap="YlOrRd",
            vmin=0.0,
            vmax=1.0,
            edgecolor="0.3",
            linewidth=0.4,
        )
        cbar = ax.figure.colorbar(scat, ax=ax, shrink=0.7)
        cbar.set_label("fraction of months SPEI-12 < -1.0")

    if california_extent:
        lon_min, lon_max, lat_min, lat_max = CALIFORNIA_EXTENT
        ax.set_xlim(lon_min, lon_max)
        ax.set_ylim(lat_min, lat_max)
    ax.set_aspect("equal", adjustable="box")
    ax.set_xlabel("longitude")
    ax.set_ylabel("latitude")
    ax.set_title("Portfolio drought exposure")
    return ax
