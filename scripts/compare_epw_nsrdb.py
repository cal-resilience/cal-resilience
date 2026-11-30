"""Compare the weather library's solar columns with the NSRDB typical year.

The station files behind the temperature check (TMYx) take their solar
columns from a reanalysis, so they cannot referee global horizontal, direct
normal or diffuse radiation. This script reads NREL's National Solar
Radiation Database (satellite-derived, 4 km) at each baseline file's WRF
sampling point and writes annual and seasonal totals from both, per file and
by station group.

Three references are written: the NSRDB typical year as published; the same
year after the library's ensemble step (the hour-by-hour median of four
copies moved along the calendar, as in ``compare_epw.py``), which shows how
much of a difference the median alone produces; and the NSRDB clear-sky
total, the ceiling a cloudless year would reach.

The NSRDB typical-year file is read anonymously from NREL's public bucket.
It is one HDF5 file of about 930 GB; only the pieces that hold the requested
points are downloaded (about 260 MB for the point list, then a few MB per
point). No API key is needed.

Report-only, like ``compare_epw.py``: it prints and writes differences and
does not gate pass/fail. See ``docs/weather_library_validation.md``.
"""

from __future__ import annotations

import argparse
import csv
import re
import statistics
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from pvlib.iotools import read_epw

sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling script

from compare_epw import MEDIAN_SHIFT_DAYS, SEASONS, station_group

# Typical meteorological year built from the 1998-2022 GOES record.
NSRDB_TMY_KEY = "nrel-pds-nsrdb/GOES/tmy/v4.0.0/nsrdb_tmy-2022.h5"
COMPONENTS = ("ghi", "dni", "dhi")
METRICS = (
    "ghi_annual",
    "ghi_djf",
    "ghi_mam",
    "ghi_jja",
    "ghi_son",
    "dni_annual",
    "dhi_annual",
)
# Reference name -> (row-key prefix, metrics compared against it).
REFERENCES = {
    "nsrdb": ("nsrdb_", METRICS),
    "nsrdb_median_of_four": ("nsrdb_median4_", METRICS),
    "nsrdb_clearsky": ("nsrdb_clearsky_", ("ghi_annual",)),
}
_EPW_MISSING = 9999.0
_KM_PER_DEGREE = 111.2
_MONTH = pd.date_range("2001-01-01", periods=8760, freq="h").month.to_numpy()
_SAMPLING = re.compile(r"WRF sampling location: \S+ - .*? \((-?\d+\.\d+), (-?\d+\.\d+)\)")


def sampling_point(path: str | Path) -> tuple[float, float, float]:
    """Latitude, longitude and UTC offset of the point a library file was sampled at.

    COMMENTS 1 names the WRF sampling coordinate; at re-sampled sites it
    differs from the LOCATION line, which carries the reference station.
    A file without that note is read at its LOCATION coordinate.
    """
    with open(path, encoding="utf-8", errors="replace") as handle:
        header = [handle.readline() for _ in range(8)]
    location = header[0].strip().split(",")
    lat, lon, utc_offset = float(location[6]), float(location[7]), float(location[8])
    for line in header:
        match = _SAMPLING.search(line) if line.startswith("COMMENTS 1") else None
        if match:
            lat, lon = float(match.group(1)), float(match.group(2))
    return lat, lon, utc_offset


def nearest_point(lat_lon: np.ndarray, lat: float, lon: float) -> tuple[int, float]:
    """Index of the nearest row of ``lat_lon`` (degrees) and its distance in km."""
    d_lat = lat_lon[:, 0] - lat
    d_lon = (lat_lon[:, 1] - lon) * np.cos(np.radians(lat))
    squared = d_lat**2 + d_lon**2
    index = int(np.argmin(squared))
    return index, float(np.sqrt(squared[index]) * _KM_PER_DEGREE)


def totals_kwh(hourly: dict[str, np.ndarray], utc_offset_hours: float = 0.0) -> dict[str, float]:
    """Annual and seasonal totals (kWh/m2) from 8760 hourly means in W/m2.

    ``utc_offset_hours`` moves a UTC year to local standard time first, so
    the seasons are the same hours on both sides (the hours that fall off the
    end of the typical year wrap to its start).
    """
    shift = round(utc_offset_hours)
    local = {}
    for name, values in hourly.items():
        values = np.asarray(values, dtype=float)
        if len(values) != 8760:
            raise ValueError("expected 8760 hourly values")
        local[name] = np.roll(values, shift)
    out = {
        f"{name}_annual": float(np.nansum(local[name]) / 1000.0) for name in ("ghi", "dni", "dhi")
    }
    for season, months in SEASONS.items():
        in_season = np.isin(_MONTH, months)
        out[f"ghi_{season}"] = float(np.nansum(local["ghi"][in_season]) / 1000.0)
    return out


def median_of_shifted_copies(
    values: np.ndarray, shifts: tuple[int, ...] = MEDIAN_SHIFT_DAYS
) -> np.ndarray:
    """The library's ensemble step applied to one hourly year.

    Four copies of ``values`` moved along the calendar by ``shifts`` days
    (hour of day kept, wrapping at the year end), then the median hour by
    hour. An hour stays cloudy only if most of the four copies are cloudy.
    """
    values = np.asarray(values, dtype=float)
    copies = [np.roll(values, -24 * shift) for shift in shifts]
    return np.median(np.column_stack(copies), axis=1)


def library_solar(path: str | Path) -> dict[str, float]:
    """The same totals from a library EPW (already local standard time)."""
    df, _meta = read_epw(str(path))
    hourly = {name: df[name].where(df[name] < _EPW_MISSING).to_numpy() for name in COMPONENTS}
    return totals_kwh(hourly)


def read_nsrdb(
    points: dict[str, tuple[float, float, float]], key: str = NSRDB_TMY_KEY
) -> dict[str, dict[str, float]]:
    """NSRDB totals at the grid point nearest each ``slug: (lat, lon, utc_offset)``.

    Each result also carries the same totals after the median-of-four step
    (``median4_<metric>``), the annual clear-sky global horizontal total and
    the matched point (``nsrdb_lat``, ``nsrdb_lon``, ``nsrdb_km``).
    """
    import h5py  # deferred: only this function needs the network stack
    import s3fs

    fs = s3fs.S3FileSystem(anon=True, default_block_size=8 * 1024 * 1024)
    out: dict[str, dict[str, float]] = {}
    with fs.open(key, "rb") as handle, h5py.File(handle, "r") as h5:
        meta = h5["meta"][:]
        lat_lon = np.column_stack([meta["latitude"], meta["longitude"]]).astype(float)
        for slug, (lat, lon, utc_offset) in points.items():
            index, distance_km = nearest_point(lat_lon, lat, lon)
            hourly = {name: h5[name][:, index] for name in COMPONENTS}
            row = totals_kwh(hourly, utc_offset)
            flattened = {name: median_of_shifted_copies(v) for name, v in hourly.items()}
            for metric, value in totals_kwh(flattened, utc_offset).items():
                row[f"median4_{metric}"] = value
            row["clearsky_ghi_annual"] = float(h5["clearsky_ghi"][:, index].sum() / 1000.0)
            row["nsrdb_lat"] = float(lat_lon[index, 0])
            row["nsrdb_lon"] = float(lat_lon[index, 1])
            row["nsrdb_km"] = distance_km
            out[slug] = row
            print(f"  {slug:<28} NSRDB point {distance_km:4.1f} km away", flush=True)
    return out


def summarise(rows: list[dict]) -> list[dict]:
    """Median library-to-reference ratio per station group, reference and metric."""
    kept = [r for r in rows if r["distinct"]]
    groups = sorted({r["group"] for r in kept})
    out = []
    for group in [*groups, "all"]:
        members = [r for r in kept if group in (r["group"], "all")]
        for reference, (prefix, metrics) in REFERENCES.items():
            for metric in metrics:
                library = [r[f"wrf_{metric}"] for r in members]
                other = [r[f"{prefix}{metric}"] for r in members]
                ratios = [a / b for a, b in zip(library, other, strict=True)]
                diffs = [a - b for a, b in zip(library, other, strict=True)]
                out.append(
                    {
                        "group": group,
                        "reference": reference,
                        "metric": metric,
                        "n": len(members),
                        "median_wrf": round(statistics.median(library), 1),
                        "median_reference": round(statistics.median(other), 1),
                        "median_diff": round(statistics.median(diffs), 1),
                        "median_ratio": round(statistics.median(ratios), 3),
                        "min_ratio": round(min(ratios), 3),
                        "max_ratio": round(max(ratios), 3),
                        "n_positive": sum(d > 0 for d in diffs),
                        "n_negative": sum(d < 0 for d in diffs),
                    }
                )
    return out


def compare(
    root: Path, csv_out: Path, groups_out: Path | None = None, key: str = NSRDB_TMY_KEY
) -> list[dict]:
    """Write one row per baseline file under ``root``; return the rows.

    ``distinct`` is False for a file sampled at the same point as an earlier
    one; the group summary counts each sampling point once.
    """
    paths = sorted((root / "baseline").glob("*_baseline.epw"))
    if not paths:
        raise FileNotFoundError(f"no baseline EPWs under {root / 'baseline'}")
    points = {p.name.removesuffix("_baseline.epw"): sampling_point(p) for p in paths}
    print(f"Reading NSRDB at {len(points)} sampling points ({key})")
    reference = read_nsrdb(points, key)

    rows, seen = [], set()
    for path in paths:
        slug = path.name.removesuffix("_baseline.epw")
        lat, lon, _utc_offset = points[slug]
        ref, lib = reference[slug], library_solar(path)
        row = {
            "slug": slug,
            "zone": slug[:4].upper(),
            "group": station_group(slug),
            "distinct": (lat, lon) not in seen,
            "sample_lat": lat,
            "sample_lon": lon,
            "nsrdb_lat": round(ref["nsrdb_lat"], 4),
            "nsrdb_lon": round(ref["nsrdb_lon"], 4),
            "nsrdb_km": round(ref["nsrdb_km"], 2),
        }
        seen.add((lat, lon))
        for metric in METRICS:
            row[f"wrf_{metric}"] = round(lib[metric], 1)
            row[f"nsrdb_{metric}"] = round(ref[metric], 1)
            row[f"nsrdb_median4_{metric}"] = round(ref[f"median4_{metric}"], 1)
        row["nsrdb_clearsky_ghi_annual"] = round(ref["clearsky_ghi_annual"], 1)
        rows.append(row)

    with open(csv_out, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {csv_out} ({len(rows)} files, {sum(r['distinct'] for r in rows)} points)")

    summary = summarise(rows)
    if groups_out is not None:
        with open(groups_out, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(summary[0]))
            writer.writeheader()
            writer.writerows(summary)
        print(f"Wrote {groups_out}")
    by_key = {(s["group"], s["reference"], s["metric"]): s for s in summary}
    group_names = list(dict.fromkeys(s["group"] for s in summary))
    for reference in ("nsrdb", "nsrdb_median_of_four"):
        print(f"\nLibrary / {reference}, median ratio by group (n points):")
        print(f"  {'group':<20} {'n':>3} {'GHI':>6} {'GHI Jun-Aug':>12} {'DNI':>6} {'DHI':>6}")
        for group in group_names:
            cells = [
                by_key[(group, reference, m)]["median_ratio"]
                for m in ("ghi_annual", "ghi_jja", "dni_annual", "dhi_annual")
            ]
            n = by_key[(group, reference, "ghi_annual")]["n"]
            print(
                f"  {group:<20} {n:>3} {cells[0]:>6.2f} {cells[1]:>12.2f} "
                f"{cells[2]:>6.2f} {cells[3]:>6.2f}"
            )
    clear = by_key[("all", "nsrdb_clearsky", "ghi_annual")]
    print(
        f"\nLibrary annual GHI / NSRDB clear-sky GHI: median {clear['median_ratio']:.2f} "
        f"({clear['min_ratio']:.2f} to {clear['max_ratio']:.2f})"
    )
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=Path, required=True, help="Weather library root")
    ap.add_argument("--csv", type=Path, required=True, help="Per-file output CSV")
    ap.add_argument("--groups-csv", type=Path, help="Station-group summary CSV")
    ap.add_argument("--nsrdb-key", default=NSRDB_TMY_KEY, help="Bucket path of the NSRDB file")
    args = ap.parse_args()
    compare(args.root, args.csv, args.groups_csv, args.nsrdb_key)


if __name__ == "__main__":
    main()
