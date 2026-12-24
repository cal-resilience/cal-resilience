"""SPEI computation helpers for the drought hazard.

Thin wrappers around the upstream ``climate-indices`` package so the
drought hazard module can plug Cal-Adapt fetches into a tested SPEI
pipeline. The helpers know nothing about Cal-Adapt; they take NumPy
arrays and return NumPy arrays.

The full methodology is documented in
``docs/methods/drought_spei.md``. Briefly:

1. Daily tmin / tmax / tmean (Celsius) feed Hargreaves-Samani PET.
2. Daily PET aggregates to monthly PET totals.
3. Daily precipitation aggregates to monthly precipitation totals.
4. Monthly P and PET feed SPEI fitted against the 1961-1990
   baseline.
5. The SPEI fraction below the configured cutoff (-1.5) over the
   horizon period is the indicator value.

Distribution choice: ``Distribution.pearson`` (Pearson Type III).
Vicente-Serrano's original paper used log-logistic, but the
upstream ``climate-indices`` package as of 2.4 ships only
Pearson Type III and Gamma — see the methods doc for the choice
record.
"""

from __future__ import annotations

import calendar

import numpy as np
import pandas as pd

from cal_resilience.hazards._penman_monteith import extraterrestrial_radiation

# Calibration period used by the framework. Matches extreme_heat's EHT
# calibration and the CDCR / DSH roadmap convention.
CALIBRATION_YEAR_INITIAL: int = 1961
CALIBRATION_YEAR_FINAL: int = 1990

# SPEI scale (months) for the v0.1 indicator. 12-month captures
# multi-month drought relevant to building water-supply, cooling-tower
# makeup, and fire-season fuel-moisture amplification.
DEFAULT_SPEI_SCALE: int = 12

#: SPEI a month must fall STRICTLY BELOW to count as in drought -- the
#: comparison in drought_fraction is `<`, not `<=`. -1.5 is McKee's (1993)
#: "severe drought" bar, adopted 2026-10-13 (#383) after the re-sweep on
#: corrected precipitation (docs/prototype_runs/019_drought_resweep.md).
#:
#: It replaces -2.0 (adopted 2026-09-10), whose case -- "-1.0 saturates" --
#: was measured on an SPEI with precipitation 86,400x too small. Corrected,
#: no cutoff saturates; -1.5 with bands at 2x / 4x its baseline spreads both
#: future horizons.
#:
#: Kept in step with config/hazards.yaml drought.params.spei_cutoff, which
#: overrides it. They must agree: this is the fallback when the key is absent,
#: and a divergence would mean a config missing one line silently computes a
#: different number than the shipped one.
DEFAULT_DROUGHT_CUTOFF: float = -1.5

KELVIN_OFFSET: float = 273.15


#: A precipitation flux of 1 kg m-2 s-1 is 1 mm of water per second.
SECONDS_PER_DAY: float = 86_400.0

#: LOCA2-Hybrid publishes ``pr`` as a mass flux (CF ``precipitation_flux``).
PRECIP_FLUX_UNITS = frozenset(
    {"kg m-2 s-1", "kg m^-2 s^-1", "kg/m2/s", "kg m-2 s^-1", "mm s-1", "mm/s"}
)
PRECIP_DAILY_UNITS = frozenset({"mm/day", "mm day-1", "mm d-1", "mm/d"})

#: Floating-point warnings silenced around the climate_indices SPEI/SPI calls.
#: For a near-normal month (|L-skew| <= 1e-6) ``lmoments.fit`` returns
#: skew = 0.0, a valid fit, and ``compute._minimum_possible`` then divides 4 by
#: that skew: the bound is NaN, its comparisons are False, and no value is
#: clipped, which is right for a normal shape. The output equals a skew of
#: 1e-9 exactly, so the warnings carry no information.
_NEAR_NORMAL_FIT_WARNINGS: dict[str, str] = {"divide": "ignore", "invalid": "ignore"}

#: Bounds on a record's mean daily precipitation, in mm/day, outside which the
#: units cannot be right. California's driest LOCA2 cells average ~0.1 mm/day
#: and its wettest under 10; a flux mislabelled as mm/day averages ~1e-5.
PLAUSIBLE_MEAN_PRECIP_MM_PER_DAY: tuple[float, float] = (1e-3, 100.0)


def precip_to_mm_per_day(values: np.ndarray, units: str | None) -> np.ndarray:
    """Daily precipitation in mm/day, from a flux or an mm/day series.

    SPEI's water balance is P - PET with both in mm, so ``pr`` must be
    converted before it is aggregated (``docs/methods/drought_spei.md``).
    LOCA2-Hybrid delivers kg m-2 s-1. The drought hazard used to assume mm/day
    and skip this step, which put precipitation into SPEI 86,400x too small
    (#383). Missing or unrecognised units therefore raise rather than guess.
    """
    key = " ".join(str(units).strip().lower().split()) if units is not None else ""
    out = np.asarray(values, dtype=float)
    if key in PRECIP_FLUX_UNITS:
        out = out * SECONDS_PER_DAY
    elif key not in PRECIP_DAILY_UNITS:
        raise ValueError(
            f"precipitation units {units!r} are not a recognised flux or mm/day; "
            "refusing to compute SPEI on unconverted precipitation (#383)"
        )
    finite = out[np.isfinite(out)]
    if finite.size:
        lo, hi = PLAUSIBLE_MEAN_PRECIP_MM_PER_DAY
        mean = float(finite.mean())
        if not lo <= mean <= hi:
            raise ValueError(
                f"mean daily precipitation {mean:.3g} mm/day (units {units!r}) is outside "
                f"[{lo}, {hi}]; the units are almost certainly wrong (#383)"
            )
    return out


def kelvin_to_celsius(values: np.ndarray) -> np.ndarray:
    """Convert a NumPy array of Kelvin values to Celsius."""
    return np.asarray(values, dtype=float) - KELVIN_OFFSET


def daily_pet_hargreaves(
    daily_tmin_celsius: np.ndarray,
    daily_tmax_celsius: np.ndarray,
    latitude_degrees: float,
    *,
    day_of_year: np.ndarray,
) -> np.ndarray:
    """Daily PET (mm/day) via Hargreaves-Samani (FAO-56 eq. 52).

    ``0.0023 * (tmean + 17.8) * sqrt(tmax - tmin) * 0.408 * Ra``, with tmean
    the mean of tmin and tmax and Ra the extraterrestrial radiation for each
    day's own calendar day at the cell-centre latitude (``drought_spei.md``).

    ``day_of_year`` is required. ``climate_indices.eto.eto_hargreaves``, used
    here until the 2026-12-03 correction, takes no dates: it cuts a long series
    into 366-day rows and reads the column as the day of year, so on a
    multi-decade Gregorian record the radiation season drifts by about 0.75
    day a year (peak PET in early October by 2099 instead of late June).
    """
    tmin = np.asarray(daily_tmin_celsius, dtype=float)
    tmax = np.asarray(daily_tmax_celsius, dtype=float)
    doy = np.asarray(day_of_year)
    if not tmin.shape == tmax.shape == doy.shape:
        raise ValueError(
            f"tmin {tmin.shape}, tmax {tmax.shape} and day_of_year {doy.shape} must match"
        )
    diurnal = tmax - tmin
    # A day with tmin > tmax has no Hargreaves PET (NaN, as the package gave).
    root = np.sqrt(np.where(diurnal >= 0.0, diurnal, np.nan))
    ra = extraterrestrial_radiation(doy, latitude_degrees)
    return 0.0023 * ((tmin + tmax) / 2.0 + 17.8) * root * 0.408 * ra


def daily_to_monthly(values: np.ndarray, time_index: pd.DatetimeIndex) -> np.ndarray:
    """Aggregate daily values to monthly totals.

    Uses pandas' calendar-aware resampling so leap years and
    short February months are handled correctly. The returned
    array is one value per (year, month) in the input span,
    ordered chronologically.

    A month with NO data returns NaN, not 0. ``min_count=1`` is what makes
    that true, and it is load-bearing:

    ``Series.sum()`` skips NaN by default and returns **0.0** for an all-NaN
    month. For a facility whose LOCA2 cell is masked -- a coordinate over water
    -- every daily value is NaN, so precipitation and PET both aggregated to a
    constant 0.0, P - PET became a constant 0.0, and every calendar month's 30
    calibration values were identical. Pearson Type III then failed on all 12
    with ``L-scale <= 0`` (no dispersion), which is the entire source of the 388
    fit-failure warnings a CDCR run emits: 840 monthly failures across 70
    ensemble members, all from ONE cell, all with ``variance = 0`` and
    ``n_unique = 1``.

    So the SPEI failures were never a distributional property of arid records.
    They were an absence of data, laundered into a constant by a sum that
    treats "nothing" as "zero".

    This is the same defect as ``annual_count_above``/``annual_count_below``
    reporting 0 frost days for an empty cell (#199), and the one
    ``annual_cdd``/``annual_hdd`` already guard against with the identical
    argument. Three aggregations, one bug.
    """
    series = pd.Series(np.asarray(values, dtype=float), index=time_index)
    monthly = series.resample("MS").sum(min_count=1)
    return np.asarray(monthly.values, dtype=float)


def compute_spei_series(
    monthly_precip_mm: np.ndarray,
    monthly_pet_mm: np.ndarray,
    *,
    data_start_year: int,
    scale: int = DEFAULT_SPEI_SCALE,
    calibration_year_initial: int = CALIBRATION_YEAR_INITIAL,
    calibration_year_final: int = CALIBRATION_YEAR_FINAL,
) -> np.ndarray:
    """Compute SPEI with the framework's standard calibration choices.

    Wraps ``climate_indices.indices.spei`` with Pearson Type III
    distribution and monthly periodicity. The input arrays must:

    * have the same length (one value per month from
      ``data_start_year`` January onward),
    * be aligned (precip and PET cover the same months in order),
    * use millimetres per month (the units the underlying spei()
      call assumes).

    The calibration window must lie entirely within the input
    series — typically the framework feeds 1961-{horizon end year}
    and calibrates on 1961-1990.
    """
    from climate_indices import compute, indices
    from climate_indices.indices import Distribution

    # See _NEAR_NORMAL_FIT_WARNINGS: the divide/invalid warnings are expected.
    with np.errstate(**_NEAR_NORMAL_FIT_WARNINGS):
        values = indices.spei(
            precips_mm=np.asarray(monthly_precip_mm, dtype=float),
            pet_mm=np.asarray(monthly_pet_mm, dtype=float),
            scale=scale,
            distribution=Distribution.pearson,
            periodicity=compute.Periodicity.monthly,
            data_start_year=data_start_year,
            calibration_year_initial=calibration_year_initial,
            calibration_year_final=calibration_year_final,
        )
    return np.asarray(values, dtype=float)


def sample_lmoments(values: np.ndarray) -> tuple[float, float, float]:
    """Sample L-location, L-scale and L-skewness of ``values`` (Hosking 1990).

    The unbiased probability-weighted-moment estimator ``climate_indices``
    uses for its Pearson Type III fit, computed here so the failed-fit count
    does not depend on a private library function (3.4.0 removed the one it
    called). ``tests/test_drought_utils_lmoments.py`` checks that
    :func:`pearson_fit_fails` agrees with ``climate_indices.lmoments.fit`` on
    the installed version. NaN values are dropped; a constant sample has an
    L-scale of exactly 0.
    """
    x = np.sort(np.asarray(values, dtype=float).ravel())
    x = x[~np.isnan(x)]
    n = x.size
    if n < 3:
        return float("nan"), float("nan"), float("nan")
    i = np.arange(n, dtype=float)
    b0 = float(x.mean())
    # nan-ok: NaN dropped above and n >= 3, so neither sum sees an empty or all-NaN array
    b1 = float(np.sum(i * x) / (n * (n - 1)))
    # nan-ok: as above
    b2 = float(np.sum(i * (i - 1) * x) / (n * (n - 1) * (n - 2)))
    l2 = 0.0 if x[0] == x[-1] else 2.0 * b1 - b0
    t3 = (6.0 * b2 - 6.0 * b1 + b0) / l2 if l2 != 0.0 else float("nan")
    return b0, l2, t3


def pearson_fit_fails(values: np.ndarray) -> bool:
    """Whether ``climate_indices`` would refuse a Pearson Type III fit.

    Its condition, unchanged from 2.x to 3.4: fewer than four values,
    non-finite moments, L-scale <= 0, or abs(L-skew) >= 1.
    """
    finite = np.asarray(values, dtype=float)
    finite = finite[~np.isnan(finite)]
    if finite.size < 4:  # MIN_VALUES_FOR_LMOMENTS
        return True
    l1, l2, t3 = sample_lmoments(finite)
    if not (np.isfinite(l1) and np.isfinite(l2)) or l2 <= 0.0:
        return True
    return not np.isfinite(t3) or abs(t3) >= 1.0


def count_failed_pearson_months(
    monthly_precip_mm: np.ndarray,
    monthly_pet_mm: np.ndarray,
    *,
    data_start_year: int,
    scale: int = DEFAULT_SPEI_SCALE,
    calibration_year_initial: int = CALIBRATION_YEAR_INITIAL,
    calibration_year_final: int = CALIBRATION_YEAR_FINAL,
) -> int:
    """How many of the 12 calendar months could NOT be fitted to Pearson III.

    0 means every value in the returned SPEI series came from a real fit.
    Non-zero means ``climate_indices`` fell back to ``loc = scale = skew = 0``
    for that month -- a degenerate distribution, not an alternative one -- and
    the resulting SPEI values look entirely ordinary in the output.

    This exists so provenance can REPORT the distribution actually used rather
    than assert one. The string it replaces claimed Pearson Type III
    unconditionally, which was false for exactly the values a reader would most
    want flagged (#196).

    Computes the L-moments itself (:func:`pearson_fit_fails`) rather than
    calling ``lmoments.fit``, which logs a warning for every failed fit, or
    listening for that warning, which older releases sent through structlog
    where a stdlib handler never sees it.

    Cheap -- twelve L-moment estimates over 30 values each, against a fetch that
    dominates the runtime by orders of magnitude.
    """
    balance = np.asarray(monthly_precip_mm, dtype=float) - np.asarray(monthly_pet_mm, dtype=float)
    # Rolling `scale`-month sum, matching the SPEI aggregation.
    acc = np.full(balance.shape, np.nan, dtype=float)
    for i in range(scale - 1, balance.size):
        window = balance[i - scale + 1 : i + 1]
        if np.isfinite(window).all():
            # nan-ok: guarded above -- only summed when every value is finite
            acc[i] = float(window.sum())

    start = (calibration_year_initial - data_start_year) * 12
    stop = start + (calibration_year_final - calibration_year_initial + 1) * 12
    window = acc[start:stop]
    if window.size == 0 or window.size % 12:
        return 0
    grid = window.reshape(-1, 12)

    failed = 0
    for month in range(12):
        if pearson_fit_fails(grid[:, month]):
            failed += 1
    return failed


def compute_spi_series(
    monthly_precip_mm: np.ndarray,
    *,
    data_start_year: int,
    scale: int = DEFAULT_SPEI_SCALE,
    calibration_year_initial: int = CALIBRATION_YEAR_INITIAL,
    calibration_year_final: int = CALIBRATION_YEAR_FINAL,
) -> np.ndarray:
    """SPI -- the framework's SPEI settings with the PET term removed.

    Identical to :func:`compute_spei_series` in every choice that is a
    convention rather than a consequence: same 12-month scale, same Pearson
    Type III distribution, same 1961-1990 calibration window, same monthly
    periodicity. It differs in exactly one respect, which is the point of
    having it -- SPI is a function of precipitation alone, where SPEI is a
    function of precipitation minus potential evapotranspiration and PET is
    computed from temperature.

    That single difference is why the pair is informative. Measured over
    8 cells x ~60 GCMs (``scripts/diagnose_spi_vs_spei.py``), median drought
    fraction from baseline to end-century:

        SPEI  0.155 -> 0.933   (drift +0.779)
        SPI   0.158 -> 0.158   (drift +0.001)

    SPEI saturates statewide under SSP3-7.0 because rising temperature drives
    PET up everywhere. SPI does not, and retains spread (end-century p25-p75
    0.108-0.233), so the two together separate "getting hotter" from "getting
    drier" -- which is what the drought literature recommends reporting rather
    than choosing between.

    **Bias note.** SPI inherits LOCA2's documented frontal-precipitation low
    bias (Baek 2024, ``weather_library_methodology.md``) UNDILUTED, because
    precipitation is its only term. SPEI carries the same bias diluted by a
    PET-dominated signal. See issue #247.
    """
    from climate_indices import compute as _ci_compute
    from climate_indices import indices as _ci_indices

    # See _NEAR_NORMAL_FIT_WARNINGS: the divide/invalid warnings are expected.
    with np.errstate(**_NEAR_NORMAL_FIT_WARNINGS):
        return _ci_indices.spi(
            values=np.asarray(monthly_precip_mm, dtype=float),
            scale=scale,
            distribution=_ci_indices.Distribution.pearson,
            data_start_year=data_start_year,
            calibration_year_initial=calibration_year_initial,
            calibration_year_final=calibration_year_final,
            periodicity=_ci_compute.Periodicity.monthly,
        )


def drought_fraction(
    spei_values: np.ndarray,
    *,
    cutoff: float = DEFAULT_DROUGHT_CUTOFF,
) -> float:
    """Fraction of SPEI values strictly below ``cutoff``.

    NaN values (which SPEI returns for the burn-in period before the
    rolling sum has enough months) are excluded from both the
    numerator and the denominator so the fraction reflects the
    valid horizon months only.
    """
    arr = np.asarray(spei_values, dtype=float)
    valid = arr[~np.isnan(arr)]
    if valid.size == 0:
        return float("nan")
    # nan-ok: `valid` is NaN-filtered above and an empty one returns NaN early
    return float(np.sum(valid < cutoff) / valid.size)


def subset_monthly_to_year_range(
    monthly_values: np.ndarray,
    *,
    data_start_year: int,
    horizon_start_year: int,
    horizon_end_year: int,
) -> np.ndarray:
    """Return the slice of a monthly array covering [start, end] inclusive.

    The full monthly array is assumed to start in January of
    ``data_start_year`` and run continuously. Returns an array with
    one value per month from January of ``horizon_start_year``
    through December of ``horizon_end_year`` inclusive.
    """
    months_before_horizon = (horizon_start_year - data_start_year) * 12
    n_horizon_months = (horizon_end_year - horizon_start_year + 1) * 12
    arr = np.asarray(monthly_values)
    if months_before_horizon < 0:
        raise ValueError(
            f"horizon starts before data: data_start={data_start_year}, "
            f"horizon_start={horizon_start_year}"
        )
    end_idx = months_before_horizon + n_horizon_months
    if end_idx > arr.size:
        raise ValueError(
            f"horizon extends beyond data: need {n_horizon_months} months "
            f"from index {months_before_horizon}, only have {arr.size - months_before_horizon}"
        )
    return arr[months_before_horizon:end_idx]


def days_in_year(year: int) -> int:
    """Account for leap years when sizing daily arrays in tests."""
    return 366 if calendar.isleap(year) else 365
