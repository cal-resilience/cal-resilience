"""Validate the bundled CEC HDD/CDD fixture against climate.onebuilding.org.

For each of the 64 PEC cities in
``cal_resilience/weather_library/data/cec_hdd_cdd_ca.yaml``:

1. Snap the city's centroid (from t24_cities_ca.yaml) to the nearest
   NREL TMY3 station in our bundled catalog
   (cal_resilience/weather_library/data/tmy3_stations_ca.yaml).
2. Download two EPW files for that station from
   climate.onebuilding.org:
     - TMY3 (NREL 1976-2005 typical year)        primary reference
     - TMYx 2007-2021 (statistical typical year) cross-check
3. Parse each EPW's dry-bulb temperature column (Celsius, position 6
   on the 35-field data row), convert to Fahrenheit, compute HDD/CDD
   at base 65 F using the same arithmetic as
   ``cal_resilience.weather_library.validators.compute_hdd_cdd_f``.
4. Compare against the PEC published values and report per-city
   absolute and percent deltas. Two thresholds:
     - TMY3 |delta| > 25% on HDD or CDD            likely PDF error
     - TMYx 2007-21 |delta| > 35%                  likely PDF error
   (the wider TMYx tolerance absorbs 2007-2021 vs 1961-1990 warming).

Output: JSON report at data/notes/pec_hdd_cdd_validation_report.json
plus a human-readable summary table to stdout.

Network caching: downloaded ZIPs are cached at
``$HOME/.cache/cal-resilience/onebuilding/`` so repeated runs are
offline after the first. Delete the cache to refetch.

This script is a one-shot data-acquisition / data-quality utility,
not part of the runtime package. It is safe to re-run.
"""

from __future__ import annotations

import io
import json
import logging
import math
import re
import sys
import urllib.request
import zipfile
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # let the script find the package without installing

from cal_resilience.weather_library.cec_hdd_cdd import load_cec_hdd_cdd  # noqa: E402
from cal_resilience.weather_library.t24_cities import load_ca_t24_cities  # noqa: E402
from cal_resilience.weather_library.tmy3_catalog import (  # noqa: E402
    haversine_km,
    load_ca_tmy3_stations,
)
from cal_resilience.weather_library.validators import compute_hdd_cdd_f  # noqa: E402

log = logging.getLogger("validate_pec")
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

ONEBUILDING_INDEX_URL = (
    "https://climate.onebuilding.org/WMO_Region_4_North_and_Central_America/"
    "USA_United_States_of_America/CA_California/"
)
CACHE_DIR = Path.home() / ".cache" / "cal-resilience" / "onebuilding"
REPORT_PATH = ROOT / "data" / "notes" / "pec_hdd_cdd_validation_report.json"

# Tolerance thresholds for "likely PDF error" verdicts (percent, absolute)
TMY3_TOLERANCE = 0.25
TMYX_TOLERANCE = 0.35


# --------------------------------------------------------------------------- #
# Index fetch + cache
# --------------------------------------------------------------------------- #


def _fetch_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience-validate/0.1"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _fetch_bytes(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience-validate/0.1"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read()


def load_index() -> list[str]:
    """List every ``.zip`` file in the CA directory on onebuilding."""
    cache = CACHE_DIR / "index.html"
    if not cache.exists():
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache.write_text(_fetch_text(ONEBUILDING_INDEX_URL), encoding="utf-8")
    html = cache.read_text(encoding="utf-8")
    return sorted(set(re.findall(r'"([^"]+\.zip)"', html)))


# Some NOAA stations were renumbered between the TMY3 era (1976-2005) and
# the current TMYx era. The TMY3 catalog we bundle uses the older USAF;
# climate.onebuilding.org hosts TMYx files under the newer USAF for the
# same physical site. Map old -> new so vintage lookups still succeed.
USAF_ALIASES: dict[str, tuple[str, ...]] = {
    "724936": ("724950",),  # Concord-Buchanan Field (CZ 12 Concord + Lafayette snap)
    "724917": ("725930",),  # Salinas Municipal AP (CZ 4 Gilroy snap)
}


def find_url_for_station(index: Iterable[str], usaf: str, vintage: str) -> str | None:
    """Find a URL matching a station + vintage. ``vintage`` is one of:
    ``TMY3``, ``TMYx.2007-2021``, ``TMYx.2009-2023``, ``US.Normals.1981-2010``.

    Tries the supplied USAF first, then any aliases registered in
    ``USAF_ALIASES`` (handles station renumberings between TMY3 and TMYx eras).
    """
    for candidate in (usaf, *USAF_ALIASES.get(usaf, ())):
        pattern_token = f".{candidate}_{vintage}.zip"
        for name in index:
            if name.endswith(pattern_token):
                return ONEBUILDING_INDEX_URL + name
    return None


def download_epw_zip(url: str) -> bytes:
    """Cache-and-fetch a zip URL. Returns raw zip bytes."""
    name = url.rsplit("/", 1)[-1]
    cached = CACHE_DIR / name
    if cached.exists():
        return cached.read_bytes()
    log.info("downloading %s", name)
    data = _fetch_bytes(url)
    cached.write_bytes(data)
    return data


def extract_epw(zip_bytes: bytes) -> str:
    """Extract the single ``.epw`` member from a onebuilding ZIP."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        epws = [n for n in zf.namelist() if n.lower().endswith(".epw")]
        if not epws:
            raise ValueError(f"no .epw in zip; contents: {zf.namelist()}")
        return zf.read(epws[0]).decode("utf-8", errors="replace")


# --------------------------------------------------------------------------- #
# HDD/CDD from EPW
# --------------------------------------------------------------------------- #

EPW_HEADER_LINES = 8
EPW_HOURS = 8760
DRY_BULB_COL_INDEX = 6  # zero-indexed: year,month,day,hour,minute,uncert,dry_bulb_C,...


def hdd_cdd_from_epw(epw_text: str, *, base_f: float = 65.0) -> tuple[float, float, int]:
    """Return (HDD_f, CDD_f, days_used) from raw EPW text at base ``base_f``.

    Parses the EPW data section (lines 9..8768) for the dry-bulb
    temperature column (position 6, Celsius), converts to Fahrenheit,
    then delegates to
    :func:`cal_resilience.weather_library.validators.compute_hdd_cdd_f`
    with ``method='daily_mean'`` -- the NOAA NCDC convention the PEC /
    CEC published values use. ``days_used`` is the count of calendar
    days with at least one valid hourly observation; for any complete
    EPW it is 365.

    The validators module is the single source of truth for both
    'hourly' and 'daily_mean' HDD/CDD computation.
    """
    lines = epw_text.splitlines()
    data_rows = lines[EPW_HEADER_LINES : EPW_HEADER_LINES + EPW_HOURS]
    hourly_f: list[float] = []
    for row in data_rows:
        parts = row.split(",")
        if len(parts) < DRY_BULB_COL_INDEX + 1:
            hourly_f.append(float("nan"))
            continue
        try:
            t_c = float(parts[DRY_BULB_COL_INDEX])
        except ValueError:
            hourly_f.append(float("nan"))
            continue
        hourly_f.append(t_c * 9.0 / 5.0 + 32.0)
    df = pd.DataFrame({"Air Temperature at 2m": hourly_f})
    result = compute_hdd_cdd_f(df, base_f=base_f, method="daily_mean")
    # days_used: count of 24-hour blocks with at least one valid value.
    days_used = sum(
        1
        for d in range(len(hourly_f) // 24)
        if any(v == v for v in hourly_f[d * 24 : (d + 1) * 24])
    )
    return result.hdd_f, result.cdd_f, days_used


# --------------------------------------------------------------------------- #
# Per-city evaluation
# --------------------------------------------------------------------------- #


@dataclass
class CityValidation:
    zone_id: int
    city_name: str
    tier: str
    pec_hdd_f: float
    pec_cdd_f: float
    pec_data_quality: str
    snap_station_usaf: str
    snap_station_name: str
    snap_distance_km: float
    tmy3_hdd_f: float | None
    tmy3_cdd_f: float | None
    tmy3_hdd_pct: float | None  # (epw - pec) / pec
    tmy3_cdd_pct: float | None
    tmyx_hdd_f: float | None
    tmyx_cdd_f: float | None
    tmyx_hdd_pct: float | None
    tmyx_cdd_pct: float | None
    verdict: str  # 'ok', 'suspect_per_tmy3', 'suspect_per_tmyx', 'no_data'


def _pct(actual: float | None, expected: float) -> float | None:
    if actual is None:
        return None
    if expected == 0:
        return float("inf") if actual != 0 else 0.0
    return (actual - expected) / expected


def _verdict(
    *,
    tmy3_hdd_pct: float | None,
    tmy3_cdd_pct: float | None,
    tmyx_hdd_pct: float | None,
    tmyx_cdd_pct: float | None,
) -> str:
    if tmy3_hdd_pct is None and tmyx_hdd_pct is None:
        return "no_data"
    # TMY3 is the primary anchor; if both metrics fit, call it ok
    tmy3_hdd_bad = tmy3_hdd_pct is not None and abs(tmy3_hdd_pct) > TMY3_TOLERANCE
    tmy3_cdd_bad = tmy3_cdd_pct is not None and abs(tmy3_cdd_pct) > TMY3_TOLERANCE
    if tmy3_hdd_bad or tmy3_cdd_bad:
        return "suspect_per_tmy3"
    tmyx_hdd_bad = tmyx_hdd_pct is not None and abs(tmyx_hdd_pct) > TMYX_TOLERANCE
    tmyx_cdd_bad = tmyx_cdd_pct is not None and abs(tmyx_cdd_pct) > TMYX_TOLERANCE
    if tmyx_hdd_bad or tmyx_cdd_bad:
        return "suspect_per_tmyx"
    return "ok"


def validate_city(
    *,
    pec_entry,
    t24_pairs: dict[tuple[int, str], tuple[float, float]],
    tmy3_stations,
    index: list[str],
) -> CityValidation:
    zone_id = pec_entry.zone_id
    city = pec_entry.city_name
    lat, lon = t24_pairs[(zone_id, city)]
    nearest = min(
        tmy3_stations,
        key=lambda s: haversine_km(lat, lon, s.latitude, s.longitude),
    )
    snap_km = haversine_km(lat, lon, nearest.latitude, nearest.longitude)

    def _try(vintage: str) -> tuple[float, float] | None:
        url = find_url_for_station(index, nearest.usaf, vintage)
        if url is None:
            return None
        try:
            zip_bytes = download_epw_zip(url)
            epw_text = extract_epw(zip_bytes)
            hdd, cdd, _ = hdd_cdd_from_epw(epw_text)
            return hdd, cdd
        except Exception as e:
            log.warning("%s %s vintage=%s failed: %s", zone_id, city, vintage, e)
            return None

    tmy3 = _try("TMY3")
    tmyx = _try("TMYx.2007-2021")
    tmy3_hdd, tmy3_cdd = tmy3 if tmy3 else (None, None)
    tmyx_hdd, tmyx_cdd = tmyx if tmyx else (None, None)

    tmy3_hdd_pct = _pct(tmy3_hdd, pec_entry.hdd_f)
    tmy3_cdd_pct = _pct(tmy3_cdd, pec_entry.cdd_f)
    tmyx_hdd_pct = _pct(tmyx_hdd, pec_entry.hdd_f)
    tmyx_cdd_pct = _pct(tmyx_cdd, pec_entry.cdd_f)

    return CityValidation(
        zone_id=zone_id,
        city_name=city,
        tier=pec_entry.tier,
        pec_hdd_f=pec_entry.hdd_f,
        pec_cdd_f=pec_entry.cdd_f,
        pec_data_quality=pec_entry.data_quality,
        snap_station_usaf=nearest.usaf,
        snap_station_name=nearest.name,
        snap_distance_km=round(snap_km, 2),
        tmy3_hdd_f=None if tmy3_hdd is None else round(tmy3_hdd, 1),
        tmy3_cdd_f=None if tmy3_cdd is None else round(tmy3_cdd, 1),
        tmy3_hdd_pct=None if tmy3_hdd_pct is None else round(tmy3_hdd_pct, 4),
        tmy3_cdd_pct=None if tmy3_cdd_pct is None else round(tmy3_cdd_pct, 4),
        tmyx_hdd_f=None if tmyx_hdd is None else round(tmyx_hdd, 1),
        tmyx_cdd_f=None if tmyx_cdd is None else round(tmyx_cdd, 1),
        tmyx_hdd_pct=None if tmyx_hdd_pct is None else round(tmyx_hdd_pct, 4),
        tmyx_cdd_pct=None if tmyx_cdd_pct is None else round(tmyx_cdd_pct, 4),
        verdict=_verdict(
            tmy3_hdd_pct=tmy3_hdd_pct,
            tmy3_cdd_pct=tmy3_cdd_pct,
            tmyx_hdd_pct=tmyx_hdd_pct,
            tmyx_cdd_pct=tmyx_cdd_pct,
        ),
    )


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #


def _fmt_pct(p: float | None) -> str:
    if p is None:
        return "  -  "
    if math.isinf(p):
        return " inf "
    return f"{p * 100:+5.0f}%"


def print_table(results: list[CityValidation]) -> None:
    print()
    print(
        f"{'CZ':>3} {'City':<22} {'tier':<10} {'PEC HDD':>7} {'PEC CDD':>7} "
        f"{'snap_km':>8} {'TMY3_dH':>7} {'TMY3_dC':>7} "
        f"{'TMYx_dH':>7} {'TMYx_dC':>7} verdict"
    )
    print("-" * 130)
    for r in results:
        print(
            f"{r.zone_id:>3} {r.city_name:<22} {r.tier:<10} "
            f"{r.pec_hdd_f:>7.0f} {r.pec_cdd_f:>7.0f} "
            f"{r.snap_distance_km:>8.2f} "
            f"{_fmt_pct(r.tmy3_hdd_pct):>7} {_fmt_pct(r.tmy3_cdd_pct):>7} "
            f"{_fmt_pct(r.tmyx_hdd_pct):>7} {_fmt_pct(r.tmyx_cdd_pct):>7} "
            f"{r.verdict}"
        )
    print()


def summarize(results: list[CityValidation]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for r in results:
        counts[r.verdict] = counts.get(r.verdict, 0) + 1
    return counts


def main() -> int:
    log.info("loading PEC fixture")
    pec = load_cec_hdd_cdd()
    log.info("loaded %d PEC entries", len(pec))

    log.info("loading t24_cities centroid manifest")
    t24_pairs = {(c.zone_id, c.city_name): (c.latitude, c.longitude) for c in load_ca_t24_cities()}

    log.info("loading TMY3 station catalog")
    tmy3_stations = load_ca_tmy3_stations()
    log.info("loaded %d TMY3 stations", len(tmy3_stations))

    log.info("loading onebuilding index")
    index = load_index()
    log.info("indexed %d zip entries", len(index))

    results: list[CityValidation] = []
    for entry in pec:
        results.append(
            validate_city(
                pec_entry=entry,
                t24_pairs=t24_pairs,
                tmy3_stations=tmy3_stations,
                index=index,
            )
        )

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(
        json.dumps(
            {
                "source_url_base": ONEBUILDING_INDEX_URL,
                "tmy3_tolerance": TMY3_TOLERANCE,
                "tmyx_tolerance": TMYX_TOLERANCE,
                "summary": summarize(results),
                "results": [asdict(r) for r in results],
            },
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
    log.info("wrote %s", REPORT_PATH.relative_to(ROOT))

    print_table(results)
    print("summary:", summarize(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
