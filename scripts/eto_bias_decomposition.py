"""Decompose the +5.5% ETo bias into per-driver contributions (issue #328).

The three POWER<->LOCA2 driver cross-checks each point ETo the same way -- toward
*lower* ETo (temperature ~=, solar -6%, RH +5 pts) -- yet the projected-ETo
dataset runs +5.5% *high* vs CIMIS (projected_eto_dataset.md). Something with the
opposite sign must dominate. The prime suspect is wind: the FAO-56 10 m -> 2 m
adjustment over-predicts u2 (#317), and higher u2 raises ETo.

This propagates each measured offset through the framework's own Penman-Monteith
(`hazards/_penman_monteith.py`) on a real LOCA2 daily input set, and reports how
much each driver moves ETo when its LOCA2 input is replaced by the POWER/CERES
cross-check value. A driver whose correction *lowers* ETo is one that biases the
framework ETo *high*.

Representative-cell first look (bounded S3, cache-first). Not the whole-portfolio
answer; the sensitivities are stable enough across California conditions to rank
the drivers.

Run:
    python scripts/eto_bias_decomposition.py
"""

from __future__ import annotations

import numpy as np
import xarray as xr

from cal_resilience.data_sources.cal_adapt import CalAdaptSource
from cal_resilience.hazards import _penman_monteith as pm

# Representative Central Valley cell (Davis) and a 5-year window.
LAT, LON = 38.54, -121.74
START, END = 2010, 2014
ELEV_M = 18.0  # Davis, m

# Measured cross-check offsets (facility-weighted, from #321/#324/#326).
FAO56_FACTOR = 4.87 / np.log(67.8 * 10.0 - 5.42)  # 0.748, framework u2/u10
WIND_OBS_RATIO = 0.630  # POWER-observed u2/u10 (SPI sweep, #321)
SOLAR_LOCA_OVER_CERES = 0.939  # LOCA2 rsds is 93.9% of CERES (-6.1%, #324)
RH_OFFSET_PTS = 5.4  # LOCA2 mean-RH minus POWER RH2M, points (#326)


def loca(ca: CalAdaptSource, var: str) -> xr.DataArray:
    """Ensemble-median daily LOCA2 series for `var` over the window."""
    da = ca.fetch_point_cached(
        variable=var,
        lat=LAT,
        lon=LON,
        scenario="historical",
        start_year=START,
        end_year=END,
        timescale="daily",
        downscaling_method="Statistical",
    )
    if "simulation" in da.dims:
        da = da.median("simulation")
    return da


def eto(tmin, tmax, hmax, hmin, u2, rs_wm2, doy) -> np.ndarray:
    """Framework PM ETo (mm/day) given u2 directly (height 2 m => no-op adjust)."""
    return pm.daily_eto_penman_monteith(
        tmin_celsius=tmin,
        tmax_celsius=tmax,
        rh_min_percent=hmin,
        rh_max_percent=hmax,
        wind_speed_ms=u2,
        wind_measurement_height_m=2.0,
        solar_radiation_mj=pm.w_per_m2_to_mj_per_m2_day(rs_wm2),
        day_of_year=doy,
        latitude_degrees=LAT,
        elevation_m=ELEV_M,
    )


def main() -> None:
    ca = CalAdaptSource()
    das = {v: loca(ca, v) for v in ("tasmax", "tasmin", "rsds", "hursmax", "hursmin", "wspeed")}
    keys = list(das)
    das = dict(zip(keys, xr.align(*das.values(), join="inner"), strict=True))  # common time
    tmax = das["tasmax"].values - 273.15  # K -> degC
    tmin = das["tasmin"].values - 273.15
    rs = das["rsds"].values  # W m-2
    hmax = das["hursmax"].values
    hmin = das["hursmin"].values
    u10 = das["wspeed"].values  # 10 m
    doy = das["tasmax"]["time"].dt.dayofyear.values

    u2_fw = FAO56_FACTOR * u10  # what the framework uses
    u2_obs = WIND_OBS_RATIO * u10  # POWER-observed

    base = eto(tmin, tmax, hmax, hmin, u2_fw, rs, doy)
    variants = {
        "wind  (u2 -> POWER 0.630)": eto(tmin, tmax, hmax, hmin, u2_obs, rs, doy),
        "solar (rsds -> CERES +6%)": eto(
            tmin, tmax, hmax, hmin, u2_fw, rs / SOLAR_LOCA_OVER_CERES, doy
        ),
        "RH    (-5.4 pts -> POWER)": eto(
            tmin, tmax, hmax - RH_OFFSET_PTS, hmin - RH_OFFSET_PTS, u2_fw, rs, doy
        ),
    }
    all_corr = eto(
        tmin,
        tmax,
        hmax - RH_OFFSET_PTS,
        hmin - RH_OFFSET_PTS,
        u2_obs,
        rs / SOLAR_LOCA_OVER_CERES,
        doy,
    )

    b = float(np.mean(base))
    print(f"Cell ({LAT},{LON}) Davis, {START}-{END}, n={base.size} days.")
    print(f"Baseline (LOCA2 inputs) mean ETo = {b:.3f} mm/day\n")
    print(f"{'driver correction (LOCA2 -> cross-check)':40s} {'dETo%':>7s}  effect")
    print("-" * 66)
    for name, v in variants.items():
        d = 100.0 * (float(np.mean(v)) - b) / b
        eff = "framework biased LOW here" if d > 0 else "framework biased HIGH here"
        print(f"{name:40s} {d:+6.1f}%  {eff}")
    d_all = 100.0 * (float(np.mean(all_corr)) - b) / b
    print("-" * 66)
    print(f"{'all three corrected together':40s} {d_all:+6.1f}%")
    print(
        f"\nReading: correcting the LOCA2 inputs to the POWER/CERES cross-check values "
        f"moves ETo by {d_all:+.1f}%.\nThe dataset is +5.5% high vs CIMIS; a driver whose "
        f"correction *lowers* ETo is one\nthat pushes the framework high. "
        f"(POWER/CERES are independent estimates, not ground truth.)"
    )


if __name__ == "__main__":
    main()
