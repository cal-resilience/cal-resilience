"""Array-native indicator kernels shared by the point and grid paths.

Proposal 0012 assesses every California census tract from per-cell indicators
(``docs/methods/tract_surface.md`` §2: indicators per cell, per run, then
weighted). The facility path computes the same indicators at one cell. The
kernels here hold that maths once, for arrays shaped ``(time, simulation, *S)``,
where ``*S`` is zero or more spatial dimensions (none at a facility, ``cell``
on the grid). The facility path runs them with no spatial dimension, and its
outputs are byte-identical to the code they replaced
(``tests/test_refactor_golden.py``).

Conventions:
- time is the first axis;
- NaN is missing data, never a value. A threshold comparison with NaN is
  False, as it always was;
- thresholds may be a scalar, or an array over ``*S`` (one per cell).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import xarray as xr

from cal_resilience.hazards._climate_utils import (
    annual_cdd,
    annual_concurrent_exceedance_days,
    annual_count_above,
    annual_count_below,
    annual_hdd,
    annual_mean,
    vapor_pressure_deficit,
)
from cal_resilience.hazards._drought_utils import (
    compute_spei_series,
    compute_spi_series,
    count_failed_pearson_months,
    daily_pet_hargreaves,
    daily_to_monthly,
    drought_fraction,
    subset_monthly_to_year_range,
)
from cal_resilience.hazards._ensemble import representative_runs

ENSEMBLE_DIM = "simulation"


# --------------------------------------------------------------------------- #
# Pooled thresholds
# --------------------------------------------------------------------------- #
def _percentile_1d(values: np.ndarray, q: float) -> float:
    """The facility path's pooled percentile: drop NaN, then ``np.percentile``."""
    values = values[~np.isnan(values)]
    if values.size == 0:
        return float("nan")
    return float(np.percentile(values, q))


def percentile_threshold_nd(da: xr.DataArray, q: float) -> xr.DataArray:
    """The ``q``-th percentile of ``da`` pooled over time and runs, per cell.

    The pool takes one representative run per GCM (``ensemble_handling.md``
    decision 2). Every cell is computed with the same 1-D routine the facility
    path uses, so a cell's threshold is exactly a facility's at that cell.
    Returns a DataArray over the remaining (spatial) dimensions; 0-d at a
    facility.
    """
    pooled = representative_runs(da)
    pool_dims = [d for d in ("time", ENSEMBLE_DIM) if d in pooled.dims]
    spatial = [d for d in pooled.dims if d not in pool_dims]
    arr = np.asarray(pooled.transpose(*pool_dims, *spatial).values)
    n_pool = int(np.prod(arr.shape[: len(pool_dims)]))
    cols = arr.reshape(n_pool, -1)
    out = np.array([_percentile_1d(cols[:, c], q) for c in range(cols.shape[1])], dtype=float)
    shape = arr.shape[len(pool_dims) :]
    coords = {d: pooled.coords[d] for d in spatial if d in pooled.coords}
    return xr.DataArray(out.reshape(shape), dims=spatial, coords=coords)


# --------------------------------------------------------------------------- #
# Run-length events
# --------------------------------------------------------------------------- #
def count_consecutive_events_nd(
    values: np.ndarray,
    years: np.ndarray,
    threshold: float | np.ndarray,
    min_length: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Annual counts of runs of at least ``min_length`` steps above ``threshold``.

    ``values`` has time on axis 0 and any trailing shape; ``years`` gives each
    time step's calendar year. Returns ``(unique_years, counts)``, where
    ``counts`` is int64 with shape ``(n_years, *values.shape[1:])``.

    Same rules as the loop it replaces:
    - a run is counted in the year it **starts**, so an event across 31 Dec
      belongs to the earlier year;
    - a run still going at the end of the series is counted;
    - NaN is not above the threshold, so it ends a run;
    - every year in ``years`` appears, with 0 where nothing happened.
    """
    values = np.asarray(values)
    years = np.asarray(years)
    if values.shape[0] != years.shape[0]:
        raise ValueError(f"{values.shape[0]} time steps but {years.shape[0]} years")
    unique_years, year_idx = np.unique(years, return_inverse=True)
    rest = values.shape[1:]
    hot = (values > threshold).reshape(values.shape[0], -1)  # NaN > x is False
    n_t, n_c = hot.shape
    counts = np.zeros((unique_years.size, n_c), dtype=np.int64)
    if n_t == 0 or n_c == 0:
        return unique_years, counts.reshape(unique_years.size, *rest)
    false_row = np.zeros((1, n_c), dtype=bool)
    starts = hot & ~np.concatenate([false_row, hot[:-1]])
    ends = hot & ~np.concatenate([hot[1:], false_row])
    # Within a column, starts and ends alternate in time order, so pairing the
    # k-th start with the k-th end (column-major order) recovers each run.
    s_col, s_t = np.nonzero(starts.T)
    _, e_t = np.nonzero(ends.T)
    keep = (e_t - s_t + 1) >= min_length
    np.add.at(counts, (year_idx[s_t[keep]], s_col[keep]), 1)
    return unique_years, counts.reshape(unique_years.size, *rest)


# --------------------------------------------------------------------------- #
# Heat
# --------------------------------------------------------------------------- #
#: Indicator name -> units, in the order the hazard reports them.
HEAT_INDICATORS: tuple[tuple[str, str], ...] = (
    ("annual_mean_max_temp", "degF"),
    ("days_above_threshold", "days_per_year"),
    ("heatwave_count", "events_per_year"),
    ("cdd_65f", "degree_days"),
    ("days_above_95f", "days_per_year"),
    ("days_above_100f", "days_per_year"),
)


def _climatology(annual: xr.DataArray) -> xr.DataArray:
    """Mean over the horizon's years (skipping NaN years), per run and cell."""
    dim = "year" if "year" in annual.dims else "time"
    return annual.mean(dim=dim, skipna=True)


def heatwave_climatology(tasmax_f: xr.DataArray, threshold: Any, min_length: int) -> xr.DataArray:
    """Mean annual count of heatwaves (runs of ``min_length`` days above
    ``threshold``) per run and cell. ``threshold`` is a scalar or a DataArray
    over the spatial dimensions."""
    other = [d for d in tasmax_f.dims if d != "time"]
    da = tasmax_f.transpose("time", *other)
    thr = np.asarray(
        threshold.transpose(*[d for d in other if d in threshold.dims]).values
        if isinstance(threshold, xr.DataArray)
        else threshold
    )
    _, counts = count_consecutive_events_nd(da.values, da["time"].dt.year.values, thr, min_length)
    mean = counts.mean(axis=0)
    coords = {d: da.coords[d] for d in other if d in da.coords}
    return xr.DataArray(mean, dims=other, coords=coords)


def daily_mean_f(tasmin_f: xr.DataArray, tasmax_f: xr.DataArray) -> xr.DataArray:
    """The daily mean temperature ``(tasmin + tasmax) / 2`` that degree days
    are counted on (``docs/methods/degree_days.md``).

    Refuses inputs that are not on the same days, runs and cells: left to
    align on its own, the sum would keep only what the two share and return
    fewer runs than the caller labels.
    """
    try:
        tasmin_f, tasmax_f = xr.align(tasmin_f, tasmax_f, join="exact")
    except ValueError as exc:
        raise ValueError(
            "tasmin and tasmax are not on the same days, runs and cells; "
            "the daily mean needs both for every value"
        ) from exc
    return (tasmin_f + tasmax_f) / 2.0


def heat_per_run(
    tasmax_f: xr.DataArray,
    eht_f: Any,
    *,
    tasmin_f: xr.DataArray,
    heatwave_min_days: int,
    cdd_base_f: float,
    absolute_thresholds_f: tuple[tuple[str, float], ...],
) -> dict[str, xr.DataArray]:
    """Every extreme-heat indicator as a horizon climatology, per run and cell.

    ``tasmax_f`` and ``tasmin_f`` are daily max and min temperature in °F,
    ``(time, simulation, *S)``, on the same days, runs and cells.
    ``eht_f`` is the extreme-heat threshold: a scalar at a facility, or a
    DataArray over ``*S``. Returns indicator name -> DataArray over
    ``(simulation, *S)``.

    Cooling degree days are counted on the daily mean, per
    ``docs/methods/degree_days.md``; every other indicator reads the daily
    maximum. ``tasmin_f`` is keyword-only so that a call written for the
    earlier signature fails instead of binding it to another argument.
    """
    out = {
        "annual_mean_max_temp": _climatology(annual_mean(tasmax_f)),
        "days_above_threshold": _climatology(annual_count_above(tasmax_f, eht_f)),
        "heatwave_count": heatwave_climatology(tasmax_f, eht_f, heatwave_min_days),
        "cdd_65f": _climatology(annual_cdd(daily_mean_f(tasmin_f, tasmax_f), base_f=cdd_base_f)),
    }
    for name, threshold_f in absolute_thresholds_f:
        out[name] = _climatology(annual_count_above(tasmax_f, threshold_f))
    return out


def threshold_value(da: xr.DataArray, q: float) -> Any:
    """:func:`percentile_threshold_nd`, as a Python float at a facility (no
    spatial dimension) and as a DataArray over the cells on the grid."""
    out = percentile_threshold_nd(da, q)
    return float(out) if out.ndim == 0 else out


# --------------------------------------------------------------------------- #
# Cold
# --------------------------------------------------------------------------- #
COLD_INDICATORS: tuple[tuple[str, str], ...] = (
    ("days_below_32f", "days_per_year"),
    ("hdd_65f", "degree_days"),
)


def cold_per_run(
    tasmin_f: xr.DataArray,
    tasmax_f: xr.DataArray,
    *,
    frost_threshold_f: float,
    hdd_base_f: float,
) -> dict[str, xr.DataArray]:
    """Frost days and heating degree days as horizon climatologies, per run and cell.

    Both inputs are °F, ``(time, simulation, *S)``, on the same axes. Heating
    degree days use the daily mean, estimated as ``(tasmin + tasmax) / 2``.
    """
    tmean_f = (tasmin_f + tasmax_f) / 2.0
    return {
        "days_below_32f": _climatology(annual_count_below(tasmin_f, frost_threshold_f)),
        "hdd_65f": _climatology(annual_hdd(tmean_f, base_f=hdd_base_f)),
    }


# --------------------------------------------------------------------------- #
# Wind
# --------------------------------------------------------------------------- #
WIND_INDICATORS: tuple[tuple[str, str], ...] = (("annual_max_daily_wind", "m_per_s"),)


def wind_per_run(wspeed: xr.DataArray) -> dict[str, xr.DataArray]:
    """The mean over the horizon of each year's maximum daily-mean wind, per run
    and cell. A year with no data is skipped, not counted as calm."""
    annual_max = wspeed.groupby("time.year").max("time", skipna=True)
    return {"annual_max_daily_wind": _climatology(annual_max)}


# --------------------------------------------------------------------------- #
# Drought (SPEI-12 and its SPI companion)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class DroughtRun:
    """One run's drought fractions over a horizon, and its failed fits."""

    spei_fraction: float
    spi_fraction: float
    failed_months: int


@dataclass(frozen=True)
class DroughtSeries:
    """One run's monthly SPEI-12 and SPI-12 from ``data_start_year``, and its
    failed fits. The fits use the 1961-1990 calibration only, so a longer
    record gives the same values for every month it shares with a shorter one
    (``tract_surface.md`` §2): one fit serves every horizon."""

    spei: np.ndarray
    spi: np.ndarray
    failed_months: int
    data_start_year: int

    def fractions(
        self, horizon_start_year: int, horizon_end_year: int, *, cutoff: float
    ) -> DroughtRun:
        """The horizon's share of months below ``cutoff``, for both indices."""
        window = {
            "data_start_year": self.data_start_year,
            "horizon_start_year": horizon_start_year,
            "horizon_end_year": horizon_end_year,
        }
        return DroughtRun(
            drought_fraction(subset_monthly_to_year_range(self.spei, **window), cutoff=cutoff),
            drought_fraction(subset_monthly_to_year_range(self.spi, **window), cutoff=cutoff),
            self.failed_months,
        )


def drought_series(
    precip_mm: np.ndarray,
    tmin_c: np.ndarray,
    tmax_c: np.ndarray,
    time_index: pd.DatetimeIndex,
    *,
    latitude: float,
    data_start_year: int,
) -> DroughtSeries:
    """SPEI-12 and SPI-12 for one run's daily record (``drought_spei.md``).

    Inputs run from ``data_start_year`` (the calibration start): precipitation
    in mm/day, temperatures in °C. PET is Hargreaves-Samani at ``latitude``
    (the cell centre's). The two indices share the monthly precipitation.
    ``failed_months`` counts calendar months whose Pearson III fit failed (#196).
    """
    daily_pet = daily_pet_hargreaves(
        daily_tmin_celsius=tmin_c,
        daily_tmax_celsius=tmax_c,
        latitude_degrees=latitude,
        day_of_year=time_index.dayofyear.to_numpy(),
    )
    monthly_precip = daily_to_monthly(precip_mm, time_index)
    monthly_pet = daily_to_monthly(daily_pet, time_index)
    spei_full = compute_spei_series(
        monthly_precip_mm=monthly_precip,
        monthly_pet_mm=monthly_pet,
        data_start_year=data_start_year,
    )
    failed = count_failed_pearson_months(
        monthly_precip,
        monthly_pet,
        data_start_year=data_start_year,
    )
    spi_full = compute_spi_series(monthly_precip, data_start_year=data_start_year)
    return DroughtSeries(spei_full, spi_full, failed, data_start_year)


def drought_run(
    precip_mm: np.ndarray,
    tmin_c: np.ndarray,
    tmax_c: np.ndarray,
    time_index: pd.DatetimeIndex,
    *,
    latitude: float,
    data_start_year: int,
    horizon_start_year: int,
    horizon_end_year: int,
    cutoff: float,
) -> DroughtRun:
    """SPEI-12 and SPI-12 drought fractions for one run (``drought_spei.md``).

    Inputs are one run's daily record from ``data_start_year`` (the calibration
    start) to at least ``horizon_end_year``: precipitation in mm/day,
    temperatures in °C. PET is Hargreaves-Samani at ``latitude`` (the cell
    centre's). The indices are fit on the whole record, then the fraction of
    the horizon's months below ``cutoff`` is taken. The two indices share the
    monthly precipitation. ``failed_months`` counts calendar months whose
    Pearson III fit failed (#196).
    """
    series = drought_series(
        precip_mm,
        tmin_c,
        tmax_c,
        time_index,
        latitude=latitude,
        data_start_year=data_start_year,
    )
    return series.fractions(horizon_start_year, horizon_end_year, cutoff=cutoff)


# --------------------------------------------------------------------------- #
# Compound fire weather (wildfire_methodology.md, Commitment 1)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class CompoundInputs:
    """The four daily fire-weather fields for one window, ``(time, simulation, *S)``."""

    tasmax: xr.DataArray
    vpd_kpa: xr.DataArray
    wspeed: xr.DataArray
    precip_ante: xr.DataArray


@dataclass(frozen=True)
class CompoundThresholds:
    """Baseline thresholds: floats at a facility, DataArrays over cells on the grid."""

    tasmax: Any
    vpd_kpa: Any
    wspeed: Any
    precip_ante_low: Any


def compound_inputs(
    tasmax: xr.DataArray,
    rh_pct: xr.DataArray,
    wspeed: xr.DataArray,
    pr: xr.DataArray,
    *,
    antecedent_days: int,
) -> CompoundInputs:
    """VPD from tasmax and minimum RH, and the antecedent-precipitation sum.

    The sum is rolled over the window it is given: the first
    ``antecedent_days - 1`` days of a horizon sum only the days inside it
    (``min_periods=1``), not the days before it. The per-cell engine must give
    each horizon its own window to match.
    """
    return CompoundInputs(
        tasmax=tasmax,
        vpd_kpa=vapor_pressure_deficit(tasmax, rh_pct),
        wspeed=wspeed,
        precip_ante=antecedent_sum(pr, antecedent_days),
    )


def antecedent_sum(pr: xr.DataArray, days: int) -> xr.DataArray:
    """The sum over each day and the ``days - 1`` before it, within ``pr``.

    NaN days are skipped; a window with no data at all is NaN
    (``min_count=1``, as ``rolling(min_periods=1).sum()``). This calls
    bottleneck's moving sum directly, which xarray also uses when it can. Its
    result for a column does not depend on the array around it. xarray's own
    fallback does: on some versions it sums a cell inside a grid differently,
    in float32, from the same cell alone, so a tract cell would not equal a
    facility in that cell.

    A window with no rain sums to exactly 0. A moving sum adds each new day and
    subtracts the one leaving, so a rain-free window used to carry a residue
    of about +/-1e-10 from earlier rain. California has rain-free 30-day windows
    on far more than 15% of baseline days, so the fuel-dryness threshold (the
    15th percentile) was one of those residues and decided the test. The sum is
    now exact and the window 180 days (corrected 2026-12-03,
    wildfire_methodology.md).
    """
    import bottleneck as bn

    axis = pr.get_axis_num("time")
    values = np.asarray(pr.values, dtype=np.float64)
    out = bn.move_sum(values, window=days, min_count=1, axis=axis)
    wet = np.where(np.isnan(values), np.nan, (values > 0.0).astype(np.float64))
    wet_days = bn.move_sum(wet, window=days, min_count=1, axis=axis)
    out = np.where(wet_days == 0.0, 0.0, out)
    return xr.DataArray(out, dims=pr.dims, coords=pr.coords)


def compound_thresholds(
    baseline: CompoundInputs, *, percentile: float, deficit_percentile: float
) -> CompoundThresholds:
    """Each variable's threshold, pooled over the baseline window.

    Each pool takes one representative run per GCM **of that variable**, so the
    four pools rest on different model sets (wspeed and hursmin publish fewer
    models than tasmax and pr). The daily test then intersects them.
    """
    return CompoundThresholds(
        tasmax=threshold_value(baseline.tasmax, percentile),
        vpd_kpa=threshold_value(baseline.vpd_kpa, percentile),
        wspeed=threshold_value(baseline.wspeed, percentile),
        precip_ante_low=threshold_value(baseline.precip_ante, deficit_percentile),
    )


def compound_days_per_run(
    inputs: CompoundInputs, thresholds: CompoundThresholds, *, n_required: int
) -> xr.DataArray:
    """Mean annual count of days on which at least ``n_required`` of the four
    tests hold together, per run and cell.

    tasmax carries the validity of the whole test: a day without temperature
    has no fire weather to evaluate, so a masked cell is NaN, not 0 (#199).
    """
    masks = [
        inputs.tasmax > thresholds.tasmax,
        inputs.vpd_kpa > thresholds.vpd_kpa,
        inputs.wspeed > thresholds.wspeed,
        inputs.precip_ante < thresholds.precip_ante_low,
    ]
    return annual_concurrent_exceedance_days(masks, n_required, valid=inputs.tasmax.notnull()).mean(
        "year", skipna=True
    )
