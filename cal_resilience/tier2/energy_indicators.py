"""Tier 2 energy indicators — facility-level degree-day computation.

Computes HDD and CDD at user-configurable base temperatures for
Class 2 / Tier 2 facility-level resilience analysis. Methodologically
separate from the Class 1 LEED workbook hazards
(:mod:`cal_resilience.hazards.extreme_heat` ``cdd_65f``,
:mod:`cal_resilience.hazards.extreme_cold` ``hdd_65f``), which
continue to use the ASHRAE / Title 24 base 65 °F default and
**annual** aggregation only.

Use cases:

* Energy modelers comparing degree-day projections at building-
  specific cooling / heating setpoints (e.g., 72 °F cooling
  setpoint → CDD at base 72 °F).
* Multi-base sensitivity analysis (how does projected CDD change
  across a range of base temperatures?).
* Comparison against published TMY3 reference values at non-65 °F
  bases.
* **Monthly aggregation** (12 values / year / GCM) for shoulder-
  season analysis, peak-month identification, and seasonal
  cooling / heating load characterisation. Aligns with TMY3
  reference monthly summaries.
* Building-type-specific analysis (a hospital may use base 70 °F
  for cooling-setpoint analysis; a server room may use base 60 °F).

The computation is per-GCM in the LOCA2-Hybrid ensemble (15 bias-
adjusted GCMs), preserving the per-GCM dimension for the framework's
standard 17 / 50 / 83 percentile bracket. Inputs are daily mean
temperature in **°F** to match the rest of the framework's hazard
library (which converts Cal-Adapt's Kelvin output to Fahrenheit
before computing degree days).

See ``docs/methods/degree_days.md`` for the methodology context.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import TYPE_CHECKING, Literal, Union

from cal_resilience.hazards._ensemble import collapse_da_to_gcm

if TYPE_CHECKING:
    import pandas as pd
    import xarray as xr

IndicatorType = Literal["cdd", "hdd"]
AggregationType = Literal["monthly", "annual", "both"]

# The framework's LOCA2-Hybrid ensemble dimension is named
# ``simulation`` (per cal_resilience.hazards.extreme_heat); the Tier 2
# module is consistent with that.
DEFAULT_ENSEMBLE_DIM = "simulation"

# The framework's standard percentile bracket for ensemble
# aggregation (per docs/methods/ensemble_handling.md).
DEFAULT_PERCENTILES: tuple[float, float, float] = (17.0, 50.0, 83.0)

# Type alias for the "either DataArray or Dataset" return shape.
DegreeDayResult = Union["xr.DataArray", "xr.Dataset"]


def compute_degree_days_at_base(
    daily_mean_f: xr.DataArray,
    base_f: float,
    indicator_type: IndicatorType,
    aggregation: AggregationType = "both",
) -> DegreeDayResult:
    """Annual and / or monthly degree days at a single base temperature.

    Parameters
    ----------
    daily_mean_f
        Daily mean temperature in °F, typically computed as
        ``(tasmax + tasmin) / 2`` and converted from K via
        :func:`cal_resilience.hazards._climate_utils.to_fahrenheit`.
        Must include a ``time`` dim with daily timestamps; commonly
        also includes the ensemble ``simulation`` dim.
    base_f
        Base temperature in °F.
    indicator_type
        ``"cdd"`` (days where ``T_mean > base`` contribute) or
        ``"hdd"`` (days where ``T_mean < base`` contribute).
    aggregation
        ``"annual"`` returns one value per year per GCM (DataArray
        with ``year`` dim). ``"monthly"`` returns one value per
        month per year per GCM (DataArray with ``year`` and
        ``month`` dims). ``"both"`` (the default) returns a Dataset
        with ``annual`` and ``monthly`` data variables. The two
        per-GCM-per-year totals are mathematically equal:
        ``ds["monthly"].sum("month") == ds["annual"]``.

    Returns
    -------
    xarray.DataArray or xarray.Dataset
        Shape depends on ``aggregation`` (see above).
    """
    import xarray as xr

    if indicator_type == "cdd":
        daily = (daily_mean_f - base_f).clip(min=0.0)
    elif indicator_type == "hdd":
        daily = (base_f - daily_mean_f).clip(min=0.0)
    else:
        raise ValueError(f"indicator_type must be 'cdd' or 'hdd', got {indicator_type!r}")

    if aggregation == "annual":
        return _annual_sum(daily)
    if aggregation == "monthly":
        return _monthly_sum(daily)
    if aggregation == "both":
        return xr.Dataset(
            {
                "annual": _annual_sum(daily),
                "monthly": _monthly_sum(daily),
            }
        )
    raise ValueError(f"aggregation must be 'monthly', 'annual', or 'both', got {aggregation!r}")


def _annual_sum(daily: xr.DataArray) -> xr.DataArray:
    """Calendar-year totals of a daily DataArray.

    A year with no data totals NaN, not 0 -- ``min_count=1``. Without it an
    empty cell reports zero energy use, which reads as a real result (#199).
    """
    return daily.groupby("time.year").sum("time", min_count=1)


def _monthly_sum(daily: xr.DataArray) -> xr.DataArray:
    """Calendar-month totals reshaped to a (year, month) MultiIndex.

    ``daily`` is resampled to month-end totals and then the
    month-end timestamps are split into separate ``year`` and
    ``month`` dims so a downstream consumer can ``.sel(year=Y,
    month=M)`` cleanly. All other input dims are preserved.
    """
    monthly = daily.resample(time="ME").sum(min_count=1)
    monthly = monthly.assign_coords(
        year=("time", monthly.time.dt.year.values),
        month=("time", monthly.time.dt.month.values),
    )
    return monthly.set_index(time=("year", "month")).unstack("time")


def compute_degree_days_at_bases(
    daily_mean_f: xr.DataArray,
    base_temperatures_f: Iterable[float],
    indicator_type: IndicatorType,
    aggregation: AggregationType = "both",
) -> dict[int, DegreeDayResult]:
    """Degree days at multiple base temperatures, keyed by base.

    Parameters
    ----------
    daily_mean_f
        See :func:`compute_degree_days_at_base`.
    base_temperatures_f
        Iterable of base temperatures in °F. Bases are coerced to
        ``int`` (rounded to nearest) when used as dict keys.
    indicator_type
        ``"cdd"`` or ``"hdd"``.
    aggregation
        ``"monthly"``, ``"annual"``, or ``"both"`` (default).

    Returns
    -------
    dict[int, xarray.DataArray or xarray.Dataset]
        One entry per base. The value type matches what
        :func:`compute_degree_days_at_base` returns for the
        chosen ``aggregation``.
    """
    bases = list(base_temperatures_f)
    if not bases:
        raise ValueError("base_temperatures_f must contain at least one base")
    return {
        round(base): compute_degree_days_at_base(daily_mean_f, base, indicator_type, aggregation)
        for base in bases
    }


def aggregate_to_percentiles(
    degree_days: dict[int, DegreeDayResult],
    indicator_type: IndicatorType,
    percentiles: Iterable[float] = DEFAULT_PERCENTILES,
    ensemble_dim: str = DEFAULT_ENSEMBLE_DIM,
) -> pd.DataFrame:
    """Reduce per-GCM degree days to ensemble percentiles in long format.

    Runs are collapsed to one value per GCM first (decision 2, #355).

    Parameters
    ----------
    degree_days
        Output of :func:`compute_degree_days_at_bases`. Each dict
        value is either:

        * an :class:`xarray.Dataset` with ``annual`` and / or
          ``monthly`` data vars (when produced with
          ``aggregation="both"``), or
        * an :class:`xarray.DataArray` carrying just one of
          (``year``) or (``year``, ``month``) coords (when
          produced with ``aggregation="annual"`` or
          ``aggregation="monthly"``).
    indicator_type
        ``"cdd"`` or ``"hdd"``. Used to construct the ``indicator``
        column value (``f"{indicator_type}_{int(base)}f"``).
    percentiles
        Percentiles to compute across ``ensemble_dim``. Defaults to
        the framework's 17 / 50 / 83 bracket.
    ensemble_dim
        Name of the ensemble dim. Defaults to ``"simulation"``.
        When the input has no ensemble dim, the per-cell value is
        emitted for every requested percentile.

    Returns
    -------
    pandas.DataFrame
        Long-format columns: ``indicator``, ``aggregation``,
        ``year``, ``month``, ``percentile``, ``value``. Annual
        rows have ``month`` as ``pd.NA``; monthly rows have
        ``month`` in 1-12.
    """
    import pandas as pd

    rows: list[dict[str, object]] = []
    pct_list = [float(p) for p in percentiles]

    for base_f, item in degree_days.items():
        indicator_name = f"{indicator_type}_{int(base_f)}f"
        monthly_arr, annual_arr = _split_aggregations(item)
        # One vote per GCM before the percentiles (ensemble_handling.md
        # decision 2, #355): r1i1p1f1, else the median of that GCM's runs.
        if annual_arr is not None and ensemble_dim in annual_arr.dims:
            annual_arr = collapse_da_to_gcm(annual_arr, dim=ensemble_dim)
        if monthly_arr is not None and ensemble_dim in monthly_arr.dims:
            monthly_arr = collapse_da_to_gcm(monthly_arr, dim=ensemble_dim)

        if annual_arr is not None:
            rows.extend(
                _emit_annual_rows(
                    annual_arr,
                    indicator_name=indicator_name,
                    pct_list=pct_list,
                    ensemble_dim=ensemble_dim,
                )
            )
        if monthly_arr is not None:
            rows.extend(
                _emit_monthly_rows(
                    monthly_arr,
                    indicator_name=indicator_name,
                    pct_list=pct_list,
                    ensemble_dim=ensemble_dim,
                )
            )

    return pd.DataFrame(
        rows,
        columns=["indicator", "aggregation", "year", "month", "percentile", "value"],
    )


def _split_aggregations(
    item: DegreeDayResult,
) -> tuple[xr.DataArray | None, xr.DataArray | None]:
    """Return ``(monthly_da, annual_da)`` from a Dataset or DataArray."""
    import xarray as xr

    if isinstance(item, xr.Dataset):
        monthly = item.get("monthly")
        annual = item.get("annual")
        return monthly, annual
    if isinstance(item, xr.DataArray):
        if "month" in item.dims:
            return item, None
        return None, item
    raise TypeError(f"expected xr.DataArray or xr.Dataset, got {type(item).__name__}")


def _emit_annual_rows(
    annual_arr: xr.DataArray,
    indicator_name: str,
    pct_list: list[float],
    ensemble_dim: str,
) -> list[dict[str, object]]:
    import pandas as pd

    has_ensemble = ensemble_dim in annual_arr.dims
    out: list[dict[str, object]] = []
    for year_value in annual_arr["year"].values:
        slice_ = annual_arr.sel(year=year_value)
        for pct in pct_list:
            if has_ensemble:
                val = float(slice_.quantile(pct / 100.0, dim=ensemble_dim).values)
            else:
                val = float(slice_.values)
            out.append(
                {
                    "indicator": indicator_name,
                    "aggregation": "annual",
                    "year": int(year_value),
                    "month": pd.NA,
                    "percentile": float(pct),
                    "value": val,
                }
            )
    return out


def _emit_monthly_rows(
    monthly_arr: xr.DataArray,
    indicator_name: str,
    pct_list: list[float],
    ensemble_dim: str,
) -> list[dict[str, object]]:
    has_ensemble = ensemble_dim in monthly_arr.dims
    out: list[dict[str, object]] = []
    for year_value in monthly_arr["year"].values:
        for month_value in monthly_arr["month"].values:
            slice_ = monthly_arr.sel(year=year_value, month=month_value)
            for pct in pct_list:
                if has_ensemble:
                    val = float(slice_.quantile(pct / 100.0, dim=ensemble_dim).values)
                else:
                    val = float(slice_.values)
                out.append(
                    {
                        "indicator": indicator_name,
                        "aggregation": "monthly",
                        "year": int(year_value),
                        "month": int(month_value),
                        "percentile": float(pct),
                        "value": val,
                    }
                )
    return out


def parse_degree_day_indicator_name(
    indicator_name: str,
) -> tuple[IndicatorType, float] | None:
    """Parse a ``cdd_65f`` / ``hdd_72f``-style name into ``(type, base_f)``.

    Returns ``None`` if the name doesn't match the canonical pattern.
    """
    match = re.match(r"^(cdd|hdd)_(\d+)f$", indicator_name)
    if not match:
        return None
    indicator_type = match.group(1)
    base_f = float(match.group(2))
    return indicator_type, base_f  # type: ignore[return-value]


def generate_base_range(
    base_min_f: int,
    base_max_f: int,
    base_step_f: int = 1,
) -> list[int]:
    """Inclusive range of base temperatures in °F."""
    if base_min_f >= base_max_f:
        raise ValueError(f"base_min ({base_min_f}) must be < base_max ({base_max_f})")
    if base_step_f <= 0:
        raise ValueError(f"base_step must be positive, got {base_step_f}")
    return list(range(base_min_f, base_max_f + 1, base_step_f))
