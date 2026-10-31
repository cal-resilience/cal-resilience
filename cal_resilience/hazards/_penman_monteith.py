"""ASCE Standardized Reference Evapotranspiration (ETo), daily grass surface.

The framework computes PET for SPEI via Hargreaves-Samani, which needs only
temperature. That is the standard fallback when humidity, wind and radiation are
unavailable — and for LOCA2-Hybrid they are not unavailable. The Cal-Adapt
catalog publishes ``rsds``, ``hursmax``/``hursmin``/``huss`` and ``wspeed``
daily alongside ``tasmax``/``tasmin``, which is precisely the input set
ASCE-EWRI Penman-Monteith requires.

**Why this matters more than method purity.** Temperature-only PET treats
warming as pure evaporative demand. Penman-Monteith accounts for humidity
rising alongside temperature — so vapour-pressure deficit grows by less than
temperature alone implies — and for radiation bounding the energy available to
evaporate. The consequence is documented: Sheffield, Wood & Roderick (2012)
showed temperature-based PET vastly overstates drought trends relative to PM,
and Milly & Dunne (2016) found offline PET methods systematically overestimate
continental drying relative to GCM-simulated ET.

The statewide run's saturated drought column -- `high` for all 26,205 scored
facilities under a Hargreaves PET -- is the shape that literature predicts.
Whether it survives a PM PET is an empirical question, which
``scripts/diagnose_pm_vs_hargreaves.py`` answers rather than assumes.

Implementation follows ASCE-EWRI (2005) *The ASCE Standardized Reference
Evapotranspiration Equation*, equivalently FAO-56 (Allen et al. 1998) for the
daily grass reference surface:

.. math::

    ETo = \\frac{0.408 \\Delta (R_n - G) + \\gamma \\frac{C_n}{T+273} u_2 (e_s - e_a)}
               {\\Delta + \\gamma (1 + C_d u_2)}

with ``Cn = 900`` and ``Cd = 0.34`` for the daily grass reference.

Limitations, stated because they bound what the output can claim:

* **Wind height.** ASCE wants wind at 2 m. LOCA2 ``wspeed`` is a 10 m field, so
  the FAO-56 logarithmic adjustment is applied. That correction assumes a short,
  uniform surface and is least reliable over complex terrain.
* **Soil heat flux G is taken as zero**, standard for daily timesteps.
* **Elevation** enters only through atmospheric pressure and clear-sky
  radiation. A default is used when none is supplied, which biases arid
  high-elevation sites slightly.
* This computes **reference** ET for a hypothetical grass surface, not actual
  ET from the real land cover. It is the correct input for SPEI and is *not*
  comparable to satellite ETa products such as OpenET.
"""

from __future__ import annotations

import numpy as np

#: Daily grass reference surface coefficients, ASCE-EWRI (2005) Table 1.
CN_DAILY_GRASS = 900.0
CD_DAILY_GRASS = 0.34

#: Albedo of the reference grass surface (FAO-56 §3).
REFERENCE_ALBEDO = 0.23

#: Stefan-Boltzmann, MJ K^-4 m^-2 day^-1 (FAO-56 eq. 39).
STEFAN_BOLTZMANN = 4.903e-9

#: Solar constant, MJ m^-2 min^-1 (FAO-56 eq. 28).
SOLAR_CONSTANT = 0.0820

#: Default site elevation (m) when none is supplied. Roughly the median of the
#: California state-facility portfolio; it enters only via pressure and
#: clear-sky radiation, both weak terms.
DEFAULT_ELEVATION_M = 100.0

#: Height of the LOCA2 wind field, metres. ASCE wants 2 m.
LOCA2_WIND_HEIGHT_M = 10.0


def _saturation_vapour_pressure(t_celsius: np.ndarray) -> np.ndarray:
    """Saturation vapour pressure in kPa -- FAO-56 eq. 11."""
    t = np.asarray(t_celsius, dtype=float)
    return 0.6108 * np.exp((17.27 * t) / (t + 237.3))


def _slope_vapour_pressure_curve(tmean_celsius: np.ndarray) -> np.ndarray:
    """Slope of the saturation vapour pressure curve, kPa/degC -- FAO-56 eq. 13."""
    t = np.asarray(tmean_celsius, dtype=float)
    return (4098.0 * _saturation_vapour_pressure(t)) / np.power(t + 237.3, 2)


def _atmospheric_pressure(elevation_m: float) -> float:
    """P in kPa — FAO-56 eq. 7."""
    return 101.3 * ((293.0 - 0.0065 * elevation_m) / 293.0) ** 5.26


def _psychrometric_constant(elevation_m: float) -> float:
    """Psychrometric constant in kPa/degC -- FAO-56 eq. 8."""
    return 0.000665 * _atmospheric_pressure(elevation_m)


def _wind_speed_at_2m(wind_ms: np.ndarray, measured_height_m: float) -> np.ndarray:
    """Adjust wind to 2 m — FAO-56 eq. 47.

    A no-op when the field is already at 2 m. The logarithmic profile assumes a
    short uniform surface, so this is least reliable over complex terrain --
    stated in the module docstring rather than hidden here.
    """
    u = np.asarray(wind_ms, dtype=float)
    if abs(measured_height_m - 2.0) < 1e-9:
        return u
    return u * (4.87 / np.log(67.8 * measured_height_m - 5.42))


def extraterrestrial_radiation(day_of_year: np.ndarray, latitude_degrees: float) -> np.ndarray:
    """Ra in MJ m^-2 day^-1 — FAO-56 eqs. 21-25."""
    doy = np.asarray(day_of_year, dtype=float)
    phi = np.radians(float(latitude_degrees))
    dr = 1.0 + 0.033 * np.cos(2.0 * np.pi * doy / 365.0)
    delta = 0.409 * np.sin(2.0 * np.pi * doy / 365.0 - 1.39)
    # Clipped because |tan(phi)tan(delta)| > 1 inside the polar circles, where
    # the sun does not set or does not rise. California never reaches that, but
    # an unguarded arccos would return NaN rather than a sunset hour angle.
    ws = np.arccos(np.clip(-np.tan(phi) * np.tan(delta), -1.0, 1.0))
    return (
        (24.0 * 60.0 / np.pi)
        * SOLAR_CONSTANT
        * dr
        * (ws * np.sin(phi) * np.sin(delta) + np.cos(phi) * np.cos(delta) * np.sin(ws))
    )


def net_radiation(
    *,
    solar_radiation_mj: np.ndarray,
    tmax_celsius: np.ndarray,
    tmin_celsius: np.ndarray,
    actual_vapour_pressure_kpa: np.ndarray,
    day_of_year: np.ndarray,
    latitude_degrees: float,
    elevation_m: float,
) -> np.ndarray:
    """Rn in MJ m^-2 day^-1 — FAO-56 eqs. 37-40."""
    rs = np.asarray(solar_radiation_mj, dtype=float)
    ra = extraterrestrial_radiation(day_of_year, latitude_degrees)
    # Clear-sky radiation (eq. 37).
    rso = (0.75 + 2e-5 * elevation_m) * ra

    rns = (1.0 - REFERENCE_ALBEDO) * rs

    tmax_k4 = np.power(np.asarray(tmax_celsius, dtype=float) + 273.16, 4)
    tmin_k4 = np.power(np.asarray(tmin_celsius, dtype=float) + 273.16, 4)
    ea = np.clip(np.asarray(actual_vapour_pressure_kpa, dtype=float), 0.0, None)

    # Relative shortwave radiation, clipped to [0.3, 1.0] per FAO-56 guidance:
    # the cloudiness term is only calibrated in that range, and Rs/Rso can
    # exceed 1 on days when the clear-sky estimate is low.
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(rso > 0, rs / rso, 1.0)
    ratio = np.clip(ratio, 0.3, 1.0)

    rnl = (
        STEFAN_BOLTZMANN
        * ((tmax_k4 + tmin_k4) / 2.0)
        * (0.34 - 0.14 * np.sqrt(ea))
        * (1.35 * ratio - 0.35)
    )
    return rns - rnl


def daily_eto_penman_monteith(
    *,
    tmin_celsius: np.ndarray,
    tmax_celsius: np.ndarray,
    rh_min_percent: np.ndarray,
    rh_max_percent: np.ndarray,
    wind_speed_ms: np.ndarray,
    solar_radiation_mj: np.ndarray,
    day_of_year: np.ndarray,
    latitude_degrees: float,
    elevation_m: float = DEFAULT_ELEVATION_M,
    wind_measurement_height_m: float = LOCA2_WIND_HEIGHT_M,
) -> np.ndarray:
    """Daily reference ETo (mm/day), ASCE-EWRI standardized, grass surface.

    All arrays must be the same length and aligned day-for-day.

    ``solar_radiation_mj`` is Rs in MJ m^-2 day^-1. LOCA2 publishes ``rsds`` in
    W m^-2, so convert with :func:`w_per_m2_to_mj_per_m2_day` before calling --
    a factor of ~0.0864, and getting it wrong scales ETo by an order of
    magnitude rather than failing.
    """
    tmin = np.asarray(tmin_celsius, dtype=float)
    tmax = np.asarray(tmax_celsius, dtype=float)
    tmean = (tmin + tmax) / 2.0

    delta = _slope_vapour_pressure_curve(tmean)
    gamma = _psychrometric_constant(elevation_m)

    # es from the tmax/tmin mean, NOT from tmean -- FAO-56 eq. 12 is explicit
    # that using e°(tmean) understates es and therefore the deficit.
    es = (_saturation_vapour_pressure(tmax) + _saturation_vapour_pressure(tmin)) / 2.0
    # ea from both humidity extremes -- FAO-56 eq. 17.
    ea = (
        _saturation_vapour_pressure(tmin) * np.asarray(rh_max_percent, dtype=float) / 100.0
        + _saturation_vapour_pressure(tmax) * np.asarray(rh_min_percent, dtype=float) / 100.0
    ) / 2.0
    # A deficit cannot be negative; RH fields can exceed 100 after downscaling.
    vpd = np.clip(es - ea, 0.0, None)

    u2 = _wind_speed_at_2m(wind_speed_ms, wind_measurement_height_m)

    rn = net_radiation(
        solar_radiation_mj=solar_radiation_mj,
        tmax_celsius=tmax,
        tmin_celsius=tmin,
        actual_vapour_pressure_kpa=ea,
        day_of_year=day_of_year,
        latitude_degrees=latitude_degrees,
        elevation_m=elevation_m,
    )
    # G = 0 at the daily timestep (FAO-56 eq. 42).
    numerator = 0.408 * delta * rn + gamma * (CN_DAILY_GRASS / (tmean + 273.0)) * u2 * vpd
    denominator = delta + gamma * (1.0 + CD_DAILY_GRASS * u2)
    # ETo cannot be negative; Rn can go negative on cold overcast days and the
    # radiation term would otherwise drag the total below zero.
    return np.clip(numerator / denominator, 0.0, None)


def w_per_m2_to_mj_per_m2_day(rsds_w_per_m2: np.ndarray) -> np.ndarray:
    """Convert a daily-mean radiative flux to a daily total.

    W m^-2 is J s^-1 m^-2; a day is 86,400 s; 1 MJ is 1e6 J. So the factor is
    0.0864. Named rather than inlined because an order-of-magnitude error here
    produces plausible-looking ETo.
    """
    return np.asarray(rsds_w_per_m2, dtype=float) * 0.0864
