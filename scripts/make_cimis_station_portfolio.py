#!/usr/bin/env python
"""Write the CIMIS station list as a portfolio parquet, for the LOCA2 prefetch.

`prefetch_cal_adapt.py` takes a portfolio and fetches the LOCA2 cells it
occupies. The LOCA2-vs-CIMIS ETo validation (#257) needs those cells at the
*station* coordinates, which are not in any facility portfolio -- so this turns
the station list into the shape the prefetch already understands.

123 stations fall in 123 distinct LOCA2 cells, roughly 2.3 GB over the
1982-2014 overlap. ETo needs six variables -- tasmin, tasmax, rsds, hursmin,
hursmax, wspeed -- and no precipitation; `--hazards drought` fetches `pr` too,
which is harmless and saves teaching the prefetch a new variable set.

Credentials come from the environment; never stored::

    export CIMIS_SFTP_HOST=... CIMIS_SFTP_USER=... CIMIS_SFTP_PASS=...

Usage::

    python scripts/make_cimis_station_portfolio.py
    python scripts/prefetch_cal_adapt.py \
        --portfolio data/interim/cimis_stations.parquet \
        --scope all --hazards drought --resume
"""

from __future__ import annotations

import argparse
import io
import os
import pathlib
import sys
import time


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "-o",
        "--out",
        type=pathlib.Path,
        default=pathlib.Path("data/interim/cimis_stations.parquet"),
    )
    ap.add_argument(
        "--validated-only",
        action="store_true",
        help="restrict to stations listed in reports/eto_asce_full_by_station.csv. "
        "That file is written by validate_eto_sftp_archive.py and is NOT tracked, so "
        "this flag only works on a machine that has already run it. Without it every "
        "station with coordinates is included, which costs a larger prefetch and "
        "nothing else -- the comparison skips stations with no usable observations.",
    )
    args = ap.parse_args()

    import pandas as pd

    try:
        import paramiko
    except ModuleNotFoundError as exc:  # pragma: no cover - environment
        raise SystemExit(
            "paramiko is required for CIMIS SFTP access and is not installed.\n"
            "    pip install 'cal-resilience[cimis]'\n"
            "It is an optional extra: nothing in cal_resilience/ imports it, so a "
            "framework install does not pull it in."
        ) from exc

    for var in ("CIMIS_SFTP_HOST", "CIMIS_SFTP_USER", "CIMIS_SFTP_PASS"):
        if not os.environ.get(var):
            raise SystemExit(f"missing environment variable {var}")

    last: Exception | None = None
    for attempt in range(1, 6):
        transport = paramiko.Transport((os.environ["CIMIS_SFTP_HOST"], 22))
        try:
            transport.connect(
                username=os.environ["CIMIS_SFTP_USER"], password=os.environ["CIMIS_SFTP_PASS"]
            )
            break
        except (EOFError, paramiko.SSHException) as exc:
            last = exc
            transport.close()
            if attempt < 5:
                time.sleep(2**attempt)
    else:
        raise SystemExit(f"no SFTP session after 5 attempts: {last!r}")

    sftp = paramiko.SFTPClient.from_transport(transport)
    buf = io.BytesIO()
    sftp.getfo("pub2/CIMIS Stations List (January20).xlsx", buf)
    transport.close()
    buf.seek(0)

    df = pd.read_excel(buf).rename(
        columns={
            "Station Number": "station",
            "Latitude": "latitude",
            "Longitude": "longitude",
            "ELEV": "elev_m",
            "Name": "name",
            "County": "county",
        }
    )
    df = df.dropna(subset=["station", "latitude", "longitude"])
    df["station"] = df["station"].astype(int)

    if args.validated_only:
        ref = pathlib.Path("reports/eto_asce_full_by_station.csv")
        if not ref.exists():
            raise SystemExit(
                f"{ref} not found.\n"
                "It is written by validate_eto_sftp_archive.py and is not tracked in "
                "the repo, so a fresh checkout will never have it.\n"
                "Either drop --validated-only -- the prefetch is larger but the result "
                "is the same, since stations without usable observations contribute "
                "nothing -- or generate it first:\n"
                "    python scripts/validate_eto_sftp_archive.py --years 1995-2025"
            )
        keep = set(pd.read_csv(ref).station.astype(int))
        df = df[df.station.isin(keep)]

    # The prefetch keys on bldg_id/latitude/longitude, but it loads through
    # Portfolio.from_parquet -> Facility, which REQUIRES address and city too.
    # A weather station has neither, so they are synthesised rather than
    # omitted: the alternative is a pydantic ValidationError at load time that
    # says nothing about stations. Nothing downstream reads them -- the prefetch
    # uses only the coordinates.
    out = pd.DataFrame(
        {
            "bldg_id": "CIMIS-" + df.station.astype(str),
            "bldg_name": df.name.astype(str),
            "address": "CIMIS station " + df.station.astype(str),
            "city": df.name.astype(str),
            "county": df.county.astype(str) if "county" in df else "Unknown",
            "latitude": df.latitude.astype(float),
            "longitude": df.longitude.astype(float),
        }
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(args.out)

    from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

    cells = {snap_to_loca2_cell(a, b) for a, b in zip(out.latitude, out.longitude, strict=True)}
    print(f"  wrote {len(out)} stations to {args.out}")
    print(f"  distinct LOCA2 cells: {len(cells)}")
    print("\n  Next:")
    print(f"    python scripts/prefetch_cal_adapt.py --portfolio {args.out} \\")
    print("        --scope all --hazards drought --resume")
    return 0


if __name__ == "__main__":
    sys.exit(main())
