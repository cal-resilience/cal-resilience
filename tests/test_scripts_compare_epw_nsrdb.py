"""Unit tests for scripts/compare_epw_nsrdb.py: the solar comparison against
the NSRDB typical year.

Imports the script as a module and stubs ``read_nsrdb`` and ``library_solar``,
so nothing is downloaded and no real EPW is parsed.
"""

from __future__ import annotations

import csv
import importlib.util
import pathlib
import sys

import numpy as np
import pytest

SCRIPT_PATH = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "compare_epw_nsrdb.py"


@pytest.fixture(scope="module")
def solar_mod():
    spec = importlib.util.spec_from_file_location("compare_epw_nsrdb", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    except ImportError:  # pvlib is an optional extra; skip if unavailable
        pytest.skip("compare_epw_nsrdb dependencies (pvlib) not installed")
    return mod


def _epw(path: pathlib.Path, location: str, comment: str) -> pathlib.Path:
    path.write_text(
        f"LOCATION,{location}\nDESIGN CONDITIONS,0\nTYPICAL/EXTREME PERIODS,0\n"
        "GROUND TEMPERATURES,0\nHOLIDAYS/DAYLIGHT SAVINGS,No,0,0,0\n"
        f"COMMENTS 1,{comment}\nCOMMENTS 2,x\nDATA PERIODS,1,1,Data,Sunday,1/ 1,12/31\n",
        encoding="utf-8",
    )
    return path


def test_sampling_point_prefers_the_coordinate_in_comments(solar_mod, tmp_path) -> None:
    moved = _epw(
        tmp_path / "a.epw",
        "SIERRA CITY (T24 CZ 16),CA,USA,Cal Resilience,CALRES_BLU,39.3000,-120.7170,-8.0,1609.0",
        "Source: x. WRF sampling location: cz16_sierra_city - Sierra City "
        "(39.5657, -120.6355), elev 1275.4 m. WRF was sampled at this town coordinate",
    )
    plain = _epw(
        tmp_path / "b.epw",
        "OAKLAND (T24 CZ 3),CA,USA,Cal Resilience,CALRES_OAK,37.7170,-122.2170,-8.0,2.0",
        "no sampling note",
    )

    assert solar_mod.sampling_point(moved) == (39.5657, -120.6355, -8.0)
    assert solar_mod.sampling_point(plain) == (37.717, -122.217, -8.0)


def test_nearest_point_allows_for_longitude_narrowing(solar_mod) -> None:
    grid = np.array([[38.00, -121.06], [38.05, -121.00], [45.0, -100.0]])

    index, km = solar_mod.nearest_point(grid, 38.0, -121.0)

    # 0.06 degrees of longitude at 38 N (5.3 km) is closer than 0.05 of latitude (5.6 km).
    assert index == 0
    assert km == pytest.approx(0.06 * np.cos(np.radians(38.0)) * 111.2)


def test_totals_move_a_utc_year_to_local_time(solar_mod) -> None:
    # One hour of sun on 1 July 03:00 UTC, which is 30 June 19:00 at UTC-8.
    ghi = np.zeros(8760)
    ghi[181 * 24 + 3] = 1000.0
    hourly = {"ghi": ghi, "dni": ghi * 2, "dhi": ghi / 2}

    utc = solar_mod.totals_kwh(hourly)
    local = solar_mod.totals_kwh(hourly, utc_offset_hours=-8.0)

    assert utc["ghi_jja"] == pytest.approx(1.0)
    assert utc["ghi_annual"] == local["ghi_annual"] == pytest.approx(1.0)
    assert (utc["dni_annual"], utc["dhi_annual"]) == pytest.approx((2.0, 0.5))
    # 30 June 19:00 is a June hour, and June to August is one season.
    ghi[:] = 0.0
    ghi[151 * 24 + 3] = 1000.0  # 1 June 03:00 UTC is 31 May 19:00 local
    assert solar_mod.totals_kwh(hourly)["ghi_jja"] == pytest.approx(1.0)
    shifted = solar_mod.totals_kwh(hourly, utc_offset_hours=-8.0)
    assert (shifted["ghi_jja"], shifted["ghi_mam"]) == pytest.approx((0.0, 1.0))


def test_median_of_shifted_copies_keeps_what_most_copies_share(solar_mod) -> None:
    # A clear year (500 W/m2 at every noon) with one overcast day.
    ghi = np.zeros(8760)
    ghi[12::24] = 500.0
    ghi[100 * 24 + 12] = 50.0

    flattened = solar_mod.median_of_shifted_copies(ghi, shifts=(-11, -4, 4, 11))

    # Each copy puts the overcast day on a different date, so three of four
    # are clear at every noon and the cloud is gone.
    assert flattened[12::24].min() == 500.0
    assert flattened.sum() > ghi.sum()
    # Something all four copies share is kept: the night stays dark.
    assert flattened[0::24].max() == 0.0


def test_totals_need_a_whole_year(solar_mod) -> None:
    short = {name: np.zeros(8759) for name in ("ghi", "dni", "dhi")}
    with pytest.raises(ValueError, match="8760"):
        solar_mod.totals_kwh(short)


def test_compare_writes_one_row_per_file_and_counts_a_point_once(
    solar_mod, tmp_path, monkeypatch, capsys
) -> None:
    baseline = tmp_path / "lib" / "baseline"
    baseline.mkdir(parents=True)
    oakland = "OAKLAND,CA,USA,Cal Resilience,CALRES_OAK,37.7170,-122.2170,-8.0,2.0"
    _epw(baseline / "cz03_oakland_baseline.epw", oakland, "x")
    _epw(baseline / "cz03_alameda_baseline.epw", oakland, "x")  # same sampling point
    _epw(
        baseline / "cz13_fresno_baseline.epw",
        "FRESNO,CA,USA,Cal Resilience,CALRES_FAT,36.7800,-119.7190,-8.0,100.0",
        "x",
    )

    def totals(ghi: float) -> dict[str, float]:
        seasons = {f"ghi_{s}": ghi / 4 for s in ("djf", "mam", "jja", "son")}
        return {"ghi_annual": ghi, "dni_annual": ghi * 1.2, "dhi_annual": ghi * 0.2, **seasons}

    def fake_read_nsrdb(points, key):
        assert points["cz13_fresno"] == (36.78, -119.719, -8.0)
        return {
            slug: {
                **totals(2000.0),
                **{f"median4_{k}": v for k, v in totals(2100.0).items()},
                "clearsky_ghi_annual": 2200.0,
                "nsrdb_lat": lat,
                "nsrdb_lon": lon,
                "nsrdb_km": 1.5,
            }
            for slug, (lat, lon, _offset) in points.items()
        }

    monkeypatch.setattr(solar_mod, "read_nsrdb", fake_read_nsrdb)
    monkeypatch.setattr(
        solar_mod,
        "library_solar",
        lambda path: totals(1900.0 if "fresno" in pathlib.Path(path).name else 2200.0),
    )
    out, groups_out = tmp_path / "solar.csv", tmp_path / "solar_groups.csv"
    solar_mod.compare(tmp_path / "lib", out, groups_out)

    rows = {r["slug"]: r for r in csv.DictReader(out.open())}
    assert set(rows) == {"cz03_oakland", "cz03_alameda", "cz13_fresno"}
    assert rows["cz03_oakland"]["group"] == "coastal"
    assert rows["cz03_oakland"]["zone"] == "CZ03"
    assert (rows["cz03_oakland"]["wrf_ghi_annual"], rows["cz03_oakland"]["nsrdb_ghi_annual"]) == (
        "2200.0",
        "2000.0",
    )
    assert rows["cz03_oakland"]["nsrdb_median4_ghi_annual"] == "2100.0"
    assert rows["cz03_oakland"]["nsrdb_clearsky_ghi_annual"] == "2200.0"
    assert {slug: r["distinct"] for slug, r in rows.items()} == {
        "cz03_alameda": "True",  # first in file order
        "cz03_oakland": "False",
        "cz13_fresno": "True",
    }

    groups = {
        (r["group"], r["reference"], r["metric"]): r for r in csv.DictReader(groups_out.open())
    }
    assert groups[("coastal", "nsrdb", "ghi_annual")]["n"] == "1"
    assert groups[("coastal", "nsrdb", "ghi_annual")]["median_ratio"] == "1.1"
    assert groups[("central_valley", "nsrdb", "ghi_annual")]["median_ratio"] == "0.95"
    overall = groups[("all", "nsrdb", "ghi_annual")]
    assert (overall["n"], overall["n_positive"], overall["n_negative"]) == ("2", "1", "1")
    assert (overall["min_ratio"], overall["max_ratio"]) == ("0.95", "1.1")
    # The other two references: the year after the median step, and the clear-sky ceiling.
    assert groups[("coastal", "nsrdb_median_of_four", "ghi_annual")]["median_ratio"] == "1.048"
    assert groups[("coastal", "nsrdb_clearsky", "ghi_annual")]["median_ratio"] == "1.0"
    assert ("coastal", "nsrdb_clearsky", "dni_annual") not in groups
    printed = capsys.readouterr().out
    assert "Library / nsrdb," in printed
    assert "Library / nsrdb_median_of_four," in printed
    assert "clear-sky GHI: median 0.93 (0.86 to 1.00)" in printed


def test_compare_needs_baseline_files(solar_mod, tmp_path) -> None:
    with pytest.raises(FileNotFoundError, match="no baseline EPWs"):
        solar_mod.compare(tmp_path, tmp_path / "out.csv")
