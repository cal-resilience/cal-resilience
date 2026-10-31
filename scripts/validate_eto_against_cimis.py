#!/usr/bin/env python
"""Validate our ASCE Penman-Monteith ETo against the CIMIS observed record (#248, #257).

``tests/test_penman_monteith.py`` checks six FAO-56 single-step examples and the
internal consistency of the assembled formula. What it does NOT do is check the
composite against an independent authority -- an attempt to assert the paper's
worked answer failed at 5.48 vs a recalled 5.72, and rather than tune the
tolerance until a half-remembered number passed, that assertion was replaced
with a sanity bound and an honest note.

CIMIS closes that gap far better than the paper would have. DWR operates 129
active ETo stations across California, on **grass** ground cover -- the exact
reference surface the ASCE equation is defined for -- and publishes
``day-asce-eto`` alongside the measured inputs the equation consumes.

TWO TESTS, AND THE DISTINCTION IS THE POINT
-------------------------------------------

**Test A -- the formula alone.** Drive our implementation with CIMIS's OWN
measured temperature, humidity, wind and solar radiation, and compare against
CIMIS's published ``day-asce-eto`` for the same day and station. Identical
inputs, identical target quantity, so any disagreement is our arithmetic. This
is the test that can find an implementation error, and it is the default.

**Test B -- formula plus climate model.** Drive our implementation with LOCA2
at the station's grid cell and compare against the same observed record. This
confounds two things -- our formula and LOCA2's fidelity at a point -- so a
disagreement here does not localise. Useful for characterising bias before an
ETo release (#257); useless for debugging the equation. Enabled with
``--against loca2``.

Running B without A, and reading a disagreement as a model-bias finding when it
is really a formula bug, is the specific mistake this docstring exists to
prevent.

REQUIRES AN APP KEY
-------------------
The station list is public; the data endpoint is not. Register free at
https://et.water.ca.gov/Home/Register and pass ``--app-key`` or set
``CIMIS_APP_KEY``.

Usage::

    export CIMIS_APP_KEY=...
    python scripts/validate_eto_against_cimis.py --stations 20 --days 365
    python scripts/validate_eto_against_cimis.py --against loca2 --stations 10
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

# The CURRENT API, not the legacy one. /api/data and /api/station are the paths
# CIMIS itself now lists under "legacy APIs". The current service sits behind
# Azure API Management, and the key it issues today returns 401 "Subscription
# key required" against the legacy path -- which is exactly how a working key
# was mistaken for an invalid one.
STATION_URL = "https://et.water.ca.gov/StationWeb/GetAllStations"
DATA_URL = "https://et.water.ca.gov/StationWeb/GetDataByStationNumber"

#: Azure API Management takes the key in a HEADER. That is also why a WAF sits
#: in front rejecting any query string containing "appKey": the key is not
#: supposed to be in the URL at all, so it never lands in a proxy log.
AUTH_HEADER = "Ocp-Apim-Subscription-Key"

#: [ERR2112-DATA VOLUME VIOLATION] fires above this many stations x days.
MAX_RECORDS_PER_REQUEST = 1750

#: CIMIS daily items: the ASCE reference ET we are validating against, plus the
#: inputs the equation consumes so Test A can drive our formula with the same
#: measurements CIMIS used.
DATA_ITEMS = (
    "day-asce-eto",
    "day-air-tmp-max",
    "day-air-tmp-min",
    "day-rel-hum-max",
    "day-rel-hum-min",
    "day-wind-spd-avg",  # NOT day-wind-speed; the docs name it -spd-avg
    "day-sol-rad-avg",
)

#: CIMIS anemometers are at 2 m, unlike LOCA2's 10 m field -- so Test A must not
#: apply the height adjustment or it will systematically under-read wind.
CIMIS_WIND_HEIGHT_M = 2.0

FEET_TO_M = 0.3048


def _decimal(hms: str | None) -> float | None:
    """CIMIS packs both DMS and decimal into one string: "36o48'52N / 36.814444"."""
    if not hms:
        return None
    m = re.search(r"/\s*(-?[\d.]+)", hms)
    return float(m.group(1)) if m else None


def fetch_stations(cache: pathlib.Path, app_key: str | None = None) -> list[dict]:
    if cache.exists():
        return json.loads(cache.read_text())["Stations"]
    req = urllib.request.Request(STATION_URL, headers={AUTH_HEADER: app_key} if app_key else {})
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(payload))
    return payload["Stations"]


def active_eto_stations(stations: list[dict]) -> list[dict]:
    """Active, ETo-flagged, geolocated stations.

    Filtered on IsEtoStation because the network also carries stations that
    report weather without a published ETo -- comparing against those would
    silently drop rows rather than fail.
    """
    out = []
    for s in stations:
        if s.get("IsActive") != "True" or s.get("IsEtoStation") != "True":
            continue
        lat, lon = _decimal(s.get("HmsLatitude")), _decimal(s.get("HmsLongitude"))
        if lat is None or lon is None:
            continue
        out.append(
            {
                "id": s["StationNbr"],
                "name": s["Name"],
                "county": s.get("County"),
                "lat": lat,
                "lon": lon,
                # CIMIS reports elevation in FEET; the ASCE pressure and
                # clear-sky terms want metres.
                "elevation_m": float(s["Elevation"]) * FEET_TO_M if s.get("Elevation") else None,
                "ground_cover": s.get("GroundCover"),
            }
        )
    return out


def fetch_daily(app_key: str, station_id: str, start: str, end: str) -> list[dict]:
    query = urllib.parse.urlencode(
        {
            "stationNbrs": station_id,
            "startDate": start,
            "endDate": end,
            "isHourly": "false",
            "unitOfMeasure": "M",  # degC, mm, %, W/m^2, m/s
            "dataItems": ",".join(DATA_ITEMS),
        }
    )
    req = urllib.request.Request(
        f"{DATA_URL}?{query}",
        headers={
            AUTH_HEADER: app_key,
            "Accept": "application/json",
            "User-Agent": "cal-resilience-eto-validation/0.2",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = " ".join(exc.read().decode("utf-8", errors="replace").split())[:200]
        raise RuntimeError(f"HTTP {exc.code}: {_redact(body, app_key)}") from exc
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        snippet = _redact(" ".join(raw.split())[:200], app_key)
        raise RuntimeError(f"CIMIS returned non-JSON ({len(raw)} bytes): {snippet}") from exc
    if isinstance(payload, str) or "Data" not in payload:
        raise RuntimeError(f"CIMIS error response: {_redact(str(payload)[:200], app_key)}")
    records: list[dict] = []
    for provider in payload.get("Data", {}).get("Providers", []):
        records.extend(provider.get("Records", []) or [])
    return records


def _redact(text: str, secret: str | None) -> str:
    """Strip the app key from anything destined for a log or a terminal.

    CIMIS echoes the key back inside its own error text -- an invalid-key 403
    reads "[ERR1006-INVALID APP KEY] Invalid application key [<the key>]." So
    the error handler that quotes the response body, which exists precisely so
    a failure explains itself, would print the credential. It did, once, before
    this function existed.
    """
    if not secret:
        return text
    return text.replace(secret, "<redacted>")


def _value(record: dict, key: str) -> float | None:
    """Pull a numeric value, honouring the QC flag.

    CIMIS marks suspect and missing values with a Qc code. A blank flag is good
    data; anything else is excluded rather than silently averaged in -- a
    validation that quietly includes flagged observations is measuring the
    flags as much as the formula.
    """
    item = record.get(key)
    if not isinstance(item, dict):
        return None
    if (item.get("Qc") or "").strip() not in ("", "*"):
        return None
    raw = item.get("Value")
    if raw in (None, ""):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--app-key", default=os.environ.get("CIMIS_APP_KEY"))
    ap.add_argument("--stations", type=int, default=20)
    ap.add_argument("--days", type=int, default=365)
    ap.add_argument("--end-date", default=None, help="YYYY-MM-DD; default: yesterday.")
    ap.add_argument(
        "--against",
        choices=("cimis-inputs", "loca2"),
        default="cimis-inputs",
        help="cimis-inputs (default) validates the FORMULA; loca2 validates "
        "formula+model together and cannot localise a disagreement.",
    )
    ap.add_argument(
        "--out", type=pathlib.Path, default=pathlib.Path("reports/eto_cimis_validation.csv")
    )
    args = ap.parse_args()

    import datetime as _dt

    import numpy as np
    import pandas as pd

    from cal_resilience.hazards._penman_monteith import daily_eto_penman_monteith

    stations = active_eto_stations(
        fetch_stations(pathlib.Path("data/interim/cimis/stations.json"), args.app_key)
    )
    print(f"  {len(stations)} active ETo stations (grass/alfalfa reference surface)")

    if not args.app_key:
        print(
            "\nNo app key. The station list is public; the daily record is not.\n"
            "  Register free: https://et.water.ca.gov/Home/Register\n"
            "  Then: export CIMIS_APP_KEY=... (or pass --app-key)\n\n"
            "The station list has been cached to data/interim/cimis/stations.json,\n"
            "which is what #257 needs for the ETo release location list -- so this\n"
            "run was not wasted even without a key."
        )
        return 2

    if args.against == "loca2":
        print(
            "\n  NOTE: --against loca2 compares our formula driven by LOCA2 against\n"
            "  observations. That confounds formula error with model bias at a point.\n"
            "  Run the default (cimis-inputs) first to clear the formula.\n"
        )
        print("  LOCA2 path not implemented in this first landing -- see #257.")
        return 2

    end = (
        _dt.date.fromisoformat(args.end_date)
        if args.end_date
        else _dt.date.today() - _dt.timedelta(days=1)
    )
    start = end - _dt.timedelta(days=args.days)
    if args.days > MAX_RECORDS_PER_REQUEST:
        print(
            f"  --days {args.days} exceeds the {MAX_RECORDS_PER_REQUEST}-record "
            f"per-request limit for a single station; reduce it."
        )
        return 2
    print(f"  window: {start} to {end}")

    rows: list[dict] = []
    failures = 0
    for n, st in enumerate(stations[: args.stations], 1):
        try:
            records = fetch_daily(args.app_key, st["id"], start.isoformat(), end.isoformat())
        except Exception as exc:
            # The message, not only the type. It never contains the key: the
            # RuntimeErrors above quote the response body, and urllib errors
            # are reported by type alone precisely because their str() can
            # embed the request URL.
            detail = str(exc)[:180] if isinstance(exc, RuntimeError) else type(exc).__name__
            print(f"    [{n}] {st['name']}: fetch failed -- {detail}")
            failures += 1
            if failures == 1:
                print(
                    "      (first failure shown in full; if every station fails "
                    "the cause is the request, not the station)"
                )
            continue

        kept = 0
        for rec in records:
            observed = _value(rec, "DayAsceEto")
            tmax = _value(rec, "DayAirTmpMax")
            tmin = _value(rec, "DayAirTmpMin")
            rhmax = _value(rec, "DayRelHumMax")
            rhmin = _value(rec, "DayRelHumMin")
            wind = _value(rec, "DayWindSpdAvg")
            rs_w = _value(rec, "DaySolRadAvg")
            if None in (observed, tmax, tmin, rhmax, rhmin, wind, rs_w):
                continue
            doy = float(rec.get("Julian") or 0) or None
            if doy is None:
                continue

            computed = float(
                daily_eto_penman_monteith(
                    tmin_celsius=np.array([tmin]),
                    tmax_celsius=np.array([tmax]),
                    rh_min_percent=np.array([rhmin]),
                    rh_max_percent=np.array([rhmax]),
                    wind_speed_ms=np.array([wind]),
                    # CIMIS reports solar radiation as a daily-mean W/m^2.
                    solar_radiation_mj=np.array([rs_w * 0.0864]),
                    day_of_year=np.array([doy]),
                    latitude_degrees=st["lat"],
                    elevation_m=st["elevation_m"] if st["elevation_m"] is not None else 100.0,
                    # CIMIS anemometers are at 2 m -- no height adjustment.
                    wind_measurement_height_m=CIMIS_WIND_HEIGHT_M,
                )[0]
            )
            rows.append(
                {
                    "station": st["name"],
                    "station_id": st["id"],
                    "county": st["county"],
                    "date": rec.get("Date"),
                    "observed_eto_mm": observed,
                    "computed_eto_mm": computed,
                    "residual_mm": computed - observed,
                }
            )
            kept += 1
        print(f"    [{n}/{min(args.stations, len(stations))}] {st['name']}: {kept} clean days")

    if not rows:
        print("\n  No usable observations. Check the app key and the date window.")
        return 1

    df = pd.DataFrame(rows)
    resid = df.residual_mm
    obs, comp = df.observed_eto_mm, df.computed_eto_mm

    print(
        f"\n{'=' * 74}\nOur ASCE ETo vs CIMIS published ASCE ETo, same measured inputs\n{'=' * 74}"
    )
    print(f"  station-days ....... {len(df):,} across {df.station.nunique()} stations")
    print(f"  observed mean ...... {obs.mean():.3f} mm/day")
    print(f"  computed mean ...... {comp.mean():.3f} mm/day")
    print(f"  mean bias .......... {resid.mean():+.3f} mm/day")
    print(f"  MAE ................ {resid.abs().mean():.3f} mm/day")
    print(f"  RMSE ............... {np.sqrt((resid**2).mean()):.3f} mm/day")
    print(f"  correlation ........ {obs.corr(comp):.4f}")
    print(f"  within 0.25 mm ..... {(resid.abs() <= 0.25).mean() * 100:.1f}%")
    print(f"  within 0.50 mm ..... {(resid.abs() <= 0.50).mean() * 100:.1f}%")

    print("\n  worst stations by mean absolute residual:")
    worst = df.groupby("station").residual_mm.apply(lambda s: s.abs().mean()).nlargest(5)
    for name, mae in worst.items():
        print(f"    {mae:.3f} mm/day  {name}")

    print(
        "\n  READING THIS. A correlation near 1 with a small bias means the formula\n"
        "  is right and any statewide disagreement is the climate model, not us.\n"
        "  A systematic bias points at a unit or a coefficient -- radiation in\n"
        "  W/m2 vs MJ/m2/day, or the wind height -- rather than at the physics."
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(args.out, index=False)
    print(f"\n  wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
