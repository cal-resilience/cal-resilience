"""Shared helpers for climate-indicator computation.

These helpers are intentionally thin NumPy/xarray wrappers — they have no
opinion about which data source produced the input DataArray. Hazard
modules compose them to build their indicators.

Every function assumes the caller has:

1. Reduced spatial dimensions (latitude/longitude) to a single point, e.g.
   by ``.mean(["x", "y"])`` or nearest-cell selection.
2. Reduced ensemble dimensions (simulation, scenario) to one member, e.g.
   by ``.mean("simulation")`` — or kept them, in which case the returned
   scalar/series is the ensemble average.

Temperatures are accepted in Kelvin or degrees Fahrenheit and converted
internally based on the DataArray's ``units`` attribute.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import xarray as xr

from cal_resilience.hazards._ensemble import representative_runs, select_gcm_runs

# Kelvin ↔ Fahrenheit conversion helpers.
KELVIN_OFFSET = 273.15


def to_fahrenheit(da: xr.DataArray) -> xr.DataArray:
    """Return ``da`` in degrees Fahrenheit.

    Respects the ``units`` attribute if present: ``K`` / ``kelvin`` are
    converted; ``degC`` / ``C`` are converted; ``F`` / ``degF`` pass
    through unchanged. If ``units`` is missing, assumes Kelvin (climakitae's
    LOCA2-Hybrid default).
    """
    units = str(da.attrs.get("units", "K")).strip().lower()
    if units in {"f", "degf", "fahrenheit"}:
        return da
    if units in {"c", "degc", "celsius"}:
        return da * 9.0 / 5.0 + 32.0
    # Default to Kelvin
    return (da - KELVIN_OFFSET) * 9.0 / 5.0 + 32.0


def reduce_to_point(da: xr.DataArray, *, preserve_simulation: bool = True) -> xr.DataArray:
    """Collapse spatial dimensions down to a point timeseries.

    climakitae returns a DataArray with at least a ``time`` dimension and
    often ``simulation``, ``x``, ``y`` (or ``lat`` / ``lon``),
    ``scenario``, and ``downscaling_method``. By default spatial and
    scenario dimensions are averaged and the ``simulation`` dimension is
    preserved so downstream code can compute per-GCM indicators. Pass
    ``preserve_simulation=False`` for the legacy behaviour (collapse the
    ensemble to a single timeseries); that is appropriate only for
    smoke tests where the simulation dim is known to be length 1.

    An array with a ``cell`` dimension is refused. Averaging daily series
    across LOCA2 cells before computing an indicator is the bounding-box mean
    that ``cal_adapt_data_acquisition.md`` rejects, and the per-cell engine
    (proposal 0012, ``tract_surface.md`` §2) must never route through here.
    Other spatial dimensions (``lat`` / ``lon`` / ``x`` / ``y``) are still
    averaged: the climakitae fallback relies on its 2x2 box.
    """
    if "cell" in da.dims:
        raise ValueError(
            "reduce_to_point refuses an array with a 'cell' dimension: indicators "
            "are computed per cell, never on a cross-cell average (tract_surface.md §2)"
        )
    for dim in list(da.dims):
        if dim == "time":
            continue
        if dim == "simulation" and preserve_simulation:
            continue
        da = da.mean(dim=dim, skipna=True)
    return da


def per_member_indicator(da: xr.DataArray) -> xr.DataArray:
    """Return a ``(time, simulation)`` DataArray ready for per-GCM work.

    ``reduce_to_point(da, preserve_simulation=True)``, then one vote per GCM
    (``ensemble_handling.md`` decision 2, #355): a GCM's ``r1i1p1f1`` run is kept
    and its other runs dropped; a GCM without ``r1i1p1f1`` keeps all its runs,
    which :meth:`IndicatorResult.from_ensemble` median-collapses. If the input
    has no ``simulation`` dimension a singleton one is added so downstream code
    can treat every array uniformly.
    """
    reduced = reduce_to_point(da, preserve_simulation=True)
    if "simulation" not in reduced.dims:
        return reduced.expand_dims({"simulation": 1})
    return select_gcm_runs(reduced)


def annual_mean(da: xr.DataArray) -> xr.DataArray:
    """Return the mean of ``da`` over each calendar year."""
    return da.groupby("time.year").mean("time", skipna=True)


def _count_preserving_gaps(mask: xr.DataArray, da: xr.DataArray) -> xr.DataArray:
    """Sum a threshold mask per year, propagating NaN for all-missing years.

    ``annual_cdd`` / ``annual_hdd`` solve the same problem with ``min_count=1``
    alone, but a threshold COMPARISON needs this extra step: ``da < threshold``
    is boolean, and NaN compares False, so the missing-ness is destroyed before
    the sum ever runs and ``min_count`` has nothing left to detect.

    That is how an all-NaN cell reported ``frost_p50=0.0`` -- zero frost days,
    indistinguishable from a genuinely frost-free site -- while the HDD computed
    from the same empty array correctly came back NaN. The facility then scored
    "low" for extreme cold off a number that meant "there was no data" (#199).

    Restoring NaN before the sum lets ``min_count=1`` do its job.
    """
    return mask.where(da.notnull()).groupby("time.year").sum("time", min_count=1)


def annual_count_above(da: xr.DataArray, threshold: float) -> xr.DataArray:
    """Annual count of days (or timesteps) where ``da`` exceeds ``threshold``.

    A year with no data counts NaN, not 0 -- see :func:`_count_preserving_gaps`.
    """
    return _count_preserving_gaps(da > threshold, da)


def annual_count_below(da: xr.DataArray, threshold: float) -> xr.DataArray:
    """Annual count of days (or timesteps) where ``da`` falls below ``threshold``.

    Mirror of :func:`annual_count_above`. Used by ``extreme_cold`` for
    frost-day counts (``days_below_32f``). A year with no data counts NaN,
    not 0.
    """
    return _count_preserving_gaps(da < threshold, da)


def annual_cdd(da_f: xr.DataArray, base_f: float = 65.0) -> xr.DataArray:
    """Annual cooling degree days, given daily mean temperature in °F.

    ``CDD = Σ max(tmean - base, 0)`` over each calendar year, with
    ``tmean = (tasmin + tasmax) / 2`` (``docs/methods/degree_days.md``). A
    base of 65°F is the ASHRAE / HVAC convention.

    The ``min_count=1`` argument propagates NaN for years where the
    input series is entirely missing (e.g. data-gap or all-NaN edge-of-
    domain cells). Without it, xarray's default ``skipna=True`` would
    return 0 for an all-NaN year, which the indicator layer cannot
    distinguish from a real "0 cooling degree days" reading.
    """
    excess = (da_f - base_f).clip(min=0.0)
    return excess.groupby("time.year").sum("time", min_count=1)


def annual_hdd(da_f: xr.DataArray, base_f: float = 65.0) -> xr.DataArray:
    """Annual heating degree days, given daily mean temperature in °F.

    ``HDD = Σ max(base - tmean, 0)`` over each calendar year. A base of
    65°F is the ASHRAE / HVAC convention. Mirror of :func:`annual_cdd`;
    feeds the ``extreme_cold`` hazard's heating-load indicator.

    See :func:`annual_cdd` for the ``min_count=1`` rationale — same
    invariant: an all-NaN year must return NaN, not silently 0.
    """
    deficit = (base_f - da_f).clip(min=0.0)
    return deficit.groupby("time.year").sum("time", min_count=1)


def percentile_threshold(da: xr.DataArray, percentile: float) -> float:
    """Return the N-th percentile of ``da`` (e.g. 98 for the Extreme Heat
    Threshold).

    Uses ``numpy`` rather than xarray's quantile so NaNs are handled
    consistently across dask-backed and in-memory arrays.

    The pool takes one representative run per GCM (``r1i1p1f1``, else the
    lowest-numbered member) so every model contributes equally to the
    threshold, not in proportion to its run count (#355).
    """
    values = np.asarray(representative_runs(da).values).ravel()
    values = values[~np.isnan(values)]
    if values.size == 0:
        return float("nan")
    return float(np.percentile(values, percentile))


def count_consecutive_events(
    da: xr.DataArray, threshold: float, min_length: int = 3
) -> xr.DataArray:
    """Annual count of events where ``da`` exceeds ``threshold`` for at
    least ``min_length`` consecutive timesteps.

    Assumes ``da`` is daily with a ``time`` coordinate. Returns one value
    per calendar year. An event that straddles the year boundary is
    attributed to its starting year.
    """
    if "time" not in da.dims:
        raise ValueError("count_consecutive_events requires a 'time' dimension")
    # The run-length maths lives in one place, shared with the per-cell engine.
    from cal_resilience.hazards._kernels import count_consecutive_events_nd

    series = da.transpose("time", ...)
    unique_years, counts = count_consecutive_events_nd(
        np.asarray(series.values).reshape(series.sizes["time"]),
        series["time"].dt.year.values,
        threshold,
        min_length,
    )
    return xr.DataArray(
        data=counts,
        dims=["year"],
        coords={"year": [int(y) for y in unique_years]},
    )


def _scalar(result: xr.DataArray | float | Any) -> float:
    """Collapse a 0- or 1-D xarray result down to a Python float."""
    if isinstance(result, xr.DataArray):
        return float(result.mean().values)
    return float(result)


def summarise_annual(series: xr.DataArray) -> float:
    """Return the mean over the ``year`` dimension as a Python float."""
    if "year" in series.dims:
        return _scalar(series.mean("year"))
    return _scalar(series)


def vapor_pressure_deficit(temp: xr.DataArray, rh_pct: xr.DataArray) -> xr.DataArray:
    """Vapour-pressure deficit (kPa) from temperature and relative humidity (%).

    Saturation vapour pressure uses the Tetens formula
    ``es = 0.6108 * exp(17.27 * Tc / (Tc + 237.3))`` kPa (Tc in °C); the deficit
    is ``VPD = es * (1 - RH/100)``. Higher VPD means drier air (a fire-weather
    driver). ``temp`` may be Kelvin / °C / °F — converted from its ``units``
    attribute (default Kelvin, the LOCA2-Hybrid default); ``rh_pct`` is percent,
    clipped to [0, 100]. Inputs are aligned on shared coords (inner join), so a
    ``(time, simulation)`` pair returns a ``(time, simulation)`` VPD field over
    the members both carry.
    """
    units = str(temp.attrs.get("units", "K")).strip().lower()
    if units in {"f", "degf", "fahrenheit"}:
        tc = (temp - 32.0) * 5.0 / 9.0
    elif units in {"c", "degc", "celsius"}:
        tc = temp
    else:
        tc = temp - KELVIN_OFFSET
    tc_a, rh_a = xr.align(tc, rh_pct.clip(0.0, 100.0), join="inner")
    es = 0.6108 * np.exp(17.27 * tc_a / (tc_a + 237.3))
    return es * (1.0 - rh_a / 100.0)


def annual_concurrent_exceedance_days(
    masks: list[xr.DataArray],
    n_required: int,
    valid: xr.DataArray | None = None,
) -> xr.DataArray:
    """Annual count of days where at least ``n_required`` of the boolean daily
    ``masks`` hold simultaneously.

    Each mask is a ``(time, simulation)`` boolean DataArray (e.g. ``tasmax >
    p85``). Masks are aligned on shared coords (inner join), summed per day,
    thresholded at ``n_required``, and summed per calendar year — the compound
    fire-weather-day count, computed independently for each ensemble member.
    This is the concurrent-exceedance primitive behind the wildfire
    compound-triggering indicator (docs/methods/wildfire_methodology.md).

    A day with no data counts NaN, not "no exceedance", and a year of them
    counts NaN rather than zero compound days.

    That distinction is load-bearing and easy to lose, because the masks arrive
    already boolean: ``tasmax > threshold`` is False for NaN, so the missing-ness
    is destroyed before this function sees it. Pass ``valid`` -- typically
    ``tasmax.notnull()`` -- to restore it. Without it, a masked LOCA2 cell (a
    coordinate over water) reports **0 compound fire-weather days**,
    indistinguishable from a genuinely benign site, and wildfire scores "low"
    off an absence of data. Same defect as #199's frost count and the
    daily_to_monthly zero-laundering.
    """
    aligned = xr.align(*masks, join="inner")
    total = sum(m.astype("int8") for m in aligned)
    concurrent = (total >= n_required).astype("float64")
    if valid is not None:
        concurrent = concurrent.where(xr.align(valid, concurrent, join="right")[0])
    return concurrent.groupby("time.year").sum("time", min_count=1)
