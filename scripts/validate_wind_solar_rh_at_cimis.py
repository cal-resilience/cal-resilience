#!/usr/bin/env python
"""Ground-truth the ETo driver biases against CIMIS station measurements (#332).

The cross-check program concluded the projected-ETo dataset's +5.5% high bias is
the framework's FAO-56 10 m->2 m *wind* adjustment (#317/#328/#330), and that the
apparent LOCA2 solar/humidity biases are point-vs-areal scale artifacts (#325) --
but all of that rests on NASA POWER, a reanalysis, not ground truth. CIMIS
stations *measure* the fields at issue, so this settles it.

Decisive because **CIMIS measures wind at 2 m directly.** The framework computes
u2 from LOCA2 10 m wspeed with FAO-56 eq. 47 (x0.748); POWER's observed u2/u10
ratio is ~0.630. This compares BOTH against CIMIS-measured 2 m wind -- the first
comparison of the adjustment against real 2 m observations, not an inferred ratio.
It also compares LOCA2 rsds and e_a against CIMIS Sol Rad and vapour pressure at
the station point (not a coarse cell), which tests the scale-artifact conclusion
against truth.

**Runs on EC2** (same us-west-2 region as the LOCA2 Zarr; CIMIS SFTP creds set
there). LOCA2 is cache-first: prefetch the 123 CIMIS station cells first, as
validate_loca2_eto_at_cimis.py documents. Credentials come from the environment,
never stored:

    export CIMIS_SFTP_HOST=... CIMIS_SFTP_USER=... CIMIS_SFTP_PASS=...
    python scripts/prefetch_cal_adapt.py --portfolio <cimis_stations.parquet> \\
        --scope all --hazards drought --resume
    python scripts/validate_wind_solar_rh_at_cimis.py --years 1995-2014

CimisPhase3 annualMetric daily columns (0-indexed value slots; QC flag at +1):
station=0 date=1 julian=2 ETo=3 precip=5 solrad=7 vappres=9 tmax=11 tmin=13
tavg=15 rhmax=17 rhmin=19 rhavg=21 dewpt=23 wind(2m)=25 windrun=27 soiltemp=29.
"""

from __future__ import annotations

import argparse
import io
import os
import time
import zipfile

import numpy as np
import pandas as pd

ARCHIVE = "pub2/CimisPhase3/annualMetric"
# run 015 uses the first; the CimisPhase3 dir also carries its own. Try in order.
STATION_LISTS = (
    "pub2/CIMIS Stations List (January20).xlsx",
    "pub2/CimisPhase3/CIMIS Stations List (Sep02).xlsx",
)

# annualMetric daily column indices (value slot -> QC flag at slot+1).
C_STATION, C_DATE = 0, 1
C = {
    "eto": 3,
    "solrad": 7,
    "vappres": 9,
    "tmax": 11,
    "tmin": 13,
    "rhmax": 17,
    "rhmin": 19,
    "wind": 25,
}

FAO56_FACTOR = 4.87 / np.log(67.8 * 10.0 - 5.42)  # 0.748, framework u2/u10
POWER_RATIO = 0.630  # POWER-observed u2/u10 (#321)
PM_VARIABLES = ("tasmin", "tasmax", "rsds", "hursmin", "hursmax", "wspeed")


def _es_kpa(t_c):
    return 0.6108 * np.exp((17.27 * t_c) / (t_c + 237.3))


def _connect():
    import paramiko

    for v in ("CIMIS_SFTP_HOST", "CIMIS_SFTP_USER", "CIMIS_SFTP_PASS"):
        if not os.environ.get(v):
            raise SystemExit(f"missing env var {v}")
    last = None
    for attempt in range(1, 7):
        tr = paramiko.Transport((os.environ["CIMIS_SFTP_HOST"], 22))
        try:
            tr.connect(
                username=os.environ["CIMIS_SFTP_USER"], password=os.environ["CIMIS_SFTP_PASS"]
            )
            return tr, paramiko.SFTPClient.from_transport(tr)
        except Exception as exc:  # CIMIS SFTP drops connections; retry with backoff
            last, _ = exc, tr.close()
            time.sleep(min(2**attempt, 20))
    raise SystemExit(f"no SFTP session: {last!r}")


def _stations(sftp) -> pd.DataFrame:
    buf = io.BytesIO()
    for path in STATION_LISTS:
        try:
            sftp.getfo(path, buf)
            break
        except OSError:
            buf = io.BytesIO()
    else:
        raise SystemExit(f"no CIMIS station list found among {STATION_LISTS}")
    buf.seek(0)
    df = pd.read_excel(buf).rename(
        columns={
            "Station Number": "station",
            "Latitude": "lat",
            "Longitude": "lon",
            "ELEV": "elev_m",
        }
    )
    df = df.dropna(subset=["station", "lat", "lon"])
    df["station"] = df["station"].astype(int)
    return df.set_index("station")[["lat", "lon"]]


def _cimis_daily(sftp, years, stations: set[int]) -> pd.DataFrame:
    """Per-station daily CIMIS drivers, unflagged rows only (mm, W/m2, kPa, degC, %, m/s)."""
    rows = []
    for year in years:
        remote = f"{ARCHIVE}/dailyStns{year}.zip"
        try:
            sftp.stat(remote)
        except OSError:
            continue
        buf = io.BytesIO()
        sftp.getfo(remote, buf)
        with zipfile.ZipFile(buf) as z:
            for name in z.namelist():
                if not name.lower().endswith(".csv"):
                    continue
                for line in z.read(name).decode("utf-8-sig", "replace").splitlines():
                    p = line.split(",")
                    if len(p) <= C["wind"] + 1:
                        continue
                    try:
                        st = int(p[C_STATION])
                    except ValueError:
                        continue
                    if st not in stations:
                        continue
                    rec = {"station": st}
                    for key, idx in C.items():  # value valid AND QC flag empty
                        if p[idx + 1].strip():
                            rec[key] = np.nan
                            continue
                        try:
                            rec[key] = float(p[idx])
                        except ValueError:
                            rec[key] = np.nan
                    rows.append(rec)
    return pd.DataFrame(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--years", default="1995-2014")
    ap.add_argument(
        "--allow-fetch", action="store_true", help="permit LOCA2 S3 fetch on cache miss"
    )
    args = ap.parse_args()
    y0, y1 = (int(x) for x in args.years.split("-"))
    years = range(y0, y1 + 1)

    from cal_resilience.data_sources.cal_adapt import CalAdaptSource

    tr, sftp = _connect()
    print("connected to CIMIS SFTP")
    stn = _stations(sftp)
    obs = _cimis_daily(sftp, years, set(stn.index))
    tr.close()
    # per-station observed means
    om = obs.groupby("station").mean(numeric_only=True)
    print(f"CIMIS: {len(obs):,} station-days at {om.shape[0]} stations, {args.years}.")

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
        )
        da = da.sel(time=slice(f"{y0}-01-01", f"{y1}-12-31"))
        if "simulation" in da.dims:
            da = da.median("simulation")
        return da

    recs = []
    for st, r in om.iterrows():
        if st not in stn.index:
            continue
        lat, lon = float(stn.loc[st, "lat"]), float(stn.loc[st, "lon"])
        try:
            rsds = float(np.nanmean(loca("rsds", lat, lon).values))
            u10 = float(np.nanmean(loca("wspeed", lat, lon).values))
            tmax = loca("tasmax", lat, lon).values - 273.15
            tmin = loca("tasmin", lat, lon).values - 273.15
            hmax = loca("hursmax", lat, lon).values
            hmin = loca("hursmin", lat, lon).values
        except Exception as exc:  # cache miss without --allow-fetch, or a gap
            if not args.allow_fetch:
                print(f"  station {st}: skip ({exc.__class__.__name__}); prefetch or --allow-fetch")
            continue
        n = min(len(tmax), len(tmin), len(hmax), len(hmin))
        ea = (_es_kpa(tmin[:n]) * hmax[:n] + _es_kpa(tmax[:n]) * hmin[:n]) / 2.0 / 100.0
        recs.append(
            {
                "station": st,
                "cimis_sol": r["solrad"],
                "loca_rsds": rsds,
                "cimis_wind2m": r["wind"],
                "loca_u2_fao": FAO56_FACTOR * u10,
                "loca_u2_power": POWER_RATIO * u10,
                "loca_u10": u10,
                "cimis_ea": r["vappres"],
                "loca_ea": float(np.nanmean(ea)),
            }
        )
    d = pd.DataFrame(recs).dropna()
    if d.empty:
        print(
            "no stations with both CIMIS obs and cached LOCA2 (prefetch the station cells first)."
        )
        return

    def pct(a, b):
        return 100.0 * (a - b).mean() / b.mean()

    print(f"\n{len(d)} stations with both CIMIS obs and LOCA2, {args.years}.\n")
    print("Driver            LOCA2 vs CIMIS (ground truth)")
    print("-" * 60)
    print(
        f"solar rsds        LOCA2 {d.loca_rsds.mean():6.1f} vs CIMIS {d.cimis_sol.mean():6.1f} W/m2  ({pct(d.loca_rsds, d.cimis_sol):+5.1f}%)"
    )
    print(
        f"vapour pressure   LOCA2 {d.loca_ea.mean():6.3f} vs CIMIS {d.cimis_ea.mean():6.3f} kPa  ({pct(d.loca_ea, d.cimis_ea):+5.1f}%)"
    )
    print("\nWIND -- the decisive test (CIMIS measures 2 m directly):")
    print(f"  CIMIS 2 m wind                {d.cimis_wind2m.mean():5.2f} m/s")
    print(
        f"  LOCA2 u2 via FAO-56 (x0.748)  {d.loca_u2_fao.mean():5.2f} m/s  ({pct(d.loca_u2_fao, d.cimis_wind2m):+5.1f}% vs CIMIS)"
    )
    print(
        f"  LOCA2 u2 via POWER  (x0.630)  {d.loca_u2_power.mean():5.2f} m/s  ({pct(d.loca_u2_power, d.cimis_wind2m):+5.1f}% vs CIMIS)"
    )
    print(f"  LOCA2 raw 10 m wspeed         {d.loca_u10.mean():5.2f} m/s")
    print(
        "\nReading: a positive FAO-56-vs-CIMIS wind bias is the over-prediction that inflates ETo "
        "(#328).\nIf CIMIS 2 m wind sits nearer the POWER (0.630) estimate than the FAO-56 (0.748) one,\n"
        "the wind adjustment -- not the LOCA2 field -- is the +5.5% ETo bias, confirmed against ground truth."
    )


if __name__ == "__main__":
    main()
