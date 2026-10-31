"""Ground-truth ETo attribution: swap each LOCA2 driver to CIMIS-measured (#332).

The CIMIS validation (#332) overturned the earlier POWER-based conclusion that the
projected-ETo dataset's +5.5% high bias is the FAO-56 10 m->2 m *wind* adjustment
(#328/#330). Against ground truth the wind adjustment is nearly right (FAO-56 u2
+3.6% vs CIMIS-measured 2 m wind; POWER's 0.630 ratio was itself the artifact,
-12.8%), while LOCA2 solar runs high (+4.9%) and LOCA2 e_a runs dry (-7.2%). Both
POWER cross-checks (#324 solar, #326 humidity) had the *wrong sign*.

This is the rigorous replacement for the POWER-offset decomposition: at each CIMIS
station it computes the framework Penman-Monteith ETo from all-LOCA2 daily inputs,
then swaps ONE driver at a time to that station's CIMIS climatology (LOCA2's own
seasonality preserved, the driver's mean shifted/scaled to CIMIS) and reads the
true dETo. A driver whose swap-to-CIMIS *lowers* ETo is one LOCA2 biases *high*.
Offsets come from ground truth, not reanalysis -- the POWER constants are retired.

  temperature  tmax/tmin  shifted to CIMIS station means (degC)
  solar        rsds       scaled to CIMIS Sol Rad mean (W/m2)
  humidity     rhmax/rhmin shifted to CIMIS RH means (points)
  wind         u2         scaled so effective 2 m mean = CIMIS 2 m wind

All-swapped ETo should land near CIMIS-*reported* ETo (col 3) -- a closure check on
the PM implementation. Two caveats travel in the output: CIMIS sensors sit over
irrigated grass, so part of the e_a 'dry bias' is oasis siting, not LOCA2 error;
and legacy CIMIS stations on the un-validated calculation method may drift on solar
(--min-year trims the record; a station exclude-list is the follow-up).

**Runs on EC2** (LOCA2 6 vars x ~110 station cells; CIMIS SFTP). Cache-first;
prefetch the station cells or pass --allow-fetch. Creds from env, never stored:

    export CIMIS_SFTP_HOST=... CIMIS_SFTP_USER=... CIMIS_SFTP_PASS=...
    python scripts/eto_attribution_cimis_groundtruth.py --years 1995-2014 \\
        --allow-fetch --out ~/eto_attrib_cimis.csv
"""

from __future__ import annotations

import argparse
import os
import sys

import numpy as np
import pandas as pd

# Reuse the merged #332 validator's SFTP/column plumbing (no secret in either file).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import validate_wind_solar_rh_at_cimis as v

from cal_resilience.hazards import _penman_monteith as pm

DRIVERS = ("temperature", "solar", "humidity", "wind")


def _eto(tmin, tmax, rhmax, rhmin, u2, rs_wm2, doy, lat, elev_m) -> np.ndarray:
    return pm.daily_eto_penman_monteith(
        tmin_celsius=tmin,
        tmax_celsius=tmax,
        rh_min_percent=np.clip(rhmin, 1.0, 100.0),
        rh_max_percent=np.clip(rhmax, 1.0, 100.0),
        wind_speed_ms=u2,
        wind_measurement_height_m=2.0,
        solar_radiation_mj=pm.w_per_m2_to_mj_per_m2_day(rs_wm2),
        day_of_year=doy,
        latitude_degrees=lat,
        elevation_m=elev_m,
    )


def _station_attribution(loca, obs_mean, lat, lon, elev_m) -> dict | None:
    """dETo per driver when each LOCA2 driver is swapped to the CIMIS climatology."""
    tmax = loca("tasmax", lat, lon).values - 273.15
    tmin = loca("tasmin", lat, lon).values - 273.15
    rs = loca("rsds", lat, lon).values
    rhmax = loca("hursmax", lat, lon).values
    rhmin = loca("hursmin", lat, lon).values
    u10 = loca("wspeed", lat, lon).values
    doy = loca("tasmax", lat, lon)["time"].dt.dayofyear.values
    n = min(len(tmax), len(tmin), len(rs), len(rhmax), len(rhmin), len(u10), len(doy))
    tmax, tmin, rs, rhmax, rhmin, u10, doy = (
        a[:n] for a in (tmax, tmin, rs, rhmax, rhmin, u10, doy)
    )
    if np.isnan(rs).all() or np.isnan(u10).all() or np.isnan(tmax).all():
        return None
    u2 = v.FAO56_FACTOR * u10  # framework effective 2 m wind

    def mean(a):
        return float(np.nanmean(a))

    base = _eto(tmin, tmax, rhmax, rhmin, u2, rs, doy, lat, elev_m)
    base_m = float(np.nanmean(base))
    if not np.isfinite(base_m) or base_m <= 0:
        return None

    # Each swap keeps LOCA2 seasonality, shifts/scales the driver mean to CIMIS.
    def swap(name):
        t0, t1, rh0, rh1, w, r = tmin, tmax, rhmax, rhmin, u2, rs
        if name == "temperature":
            t1 = tmax + (obs_mean["tmax"] - mean(tmax))
            t0 = tmin + (obs_mean["tmin"] - mean(tmin))
        elif name == "solar":
            r = rs * (obs_mean["solrad"] / mean(rs))
        elif name == "humidity":
            rh0 = rhmax + (obs_mean["rhmax"] - mean(rhmax))
            rh1 = rhmin + (obs_mean["rhmin"] - mean(rhmin))
        elif name == "wind":
            w = u2 * (obs_mean["wind"] / mean(u2))
        return float(np.nanmean(_eto(t0, t1, rh0, rh1, w, r, doy, lat, elev_m)))

    swapped = {d: swap(d) for d in DRIVERS}
    # all four swapped together -> should approach CIMIS-reported ETo
    all_eto = float(
        np.nanmean(
            _eto(
                tmin + (obs_mean["tmin"] - mean(tmin)),
                tmax + (obs_mean["tmax"] - mean(tmax)),
                rhmax + (obs_mean["rhmax"] - mean(rhmax)),
                rhmin + (obs_mean["rhmin"] - mean(rhmin)),
                u2 * (obs_mean["wind"] / mean(u2)),
                rs * (obs_mean["solrad"] / mean(rs)),
                doy,
                lat,
                elev_m,
            )
        )
    )
    out = {"eto_loca": base_m, "eto_all_swapped": all_eto, "cimis_eto": obs_mean.get("eto", np.nan)}
    for d in DRIVERS:
        out[f"d_{d}"] = 100.0 * (swapped[d] - base_m) / base_m
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--years", default="1995-2014")
    ap.add_argument("--allow-fetch", action="store_true")
    ap.add_argument("--min-year", type=int, default=0, help="drop CIMIS rows before this year")
    ap.add_argument("--out", default="eto_attribution_cimis.csv")
    args = ap.parse_args()
    y0, y1 = (int(x) for x in args.years.split("-"))
    y0 = max(y0, args.min_year) if args.min_year else y0
    years = range(y0, y1 + 1)

    from cal_resilience.data_sources.cal_adapt import CalAdaptSource

    tr, sftp = v._connect()
    print("connected to CIMIS SFTP")
    stn = v._stations(sftp)
    elev = getattr(stn, "elev_m", None)
    obs = v._cimis_daily(sftp, years, set(stn.index))
    tr.close()
    om = obs.groupby("station").mean(numeric_only=True)
    print(f"CIMIS: {len(obs):,} station-days at {om.shape[0]} stations, {y0}-{y1}.")

    ca = CalAdaptSource()

    def loca(var, lat, lon):
        da = ca.fetch_point_cached(
            variable=var,
            lat=lat,
            lon=lon,
            scenario="historical",
            start_year=1961,
            end_year=2014,
            timescale="daily",
            downscaling_method="Statistical",
        ).sel(time=slice(f"{y0}-01-01", f"{y1}-12-31"))
        return da.median("simulation") if "simulation" in da.dims else da

    rows = []
    for st, r in om.iterrows():
        if st not in stn.index:
            continue
        lat, lon = float(stn.loc[st, "lat"]), float(stn.loc[st, "lon"])
        elev_m = float(elev.loc[st]) if elev is not None and st in elev.index else 100.0
        obs_mean = {
            "tmax": r["tmax"],
            "tmin": r["tmin"],
            "solrad": r["solrad"],
            "rhmax": r["rhmax"],
            "rhmin": r["rhmin"],
            "wind": r["wind"],
            "eto": r.get("eto", np.nan),
        }
        if any(pd.isna(list(obs_mean.values())[:6])):
            continue
        try:
            res = _station_attribution(loca, obs_mean, lat, lon, elev_m)
        except Exception as exc:
            if not args.allow_fetch:
                print(f"  station {st}: skip ({exc.__class__.__name__}); prefetch or --allow-fetch")
            continue
        if res is None:
            continue
        res["station"] = int(st)
        rows.append(res)

    if not rows:
        print("no stations attributed (prefetch the station cells or pass --allow-fetch)")
        return
    d = pd.DataFrame(rows).set_index("station")
    d.to_csv(args.out)

    print(f"\n{len(d)} stations attributed, {y0}-{y1}. Per-station table -> {args.out}\n")
    bias = 100.0 * (d.eto_loca.mean() - d.cimis_eto.mean()) / d.cimis_eto.mean()
    print(f"LOCA2-PM ETo   {d.eto_loca.mean():.3f} mm/day")
    print(
        f"CIMIS ETo      {d.cimis_eto.mean():.3f} mm/day   (LOCA2 {bias:+.1f}% vs CIMIS -- the measured bias)"
    )
    print(
        f"all-swapped    {d.eto_all_swapped.mean():.3f} mm/day   (closure check: should sit near CIMIS)\n"
    )
    print("driver swap LOCA2 -> CIMIS ground truth   station-mean dETo   effect")
    print("-" * 66)
    for drv in DRIVERS:
        col = d[f"d_{drv}"]
        eff = "LOCA2 biases ETo LOW" if col.mean() > 0 else "LOCA2 biases ETo HIGH"
        print(
            f"  {drv:12s}   {col.mean():+6.1f}%  (range {col.min():+.1f}..{col.max():+.1f})   {eff}"
        )
    print(
        "\nReading: the driver whose swap-to-CIMIS most *lowers* ETo is the dominant source of the\n"
        "high bias -- ground truth, not POWER. Caveats: CIMIS e_a is oasis-sited (part of the dry\n"
        "term is siting); solar on legacy stations may drift (re-run with --min-year to trim)."
    )


if __name__ == "__main__":
    main()
