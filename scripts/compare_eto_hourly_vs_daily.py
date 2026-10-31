#!/usr/bin/env python
"""Does CIMIS publish daily ETo, or the sum of its hourly ETo? (#257)

DWR asked, of our validation: *"Can you clarify if you're calculating daily ETo
using the daily data or summing the hourly data?"*

We compute from **daily** data with the daily-timestep ASCE coefficients
(``Cn = 900``, ``Cd = 0.34``). The question matters because ASCE-EWRI (2005)
is explicit that the two routes do not agree: hourly application resolves the
diurnal covariance between vapour-pressure deficit and wind speed that daily
averaging flattens, and the gap is widest under advective conditions.

``validate_eto_sftp_archive.py`` measured us at **-0.038 mm/day** against
CIMIS's published daily ETo, with the residual tilted toward arid sites. If
CIMIS publishes an hourly sum, that is the expected sign and shape of a
timestep-convention difference rather than an error on either side.

This script settles it by measurement rather than argument. Three quantities
per station-day:

    A   CIMIS published daily ETo          (pub2/CimisPhase3/annualMetric)
    B   sum of CIMIS hourly ETo            (same tree, hourlyStns<YYYY>.zip)
    C   our daily computation from daily inputs

and the three differences between them:

    B - A   ~0 means CIMIS publishes the hourly sum; large means it does not
    C - A   the number the validation already reported
    C - B   how our daily computation compares to an hourly-summed reference

**Whole days only.** A day whose hourly record is short even one hour sums low,
and a spuriously low sum is indistinguishable from a real negative bias -- it
would corrupt exactly the quantity being measured. Days are dropped unless all
24 hours are present with unflagged ETo, and the count of dropped days is
reported rather than hidden.

Credentials come from the environment; never stored::

    export CIMIS_SFTP_HOST=... CIMIS_SFTP_USER=... CIMIS_SFTP_PASS=...

Usage::

    python scripts/compare_eto_hourly_vs_daily.py --years 2019-2020
    python scripts/compare_eto_hourly_vs_daily.py --years 2015-2024 --station 2
"""

from __future__ import annotations

import argparse
import io
import os
import pathlib
import sys
import zipfile
from collections import defaultdict

import numpy as np
import pandas as pd

ARCHIVE = "pub2/CimisPhase3/annualMetric"
STATION_LIST = "pub2/CIMIS Stations List (January20).xlsx"

#: Daily layout, from readme-ftp-Revised5units.txt "DAILY Default Order".
D_STATION, D_DATE, D_ETO = 0, 1, 3
D_SOLAR, D_TMAX, D_TMIN = 7, 11, 13
D_RHMAX, D_RHMIN, D_WIND = 17, 19, 25
D_REQUIRED = {
    "eto": D_ETO,
    "solar": D_SOLAR,
    "tmax": D_TMAX,
    "tmin": D_TMIN,
    "rh_max": D_RHMAX,
    "rh_min": D_RHMIN,
    "wind": D_WIND,
}

#: Hourly layout, from the same readme, "HOURLY Default Order". Hours run
#: 0100..2400 in PST and all belong to the stated date -- CIMIS does not
#: observe daylight saving, so there is no missing or doubled hour to handle.
H_STATION, H_DATE, H_HOUR, H_ETO = 0, 1, 2, 4

HOURS_PER_DAY = 24

#: CIMIS mounts its anemometer at 2 m, which is what ASCE wants.
CIMIS_WIND_HEIGHT_M = 2.0


def _connect():
    import time

    try:
        import paramiko
    except ModuleNotFoundError as exc:  # pragma: no cover - environment
        raise SystemExit(
            "paramiko is required for CIMIS SFTP access and is not installed.\n"
            "    pip install 'cal-resilience[cimis]'\n"
            "It is an optional extra: nothing in cal_resilience/ imports it, so a "
            "framework install does not pull it in."
        ) from exc

    missing = [
        v
        for v in ("CIMIS_SFTP_HOST", "CIMIS_SFTP_USER", "CIMIS_SFTP_PASS")
        if not os.environ.get(v)
    ]
    if missing:
        raise SystemExit(f"missing environment variable(s): {', '.join(missing)}")
    last: Exception | None = None
    for attempt in range(1, 6):
        transport = paramiko.Transport((os.environ["CIMIS_SFTP_HOST"], 22))
        try:
            transport.connect(
                username=os.environ["CIMIS_SFTP_USER"], password=os.environ["CIMIS_SFTP_PASS"]
            )
            return transport, paramiko.SFTPClient.from_transport(transport)
        except (EOFError, paramiko.SSHException) as exc:
            last = exc
            transport.close()
            if attempt < 5:
                time.sleep(2**attempt)
    raise SystemExit(f"no SFTP session after 5 attempts: {last!r}")


def _fetch(sftp, remote: str) -> bytes | None:
    try:
        sftp.stat(remote)
    except OSError:
        return None
    buf = io.BytesIO()
    sftp.getfo(remote, buf)
    return buf.getvalue()


def _parse_daily(blob: bytes, station_filter: int | None) -> pd.DataFrame:
    """Published daily ETo plus the inputs our own computation needs."""
    rows: list[dict] = []
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        for name in archive.namelist():
            if not name.lower().endswith(".csv"):
                continue
            for line in archive.read(name).decode("utf-8-sig", "replace").splitlines():
                parts = line.split(",")
                if len(parts) <= D_WIND + 1:
                    continue
                try:
                    station = int(parts[D_STATION])
                except ValueError:
                    continue
                if station_filter is not None and station != station_filter:
                    continue
                rec, ok = {}, True
                for key, idx in D_REQUIRED.items():
                    if parts[idx + 1].strip():  # QC flag follows its value
                        ok = False
                        break
                    try:
                        rec[key] = float(parts[idx])
                    except ValueError:
                        ok = False
                        break
                if not ok:
                    continue
                rec["station"] = station
                rec["date"] = parts[D_DATE].strip()
                rows.append(rec)
    return pd.DataFrame(rows)


def _parse_hourly(blob: bytes, station_filter: int | None) -> tuple[pd.DataFrame, dict[str, int]]:
    """Sum hourly ETo to daily totals, keeping only complete unflagged days.

    Returns the totals and a census of what was rejected, because "we dropped
    days" is only trustworthy alongside how many and why.
    """
    acc: dict[tuple[int, str], list[float]] = defaultdict(list)
    flagged: set[tuple[int, str]] = set()
    census = {"rows": 0, "flagged_rows": 0}

    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        for name in archive.namelist():
            if not name.lower().endswith(".csv"):
                continue
            for line in archive.read(name).decode("utf-8-sig", "replace").splitlines():
                parts = line.split(",")
                if len(parts) <= H_ETO + 1:
                    continue
                try:
                    station = int(parts[H_STATION])
                except ValueError:
                    continue
                if station_filter is not None and station != station_filter:
                    continue
                census["rows"] += 1
                key = (station, parts[H_DATE].strip())
                # One flagged hour taints the whole day: the sum would be a
                # partial total wearing the units of a full one.
                if parts[H_ETO + 1].strip():
                    census["flagged_rows"] += 1
                    flagged.add(key)
                    continue
                try:
                    acc[key].append(float(parts[H_ETO]))
                except ValueError:
                    flagged.add(key)

    rows, short = [], 0
    for (station, date), values in acc.items():
        if (station, date) in flagged:
            continue
        # The load-bearing check. A 23-hour day sums low, and a spuriously low
        # sum is indistinguishable from the negative bias this script exists to
        # measure.
        if len(values) != HOURS_PER_DAY:
            short += 1
            continue
        rows.append({"station": station, "date": date, "eto_hourly_sum": float(np.sum(values))})

    census["days_kept"] = len(rows)
    census["days_incomplete"] = short
    census["days_flagged"] = len(flagged)
    return pd.DataFrame(rows), census


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--years", default="2019-2020", help="e.g. 2015-2020 or 2020")
    ap.add_argument("--station", type=int, default=None)
    ap.add_argument(
        "--out", type=pathlib.Path, default=pathlib.Path("reports/eto_hourly_vs_daily.csv")
    )
    args = ap.parse_args()

    lo, _, hi = args.years.partition("-")
    years = range(int(lo), int(hi or lo) + 1)

    from cal_resilience.hazards._penman_monteith import (
        daily_eto_penman_monteith,
        w_per_m2_to_mj_per_m2_day,
    )

    transport, sftp = _connect()
    try:
        buf = io.BytesIO()
        sftp.getfo(STATION_LIST, buf)
        buf.seek(0)
        stations = (
            pd.read_excel(buf)
            .rename(columns={"Station Number": "station", "Latitude": "lat", "ELEV": "elev_m"})
            .dropna(subset=["station", "lat", "elev_m"])
            .astype({"station": int})
            .set_index("station")[["lat", "elev_m"]]
        )

        frames = []
        for year in years:
            d_blob = _fetch(sftp, f"{ARCHIVE}/dailyStns{year}.zip")
            h_blob = _fetch(sftp, f"{ARCHIVE}/hourlyStns{year}.zip")
            if d_blob is None or h_blob is None:
                print(f"  {year}: missing daily or hourly archive — skipped")
                continue
            daily = _parse_daily(d_blob, args.station)
            hourly, census = _parse_hourly(h_blob, args.station)
            if daily.empty or hourly.empty:
                print(f"  {year}: nothing usable — skipped")
                continue
            merged = daily.merge(hourly, on=["station", "date"], how="inner")
            frames.append(merged)
            print(
                f"  {year}: {len(merged):>6,} matched station-days   "
                f"(hourly: {census['days_kept']:,} whole, "
                f"{census['days_incomplete']:,} short, {census['days_flagged']:,} flagged)"
            )
    finally:
        transport.close()

    if not frames:
        print("\nNothing to compare.")
        return 1

    obs = pd.concat(frames, ignore_index=True).join(stations, on="station", how="inner")
    if obs.empty:
        print("\nNo rows had station metadata.")
        return 1

    doy = pd.to_datetime(obs.date, format="mixed").dt.dayofyear.to_numpy()
    computed = np.empty(len(obs), dtype=float)
    for _, idx in obs.groupby("station").groups.items():
        pos = obs.index.get_indexer(idx)
        sub = obs.loc[idx]
        computed[pos] = daily_eto_penman_monteith(
            tmin_celsius=sub.tmin.to_numpy(),
            tmax_celsius=sub.tmax.to_numpy(),
            rh_min_percent=sub.rh_min.to_numpy(),
            rh_max_percent=sub.rh_max.to_numpy(),
            wind_speed_ms=sub.wind.to_numpy(),
            solar_radiation_mj=w_per_m2_to_mj_per_m2_day(sub.solar.to_numpy()),
            day_of_year=doy[pos],
            latitude_degrees=float(sub.lat.iloc[0]),
            elevation_m=float(sub.elev_m.iloc[0]),
            wind_measurement_height_m=CIMIS_WIND_HEIGHT_M,
        )
    obs["eto_ours"] = computed
    obs = obs.rename(columns={"eto": "eto_published"})

    obs["B_minus_A"] = obs.eto_hourly_sum - obs.eto_published
    obs["C_minus_A"] = obs.eto_ours - obs.eto_published
    obs["C_minus_B"] = obs.eto_ours - obs.eto_hourly_sum

    print(f"\n{'=' * 72}")
    print("Hourly-summed vs published daily vs our daily computation")
    print(f"{'=' * 72}")
    print(f"  station-days  {len(obs):>10,}     stations {obs.station.nunique()}")
    print()
    print(f"  A  CIMIS published daily   mean {obs.eto_published.mean():.3f} mm/day")
    print(f"  B  CIMIS hourly summed     mean {obs.eto_hourly_sum.mean():.3f} mm/day")
    print(f"  C  our daily computation   mean {obs.eto_ours.mean():.3f} mm/day")
    print()
    for col, label in (
        ("B_minus_A", "B - A  (hourly sum vs published)"),
        ("C_minus_A", "C - A  (ours vs published)"),
        ("C_minus_B", "C - B  (ours vs hourly sum)"),
    ):
        v = obs[col]
        print(
            f"  {label:34} mean {v.mean():+.3f}  median {v.median():+.3f}  "
            f"sd {v.std():.3f}  |x|<=0.01: {(v.abs() <= 0.01).mean() * 100:5.1f}%"
        )

    print("\n  THE TEST")
    b_a = obs.B_minus_A.abs().mean()
    if b_a <= 0.02:
        print(f"    B - A is {obs.B_minus_A.mean():+.3f} mm/day. CIMIS publishes the HOURLY SUM,")
        print(f"    so our {obs.C_minus_A.mean():+.3f} against it is a timestep-convention")
        print("    difference, not an implementation error.")
    else:
        print(f"    B - A is {obs.B_minus_A.mean():+.3f} mm/day (|mean| {b_a:.3f}), too large to")
        print("    call the published daily value an hourly sum. The residual in")
        print("    validate_eto_sftp_archive.py needs another explanation.")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    obs.to_csv(args.out, index=False)
    print(f"\n  wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
