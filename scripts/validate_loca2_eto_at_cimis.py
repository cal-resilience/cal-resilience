#!/usr/bin/env python
"""Validate LOCA2-driven ETo against the CIMIS observed record (#257, #247).

This is the validation that gates the projected-ETo release artefact, and it is
NOT the one `validate_eto_sftp_archive.py` already did.

    validate_eto_sftp_archive.py   CIMIS station inputs -> our PM code -> CIMIS ETo
                                   Validates the EQUATION. r = 0.9909 over
                                   701,579 station-days.

    this script                    LOCA2 historical -> our PM code -> CIMIS ETo
                                   Validates the CHAIN, which is what would
                                   actually be shipped.

The distinction is load-bearing. The artefact would be computed from LOCA2, so
any bias in `rsds`, `hursmin`, `hursmax` or `wspeed` propagates straight into
the published values -- and is completely invisible to the first validation,
which fed the equation station observations rather than model output.
Publishing on the strength of the first alone would overstate what has been
checked.

**Expect this to look "worse", and read it correctly.** A downscaled climate
model has no skill at reproducing a specific day at a specific station; it
reproduces a distribution. Daily correlation is therefore the wrong metric and
is reported only to make that concrete. The metrics that matter are
climatological:

* **monthly-mean ETo** -- does the model get the seasonal cycle right?
* **annual-total ETo** -- does it get the water-year magnitude right?
* **interannual variability** -- does it get the spread between years right?
* **the bias by station aridity** -- is the error structured geographically?

Overlap is bounded by LOCA2 historical ending in 2014, so 1982-2014 at the 123
CIMIS stations that survive QC in the observed record.

Cache
-----
Needs LOCA2 historical for the **six** ETo variables at the CIMIS station
cells -- 123 cells, roughly 2.3 GB. (Six, not the drought set's seven: ETo has
no precipitation term. The prefetch below fetches all seven because `pr` comes
with the drought hazard's variable set; the extra is harmless.) **Cache-only by default**: `fetch_point_cached` does
not raise on a miss, it silently downloads, and 123 cells x 6 variables over a
slow link presents as a hang rather than an error. `--allow-fetch` opts in.

Usage::

    python scripts/prefetch_cal_adapt.py --portfolio <cimis_stations.parquet> \
        --scope all --hazards drought --resume
    python scripts/validate_loca2_eto_at_cimis.py --years 1995-2014

Credentials for the CIMIS side come from the environment; never stored::

    export CIMIS_SFTP_HOST=... CIMIS_SFTP_USER=... CIMIS_SFTP_PASS=...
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

ARCHIVE = "pub2/CimisPhase3/annualMetric"
STATION_LIST = "pub2/CIMIS Stations List (January20).xlsx"

#: Daily layout of the CIMIS archive, from readme-ftp-Revised5units.txt.
D_STATION, D_DATE, D_ETO = 0, 1, 3

#: LOCA2 historical ends here; the CIMIS record starts 1982.
LOCA2_HISTORICAL_END = 2014
CIMIS_RECORD_START = 1982

#: The historical spec `prefetch_cal_adapt.py` actually writes for the drought
#: variable set. The cell cache is keyed by (variable, scenario, start, end), so
#: requesting any other range is a guaranteed miss however warm the cache is --
#: an earlier revision asked for the comparison window directly and would have
#: refused every station AFTER the prefetch had run. Fetch this, subset after.
FETCH_RANGE = (1961, LOCA2_HISTORICAL_END)

PM_VARIABLES = ("tasmin", "tasmax", "rsds", "hursmin", "hursmax", "wspeed")


def _connect():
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


def _stations(sftp) -> pd.DataFrame:
    """Station number -> lat / lon / elevation. Longitude matters here: the
    other validator drops it because it never samples a grid."""
    buf = io.BytesIO()
    sftp.getfo(STATION_LIST, buf)
    buf.seek(0)
    df = pd.read_excel(buf).rename(
        columns={
            "Station Number": "station",
            "Latitude": "lat",
            "Longitude": "lon",
            "ELEV": "elev_m",
            "Name": "name",
        }
    )
    df = df.dropna(subset=["station", "lat", "lon", "elev_m"])
    df["station"] = df["station"].astype(int)
    return df.set_index("station")[["name", "lat", "lon", "elev_m"]]


def _observed_daily_eto(sftp, years: range, stations: set[int]) -> pd.DataFrame:
    """CIMIS published daily ETo, unflagged rows only."""
    rows: list[dict] = []
    for year in years:
        remote = f"{ARCHIVE}/dailyStns{year}.zip"
        try:
            sftp.stat(remote)
        except OSError:
            continue
        buf = io.BytesIO()
        sftp.getfo(remote, buf)
        with zipfile.ZipFile(buf) as archive:
            for name in archive.namelist():
                if not name.lower().endswith(".csv"):
                    continue
                for line in archive.read(name).decode("utf-8-sig", "replace").splitlines():
                    parts = line.split(",")
                    if len(parts) <= D_ETO + 1 or parts[D_ETO + 1].strip():
                        continue
                    try:
                        station = int(parts[D_STATION])
                        eto = float(parts[D_ETO])
                    except ValueError:
                        continue
                    if station in stations:
                        rows.append(
                            {"station": station, "date": parts[D_DATE].strip(), "eto_obs": eto}
                        )
        print(f"    {year}: {len(rows):,} observed station-days so far", flush=True)
    return pd.DataFrame(rows)


def _cached(src, variable: str, y0: int, y1: int, lat: float, lon: float) -> bool:
    from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

    i, j = snap_to_loca2_cell(lat, lon)
    try:
        return src.cell_cache_path(
            variable,
            "historical",
            y0,
            y1,
            i,
            j,
            timescale="daily",
            downscaling_method="Statistical",
        ).exists()
    except (RuntimeError, AttributeError):
        return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--years", default="1995-2014", help=f"within {CIMIS_RECORD_START}-{LOCA2_HISTORICAL_END}"
    )
    ap.add_argument("--stations", type=int, default=None, help="cap the station count")
    ap.add_argument(
        "--min-days",
        type=int,
        default=365,
        help="drop stations with fewer than this many paired days from the "
        "PER-STATION statistics (default 365). Pooled daily/monthly/annual "
        "metrics are unaffected -- they are computed over every paired day. "
        "Run 015 is why this exists: two stations contributed a single day "
        "each, with an observed ETo of 0.0 mm/day, and dominated the "
        "per-station aridity correlation at -0.518 where the value over "
        "stations with a real record is -0.11.",
    )
    ap.add_argument("--allow-fetch", action="store_true", help="permit live S3 fetches on a miss")
    ap.add_argument(
        "--out", type=pathlib.Path, default=pathlib.Path("reports/loca2_vs_cimis_eto.csv")
    )
    args = ap.parse_args()

    lo, _, hi = args.years.partition("-")
    y0, y1 = int(lo), int(hi or lo)
    if y1 > LOCA2_HISTORICAL_END:
        print(f"  NOTE: LOCA2 historical ends {LOCA2_HISTORICAL_END}; clipping.")
        y1 = LOCA2_HISTORICAL_END
    years = range(max(y0, CIMIS_RECORD_START), y1 + 1)

    from cal_resilience.data_sources import get_source, load_builtin_data_sources
    from cal_resilience.hazards._climate_utils import per_member_indicator
    from cal_resilience.hazards._drought_utils import kelvin_to_celsius
    from cal_resilience.hazards._penman_monteith import (
        daily_eto_penman_monteith,
        w_per_m2_to_mj_per_m2_day,
    )

    load_builtin_data_sources()
    src = get_source("cal_adapt")

    transport, sftp = _connect()
    try:
        meta = _stations(sftp)
        print(f"  {len(meta)} CIMIS stations with coordinates")
        usable = [
            s
            for s, r in meta.iterrows()
            if args.allow_fetch
            or all(_cached(src, v, *FETCH_RANGE, r.lat, r.lon) for v in PM_VARIABLES)
        ]
        if not usable:
            print(
                f"\nNo station has all {len(PM_VARIABLES)} LOCA2 variables cached for "
                f"{years.start}-{years.stop - 1}.\n"
                "Prefetch them first (see the module docstring), or pass --allow-fetch\n"
                "and expect a long wait: 123 cells x 6 variables over the full record."
            )
            return 2
        if args.stations:
            usable = usable[: args.stations]
        print(f"  {len(usable)} station(s) with a warm LOCA2 cache\n  fetching observed ETo...")
        obs = _observed_daily_eto(sftp, years, set(usable))
    finally:
        transport.close()

    if obs.empty:
        print("\nNo observed ETo in range.")
        return 1

    obs["date"] = pd.to_datetime(obs.date, format="mixed")
    rows: list[dict] = []
    for n, station in enumerate(usable, 1):
        r = meta.loc[station]
        arrays = {}
        try:
            for var in PM_VARIABLES:
                da = src.fetch_point_cached(
                    variable=var,
                    lat=float(r.lat),
                    lon=float(r.lon),
                    scenario="historical",
                    start_year=FETCH_RANGE[0],
                    end_year=FETCH_RANGE[1],
                    timescale="daily",
                    downscaling_method="Statistical",
                )
                arrays[var] = per_member_indicator(da)
        except Exception as exc:
            print(f"    [{n}/{len(usable)}] station {station}: unavailable ({exc})")
            continue

        # The ensemble median, member-by-member, NOT a mean of the inputs.
        # Averaging the inputs first and running PM once would evaluate a
        # nonlinear equation at the mean of its arguments, which is not the
        # mean of the equation. Compute per member, then take the median.
        time_index = pd.to_datetime(arrays["tasmin"]["time"].values)
        labels = (
            [str(x) for x in arrays["tasmin"].coords["simulation"].values]
            if "simulation" in arrays["tasmin"].dims
            else ["single"]
        )
        common = [
            g
            for g in labels
            if all(
                "simulation" not in a.dims or g in {str(x) for x in a.coords["simulation"].values}
                for a in arrays.values()
            )
        ]
        per_member = []
        for gcm in common:

            def pick(a, _g=gcm):
                return a.sel(simulation=_g) if "simulation" in a.dims else a

            per_member.append(
                daily_eto_penman_monteith(
                    tmin_celsius=kelvin_to_celsius(pick(arrays["tasmin"]).values),
                    tmax_celsius=kelvin_to_celsius(pick(arrays["tasmax"]).values),
                    rh_min_percent=np.asarray(pick(arrays["hursmin"]).values, dtype=float),
                    rh_max_percent=np.asarray(pick(arrays["hursmax"]).values, dtype=float),
                    wind_speed_ms=np.asarray(pick(arrays["wspeed"]).values, dtype=float),
                    solar_radiation_mj=w_per_m2_to_mj_per_m2_day(pick(arrays["rsds"]).values),
                    day_of_year=time_index.dayofyear.to_numpy(),
                    latitude_degrees=float(r.lat),
                    elevation_m=float(r.elev_m),
                )
            )
        if not per_member:
            continue
        model = pd.DataFrame(
            {"date": time_index, "eto_loca2": np.median(np.vstack(per_member), axis=0)}
        )
        # Subset to the comparison window here: the cache only holds
        # FETCH_RANGE, so the fetch is wider than the comparison by design.
        model = model[model.date.dt.year.between(years.start, years.stop - 1)]
        merged = model.merge(obs[obs.station == station], on="date", how="inner")
        merged["station"] = station
        merged["name"] = r["name"]
        merged["lat"] = float(r.lat)
        rows.append(merged)
        print(
            f"    [{n}/{len(usable)}] {r['name'][:28]}: {len(merged):,} paired days, "
            f"{len(common)} members",
            flush=True,
        )

    if not rows:
        print("\nNothing paired.")
        return 1
    d = pd.concat(rows, ignore_index=True)
    d["bias"] = d.eto_loca2 - d.eto_obs
    d["month"] = d.date.dt.month
    d["year"] = d.date.dt.year

    print(f"\n{'=' * 72}\nLOCA2-driven ETo vs CIMIS observed\n{'=' * 72}")
    print(
        f"  stations {d.station.nunique()}   paired days {len(d):,}   "
        f"years {d.year.min()}-{d.year.max()}\n"
    )

    print("  DAILY -- reported to show why it is the wrong metric:")
    print(
        f"    mean bias {d.bias.mean():+.3f} mm/day   RMSE {np.sqrt((d.bias**2).mean()):.3f}   "
        f"r {d.eto_obs.corr(d.eto_loca2):.3f}"
    )

    mon = d.groupby(["station", "month"])[["eto_obs", "eto_loca2"]].mean().reset_index()
    print("\n  MONTHLY MEAN -- the seasonal cycle:")
    print(
        f"    mean bias {(mon.eto_loca2 - mon.eto_obs).mean():+.3f} mm/day   "
        f"r {mon.eto_obs.corr(mon.eto_loca2):.3f}"
    )

    ann = d.groupby(["station", "year"])[["eto_obs", "eto_loca2"]].sum().reset_index()
    print("\n  ANNUAL TOTAL -- water-year magnitude:")
    print(
        f"    mean bias {(ann.eto_loca2 - ann.eto_obs).mean():+.1f} mm/yr   "
        f"({(ann.eto_loca2.mean() / ann.eto_obs.mean() - 1) * 100:+.1f}%)   "
        f"r {ann.eto_obs.corr(ann.eto_loca2):.3f}"
    )

    iav = ann.groupby("station")[["eto_obs", "eto_loca2"]].std()
    print("\n  INTERANNUAL VARIABILITY -- sd of annual totals, per station:")
    print(
        f"    observed {iav.eto_obs.mean():.0f} mm   LOCA2 {iav.eto_loca2.mean():.0f} mm   "
        f"ratio {iav.eto_loca2.mean() / iav.eto_obs.mean():.2f}"
    )

    per = (
        d.groupby(["station", "name"])
        .agg(n=("bias", "size"), bias=("bias", "mean"), obs=("eto_obs", "mean"))
        .reset_index()
    )
    # A station with one paired day carries the same weight in the per-station
    # rollups as one with 7,049. Run 015 had exactly that: Ripley and
    # Westmorland North contributed a single day each at an observed ETo of
    # 0.0 mm/day -- not a physical value -- with biases of +7.1 and +2.7. They
    # moved the aridity correlation from -0.11 to -0.52, which would have been
    # reported as a strong structured bias that is not there.
    #
    # Pooled metrics above are untouched: two days in 434,611 change nothing.
    # Only the per-station statistics are vulnerable, so only they are filtered.
    short = per[per.n < args.min_days]
    if len(short):
        print(
            f"\n  {len(short)} station(s) excluded from per-station statistics "
            f"(< {args.min_days} paired days): "
            + ", ".join(f"{r['name'][:20]} (n={int(r.n)})" for _, r in short.head(4).iterrows())
            + ("..." if len(short) > 4 else "")
        )
    per_full, per = per, per[per.n >= args.min_days]

    # Persist BEFORE the last analysis block. An earlier revision wrote after
    # it, and a qcut failure on a one-station run destroyed a complete result:
    # every number had been computed and printed, then the process died before
    # to_csv. The summary below is a convenience; the CSVs are the output.
    args.out.parent.mkdir(parents=True, exist_ok=True)
    d.to_csv(args.out, index=False)
    # The unfiltered frame, so the exclusion is auditable rather than invisible.
    per_full.to_csv(args.out.with_name(args.out.stem + "_by_station.csv"), index=False)

    # Quartiles need four distinct station means. A partial cache -- the normal
    # state while a prefetch is still running -- can leave one, and pandas
    # raises "Bin edges must be unique" rather than degrading. Skip instead:
    # the aridity structure is a diagnostic, not the result.
    print("\n  BIAS BY STATION ARIDITY (quartiles of observed mean ETo):")
    if per.obs.nunique() >= 4:
        q = pd.qcut(per.obs, 4, labels=["wettest", "2", "3", "driest"])
        for k, v in per.groupby(q, observed=True).bias.mean().items():
            print(f"    {k:8} {v:+.3f} mm/day")
        print(f"    corr(station bias, station mean ETo) = {per.bias.corr(per.obs):+.3f}")
    else:
        print(f"    skipped -- needs 4+ stations, have {per.obs.nunique()}")
        for _, r in per.iterrows():
            print(f"    {str(r['name'])[:30]:30} bias {r.bias:+.3f} mm/day  (obs {r.obs:.2f})")
    print(f"\n  wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
