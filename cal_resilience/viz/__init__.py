"""Plotting helpers for the framework's hazard outputs.

Matplotlib-only, dependency-light (no cartopy/geopandas), and free of any
data acquisition — every function takes already-computed arrays or
``HazardResult`` objects and draws onto a matplotlib ``Axes``. Safe to
import and exercise offline.
"""

from cal_resilience.viz.drought import (
    GRADE_COLORS,
    plot_drought_fraction_by_horizon,
    plot_drought_fraction_map,
    plot_spei_timeseries,
)

__all__ = [
    "GRADE_COLORS",
    "plot_drought_fraction_by_horizon",
    "plot_drought_fraction_map",
    "plot_spei_timeseries",
]
