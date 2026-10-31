#!/usr/bin/env python
"""Validate the framework's ASCE ETo against the full CIMIS station archive (#257).

``validate_eto_against_cimis.py`` drives the same comparison through the CIMIS
REST API. That works, and it validated ``_penman_monteith.py`` at +0.005 mm/day
with r = 0.973 -- but over a narrow slice, because the API is rate-limited,
needs a key, and caps a request at 1,750 records. A handful of stations over a
handful of months is a spot check, not a validation.

DWR also publishes the whole archive over SFTP: ``pub2/annualMetric`` carries
``dailyStns<YYYY>.zip`` for **1982 through 2025**, each about 1.6 MB and holding
every active station's daily record for that year. One download per year gives
all stations, so the full comparison is cheaper than the sampled one -- and it
needs no API key.

**Why this matters to the drought work.** #248 asks whether to promote the
Penman-Monteith SPEI to the scored indicator, at a cost of 40% of the LOCA2
ensemble. That trade is only worth making if the PM implementation is right, and
"right" should not rest on a few station-months. This script is the evidence.

What it compares
----------------
CIMIS publishes its own ASCE reference ETo (column 4) computed from the same
station instruments this script feeds into ``daily_eto_penman_monteith``. So the
comparison isolates the *implementation*: same inputs, same standard, same
surface. A disagreement is our arithmetic, not a modelling difference.

It is NOT a validation of the LOCA2 inputs the framework actually runs on, and
cannot be. That is a separate question (#247) and stays open.

Which archive — this is the whole ballgame
------------------------------------------
DWR hosts **two** ETo datasets on the same SFTP, confirmed by them 2026-09-08:

    pub2/daily, pub2/annualMetric, ...   legacy CIMIS Penman  (retired equation)
    pub2/CimisPhase3/...                 ASCE Penman-Monteith (what we compute)

The first revision of this script pointed at ``pub2/annualMetric`` and reported
a structured residual -- bias running +0.163 in the driest quartile of stations
against -0.191 in the wettest, correlating 0.673 with station mean ETo. That was
read as a possible flaw in our implementation, biased toward drought exactly
where drought matters most.

It was not. It was the difference between two equations, which is largest in hot
advective conditions -- precisely the shape observed. Against the correct
archive the gradient largely collapses:

                                  vs legacy Penman    vs ASCE PM
    RMSE                              0.422              0.286
    correlation                       0.9811             0.9909
    within 0.50 mm/day                79.4%              94.3%
    per-station bias sd               0.211              0.104
    corr(bias, station mean ETo)     +0.671             +0.226
    driest-minus-wettest quartile    +0.390             +0.041

and every quartile ends up on the same side (-0.069 wettest to -0.028 driest):
a small uniform underestimate, not a sign flip. We do **not** run high in arid
California.

The default is therefore ``--archive asce``. ``legacy`` is kept only to
reproduce the comparison that raised the question.

Result, 1989-2025, 123 stations, 701,611 station-days
------------------------------------------------------
::

    mean bias      -0.038 mm/day        correlation        0.9909
    RMSE            0.286 mm/day        within 0.25 mm/day   63.1%
                                        within 0.50 mm/day   94.3%

Coverage note: the Phase3 tree uses the modern column layout across its whole
span, so no year is refused for the format reason described below. Pre-1995
years survive QC only sparsely -- 32 usable station-days in 1989 -- because the
full sensor set required for ASCE PM was not yet deployed. The substantive span
is 1995-2025.

The legacy tree additionally changed layout in June 2014 (hence the separate
``readme (prior to June 2014)units.txt``): the QC flag precedes its value rather
than following it, and both layouts carry 31 columns so a width check cannot
tell them apart. Legacy years before the switch are detected and refused rather
than decoded into nonsense. An earlier revision parsed them with the modern
indices, rejected every row as flagged, and reported "0 unflagged station-days"
while exiting 0 -- silently turning a claimed 44-year validation into a 12-year
one.

Credentials
-----------
Read from the environment; never hardcoded, never written to disk::

    export CIMIS_SFTP_HOST=... CIMIS_SFTP_USER=... CIMIS_SFTP_PASS=...

Usage
-----
::

    # a couple of years, all stations -- a quick check
    python scripts/validate_eto_sftp_archive.py --years 2019-2020

    # the full archive
    python scripts/validate_eto_sftp_archive.py --years 1982-2025

    # one station, for chasing an outlier
    python scripts/validate_eto_sftp_archive.py --years 2015-2020 --station 2
"""

from __future__ import annotations

import argparse
import io
import os
import pathlib
import sys
import time
import zipfile

import numpy as np
import pandas as pd

#: Positional layout of ``pub2/*Metric/<YYYY>daily<SSS>.csv``. The files have no
#: header row, so these indices ARE the schema -- from
#: ``pub2/readme-ftp-Revised5units.txt``, "DAILY Default Order of Data Columns",
#: converted from its 1-based listing. Each value is followed by its QC flag.
COL_STATION = 0
COL_DATE = 1
COL_ETO = 3
COL_SOLAR_W = 7  # W/m^2 in the Metric folders, Ly/day in the English ones
COL_TMAX = 11
COL_TMIN = 13
COL_RH_MAX = 17
COL_RH_MIN = 19
COL_WIND_MS = 25

#: (value, qc) index pairs that must all be unflagged for a row to be compared.
REQUIRED = {
    "eto": (COL_ETO, COL_ETO + 1),
    "solar": (COL_SOLAR_W, COL_SOLAR_W + 1),
    "tmax": (COL_TMAX, COL_TMAX + 1),
    "tmin": (COL_TMIN, COL_TMIN + 1),
    "rh_max": (COL_RH_MAX, COL_RH_MAX + 1),
    "rh_min": (COL_RH_MIN, COL_RH_MIN + 1),
    "wind": (COL_WIND_MS, COL_WIND_MS + 1),
}

#: CIMIS mounts its anemometer at 2 m, which is what ASCE wants -- so unlike the
#: 10 m LOCA2 field, no logarithmic height adjustment applies here. Getting this
#: wrong would bias every computed ETo in the same direction and still look
#: plausible, which is why it is named rather than left as a default.
CIMIS_WIND_HEIGHT_M = 2.0

#: The two archives DWR hosts, confirmed by them on 2026-09-08.
#:
#: **They are different equations, and the default matters.** The legacy tree
#: (``pub2/daily``, ``pub2/annualMetric``, ...) publishes ETo from the retired
#: **CIMIS Penman**; ``pub2/CimisPhase3/`` publishes **ASCE Penman-Monteith**,
#: which is what this framework computes. Validating against the legacy tree
#: measures the difference between two equations and calls it our error.
#:
#: DWR: "The daily/hourly/monthly folders under Pub2 contain the data that uses
#: the legacy CIMIS Penman equation. In the Pub2 folder, you will see another
#: folder named 'CimisPhase3' -- this contains daily/hourly/monthly data using
#: the ASCE PM equation. At some point in the future we will cease to upload
#: the legacy ETo data, but that date has not been determined yet."
#:
#: So ``asce`` is the default and ``legacy`` is kept only to reproduce the
#: comparison that motivated the question.
ARCHIVES = {
    "asce": "pub2/CimisPhase3/annualMetric",
    "legacy": "pub2/annualMetric",
}
STATION_LIST = "pub2/CIMIS Stations List (January20).xlsx"


def _connect():
    """Open an SFTP session from environment credentials."""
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
        raise SystemExit(
            f"missing environment variable(s): {', '.join(missing)}\n"
            "Credentials are read from the environment and never stored in the repo."
        )
    # The DWR endpoint intermittently drops a handshake BEFORE auth, which
    # paramiko surfaces as a bare EOFError from start_client() -- indistinguishable
    # at a glance from a credential problem, and it is not one. Measured over 12
    # sequential connects: 1 failure, ~8%. Low, but a 44-year sweep makes 44
    # connections, so a single unretried drop kills a long download.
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
                delay = 2**attempt
                print(f"  SFTP handshake failed ({type(exc).__name__}); retry in {delay}s")
                time.sleep(delay)
    raise SystemExit(f"could not establish an SFTP session after 5 attempts: {last!r}")


def _load_stations(sftp) -> pd.DataFrame:
    """Station number -> latitude / elevation, needed for Ra and pressure."""
    buf = io.BytesIO()
    sftp.getfo(STATION_LIST, buf)
    buf.seek(0)
    df = pd.read_excel(buf)
    df = df.rename(
        columns={"Station Number": "station", "Latitude": "lat", "ELEV": "elev_m", "Name": "name"}
    )
    df = df.dropna(subset=["station", "lat", "elev_m"])
    df["station"] = df["station"].astype(int)
    return df.set_index("station")[["name", "lat", "elev_m"]]


def _is_legacy_layout(line: str) -> bool:
    """True for the pre-June-2014 column layout.

    DWR changed the extract format in June 2014, which is why ``pub2`` carries a
    separate ``readme (prior to June 2014)units.txt``. Both layouts have 31
    columns, so a width check does not distinguish them -- the ordering does:

        2014+   value,flag,value,flag...   flag is blank when the value passed QC
        pre     flag,value,flag,value...   flag is ``*`` when the value passed QC

    So in the legacy layout the field after the Julian date is a flag rather
    than a number. Detected rather than assumed from the filename year, because
    the switch happened mid-year and a file named 2014 spans both.
    """
    parts = line.split(",")
    if len(parts) <= COL_ETO:
        return False
    candidate = parts[COL_ETO].strip()
    if not candidate:
        return False
    try:
        float(candidate)
    except ValueError:
        return True  # a flag character sits where the 2014+ layout puts ETo
    return False


def _parse_year(blob: bytes, station_filter: int | None) -> pd.DataFrame:
    """Parse one ``dailyStns<YYYY>.zip`` into unflagged daily rows.

    Raises on the pre-June-2014 layout rather than returning an empty frame.
    An earlier revision applied the 2014+ column indices unconditionally: every
    QC check landed on a data field, every row was rejected as flagged, and the
    run reported "0 unflagged station-days" for 1982-2013 while exiting 0. That
    is indistinguishable in the output from a genuinely empty year, and it
    silently turned a claimed 44-year validation into a 12-year one.
    """
    rows: list[dict] = []
    legacy_seen = 0
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        for name in archive.namelist():
            if not name.lower().endswith(".csv"):
                continue
            # utf-8-sig, not utf-8: the Phase3 files carry a BOM, and int() on
            # "\ufeff2" raises ValueError -- which this parser treats as a stray
            # header and skips, silently dropping the first day of every file.
            for line in archive.read(name).decode("utf-8-sig", "replace").splitlines():
                parts = line.split(",")
                if len(parts) <= COL_WIND_MS + 1:
                    continue
                if _is_legacy_layout(line):
                    legacy_seen += 1
                    continue
                try:
                    station = int(parts[COL_STATION])
                except ValueError:
                    continue  # a stray header or blank line
                if station_filter is not None and station != station_filter:
                    continue
                # Every required input must be present AND unflagged. A blank
                # flag is a pass; anything else marks an intervention, and a
                # sensor fault scored against our arithmetic is not a validation.
                record, ok = {}, True
                for key, (vi, qi) in REQUIRED.items():
                    if parts[qi].strip():
                        ok = False
                        break
                    try:
                        record[key] = float(parts[vi])
                    except ValueError:
                        ok = False
                        break
                if not ok:
                    continue
                record["station"] = station
                record["date"] = parts[COL_DATE].strip()
                rows.append(record)
    if legacy_seen and not rows:
        raise ValueError(
            f"this archive year uses the pre-June-2014 column layout "
            f"({legacy_seen:,} rows); the flag precedes the value rather than "
            "following it, and the field order differs. Parsing it with the "
            "2014+ indices yields silent nonsense, so it is refused. Use "
            "--years 2014-2025, or add explicit support for the legacy layout "
            "documented in 'pub2/readme (prior to June 2014)units.txt'."
        )
    return pd.DataFrame(rows)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--years", default="2019-2020", help="e.g. 2015-2020 or 2020")
    ap.add_argument("--station", type=int, default=None, help="restrict to one station number")
    ap.add_argument(
        "--archive",
        choices=sorted(ARCHIVES),
        default="asce",
        help="asce = CimisPhase3 (ASCE Penman-Monteith, what we compute); "
        "legacy = the retired CIMIS Penman tree. Default asce.",
    )
    ap.add_argument(
        "--out", type=pathlib.Path, default=pathlib.Path("reports/eto_sftp_validation.csv")
    )
    ap.add_argument(
        "--per-station-out",
        type=pathlib.Path,
        default=pathlib.Path("reports/eto_sftp_validation_by_station.csv"),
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
        stations = _load_stations(sftp)
        print(f"  station metadata: {len(stations)} stations\n")
        frames = []
        skipped: list[int] = []
        for year in years:
            remote = f"{ARCHIVES[args.archive]}/dailyStns{year}.zip"
            try:
                info = sftp.stat(remote)
            except OSError:
                print(f"  {year}: not in the archive — skipped")
                continue
            buf = io.BytesIO()
            sftp.getfo(remote, buf)
            try:
                df = _parse_year(buf.getvalue(), args.station)
            except ValueError as exc:
                print(f"  {year}: SKIPPED — {exc}")
                skipped.append(year)
                continue
            frames.append(df)
            print(
                f"  {year}: {info.st_size / 1048576:5.1f} MB  "
                f"{len(df):>7,} unflagged station-days  "
                f"({df.station.nunique() if len(df) else 0} stations)"
            )
    finally:
        transport.close()

    if not frames or not sum(len(f) for f in frames):
        print("\nNo usable rows. Check --years / --station.")
        return 1

    if skipped:
        print(
            f"\n  NOTE: {len(skipped)} year(s) skipped for the legacy layout: "
            f"{skipped[0]}-{skipped[-1]}. The result below covers "
            f"{min(y for y in years if y not in skipped)}-{max(y for y in years if y not in skipped)}, "
            "NOT the full requested range."
        )

    obs = pd.concat(frames, ignore_index=True)
    obs = obs.join(stations, on="station", how="inner")
    if obs.empty:
        print("\nNo rows had station metadata (lat/elevation).")
        return 1

    doy = pd.to_datetime(obs.date, format="mixed").dt.dayofyear.to_numpy()

    # Latitude and elevation are per-station, and both enter the radiation and
    # pressure terms, so this is grouped rather than vectorised over one scalar.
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
    obs["computed_eto"] = computed
    obs["bias"] = obs.computed_eto - obs.eto

    print(f"\n{'=' * 72}")
    print("ASCE Penman-Monteith: framework vs CIMIS published reference ETo")
    print(f"{'=' * 72}")
    print(f"  archive                {args.archive:>12}  ({ARCHIVES[args.archive]})")
    print(f"  station-days compared  {len(obs):>12,}")
    print(f"  stations               {obs.station.nunique():>12,}")
    print(f"  years                  {years.start}-{years.stop - 1}")
    print()
    print(f"  observed mean          {obs.eto.mean():>12.3f} mm/day")
    print(f"  computed mean          {obs.computed_eto.mean():>12.3f} mm/day")
    print(f"  mean bias              {obs.bias.mean():>+12.3f} mm/day")
    print(f"  median bias            {obs.bias.median():>+12.3f} mm/day")
    print(f"  RMSE                   {np.sqrt((obs.bias**2).mean()):>12.3f} mm/day")
    print(f"  correlation            {obs.eto.corr(obs.computed_eto):>12.4f}")
    print(f"  within 0.25 mm/day     {(obs.bias.abs() <= 0.25).mean() * 100:>11.1f}%")
    print(f"  within 0.50 mm/day     {(obs.bias.abs() <= 0.50).mean() * 100:>11.1f}%")

    per = (
        obs.groupby(["station", "name"])
        .agg(
            n=("bias", "size"),
            mean_bias=("bias", "mean"),
            rmse=("bias", lambda s: float(np.sqrt((s**2).mean()))),
            # NOT named `corr`: attribute access on a row would then resolve to
            # Series.corr, the pandas method, and format as a bound method
            # rather than raising anything that points at the cause.
            pearson_r=("eto", lambda s: float(s.corr(obs.loc[s.index, "computed_eto"]))),
        )
        .reset_index()
        .sort_values("mean_bias")
    )
    print(
        f"\n  per-station mean bias: median {per.mean_bias.median():+.3f}, "
        f"p5 {per.mean_bias.quantile(.05):+.3f}, p95 {per.mean_bias.quantile(.95):+.3f}"
    )
    print("\n  five most negative / most positive stations:")
    for _, r in pd.concat([per.head(5), per.tail(5)]).iterrows():
        print(
            f"    {int(r.station):>4} {str(r['name'])[:34]:34} n={int(r.n):>6,} "
            f"bias={r.mean_bias:+.3f}  rmse={r.rmse:.3f}  r={r.pearson_r:.3f}"
        )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    obs.to_csv(args.out, index=False)
    per.to_csv(args.per_station_out, index=False)
    print(f"\n  wrote {args.out}")
    print(f"  wrote {args.per_station_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
