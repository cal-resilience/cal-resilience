"""Unit tests for scripts/compare_epw.py: the --batch elevation covariate
(metric #8) and the field check (wind, humidity, daily temperature range).

Imports the script as a module and stubs ``epw_metrics``, ``field_metrics``
or ``read_epw`` so no real EPW parsing (pvlib) or files are needed.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import pathlib
import sys

import pytest

SCRIPT_PATH = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "compare_epw.py"


@pytest.fixture(scope="module")
def compare_mod():
    spec = importlib.util.spec_from_file_location("compare_epw", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    # Register before exec so @dataclass field resolution can find the module.
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    except ImportError:  # pvlib is an optional extra; skip if unavailable
        pytest.skip("compare_epw dependencies (pvlib) not installed")
    return mod


def _metrics(mod, *, mean: float, elev: float | None):
    return mod.EpwMetrics(
        label="x",
        annual_mean_c=mean,
        monthly_mean_c=[0.0] * 12,
        hdd65_f=100.0,
        cdd65_f=200.0,
        p01_c=0.0,
        p50_c=0.0,
        p99_c=0.0,
        diurnal_range_c=5.0,
        elevation_m=elev,
    )


def _setup(tmp_path, manifest: dict[str, str]):
    root = tmp_path / "lib"
    (root / "baseline").mkdir(parents=True)
    tmyx = tmp_path / "tmyx"
    tmyx.mkdir()
    for slug, ref_name in manifest.items():
        (root / "baseline" / f"{slug}_baseline.epw").write_text("stub")
        (tmyx / ref_name).write_text("stub")
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps(manifest))
    return root, tmyx, mpath


def test_batch_emits_elevation_delta_covariate(compare_mod, tmp_path, monkeypatch) -> None:
    root, tmyx, mpath = _setup(tmp_path, {"cz16_bishop": "BISHOP.epw"})

    def fake_metrics(path, label=None):
        # baseline EPW carries the station elevation 1250; TMYx obs 1263.
        if "baseline" in str(path):
            return _metrics(compare_mod, mean=16.07, elev=1250.0)
        return _metrics(compare_mod, mean=11.10, elev=1263.0)

    monkeypatch.setattr(compare_mod, "epw_metrics", fake_metrics)
    csv_out = tmp_path / "out.csv"
    compare_mod.batch_reference(root, mpath, tmyx, csv_out)

    rows = list(csv.DictReader(csv_out.open()))
    assert len(rows) == 1
    row = rows[0]
    # metric #8 columns present and correct
    assert row["wrf_elev_m"] == "1250.0"
    assert row["tmyx_elev_m"] == "1263.0"
    assert row["d_elev_m"] == "-13.0"
    # temperature delta still there
    assert row["d_mean_c"] == "4.97"


def test_batch_handles_missing_elevation_gracefully(compare_mod, tmp_path, monkeypatch) -> None:
    root, tmyx, mpath = _setup(tmp_path, {"cz12_sacramento": "SAC.epw"})

    def fake_metrics(path, label=None):
        # No header altitude available (elev None) -> d_elev must be blank/None.
        return _metrics(compare_mod, mean=17.0, elev=None)

    monkeypatch.setattr(compare_mod, "epw_metrics", fake_metrics)
    csv_out = tmp_path / "out.csv"
    compare_mod.batch_reference(root, mpath, tmyx, csv_out)

    row = next(iter(csv.DictReader(csv_out.open())))
    assert row["d_elev_m"] == ""  # None serialises to empty CSV cell


def test_batch_skips_sites_without_reference(compare_mod, tmp_path, monkeypatch, capsys) -> None:
    # Manifest references a TMYx file that does not exist -> skipped, not crashed.
    root = tmp_path / "lib"
    (root / "baseline").mkdir(parents=True)
    tmyx = tmp_path / "tmyx"
    tmyx.mkdir()
    (root / "baseline" / "cz16_hetch_hetchy_baseline.epw").write_text("stub")
    (root / "baseline" / "cz16_bishop_baseline.epw").write_text("stub")
    (tmyx / "BISHOP.epw").write_text("stub")
    mpath = tmp_path / "m.json"
    mpath.write_text(json.dumps({"cz16_hetch_hetchy": "MISSING.epw", "cz16_bishop": "BISHOP.epw"}))

    monkeypatch.setattr(
        compare_mod,
        "epw_metrics",
        lambda p, label=None: _metrics(compare_mod, mean=15.0, elev=1000.0),
    )
    csv_out = tmp_path / "out.csv"
    compare_mod.batch_reference(root, mpath, tmyx, csv_out)

    rows = list(csv.DictReader(csv_out.open()))
    assert [r["slug"] for r in rows] == ["cz16_bishop"]  # hetch_hetchy skipped
    assert "skip cz16_hetch_hetchy" in capsys.readouterr().out


# ── Field check (wind, humidity, daily temperature range) ───────────────


def _hourly_frame():
    """A synthetic EPW table as ``read_epw`` returns it, one non-leap year."""
    import pandas as pd

    idx = pd.date_range("2001-01-01 00:00", periods=8760, freq="h")
    hour = idx.hour + 1  # EPW hour 1-24: the hour ending at that clock time
    temp = 20.0 + 5.0 * (hour == 15) - 5.0 * (hour == 5)
    return pd.DataFrame(
        {
            "hour": hour,
            "temp_air": temp,
            "temp_dew": idx.month.astype(float),
            "relative_humidity": 50.0,
            "wind_speed": 3.0,
            "ghi": 500.0 * ((hour >= 9) & (hour <= 16)),
        },
        index=idx,
    )


def test_station_group_follows_the_climate_zone(compare_mod) -> None:
    assert compare_mod.station_group("cz03_oakland") == "coastal"
    assert compare_mod.station_group("cz02_napa") == "north_coast_valleys"
    assert compare_mod.station_group("cz13_fresno") == "central_valley"
    assert compare_mod.station_group("cz16_bishop") == "mountain"
    with pytest.raises(ValueError, match="no station group"):
        compare_mod.station_group("cz99_nowhere")


def test_field_metrics_on_a_known_year(compare_mod, monkeypatch) -> None:
    df = _hourly_frame()
    df.iloc[:876, df.columns.get_loc("wind_speed")] = 0.0  # 10 % calm
    df.iloc[100:200, df.columns.get_loc("relative_humidity")] = 999.0  # missing code
    monkeypatch.setattr(compare_mod, "read_epw", lambda path: (df.copy(), {}))

    m = compare_mod.field_metrics("any.epw")

    assert m["ws_share_calm"] == pytest.approx(0.1)
    assert m["ws_share_lt2"] == pytest.approx(0.1)
    assert m["ws_p99"] == pytest.approx(3.0)
    assert m["ws_mean"] == pytest.approx(2.7)
    assert m["ws_jja"] == pytest.approx(3.0)
    # The missing code is not averaged in.
    assert m["rh_mean"] == pytest.approx(50.0)
    assert m["rh_m01"] == pytest.approx(50.0)
    # Dew point equals the month number.
    assert m["td_m07"] == pytest.approx(7.0)
    assert m["td_jjas"] == pytest.approx((6 * 30 + 7 * 31 + 8 * 31 + 9 * 30) / 122)
    assert m["td_jjas_15h"] == pytest.approx(m["td_jjas"])
    # 25 at hour 15, 15 at hour 5, 20 otherwise, every day.
    assert m["dtr_mean"] == pytest.approx(10.0)
    assert m["dtr_m02"] == pytest.approx(10.0)
    assert m["tmax_jja"] == pytest.approx(25.0)
    assert m["tmin_djf"] == pytest.approx(15.0)
    assert m["tdb_jjas_15h"] == pytest.approx(25.0)
    assert m["tdb_jjas_05h"] == pytest.approx(15.0)
    assert m["tdb_djf"] == pytest.approx(20.0)
    # A field that only repeats its daily cycle has no weather in it.
    assert m["tdb_sd_weather"] == pytest.approx(0.0, abs=1e-9)
    # 8 hours a day at 500 W/m2 is 4 kWh/m2 a day.
    assert m["ghi_annual"] == pytest.approx(4.0 * 365)
    assert m["ghi_jja"] == pytest.approx(4.0 * 92)
    assert m["ws_sd_weather"] > 0.0


def test_median_of_shifted_copies_removes_a_single_event(compare_mod) -> None:
    df = _hourly_frame()
    day = slice(24 * 100, 24 * 101)
    df.iloc[day, df.columns.get_loc("wind_speed")] = 12.0  # one windy day
    df.iloc[day, df.columns.get_loc("temp_air")] += 8.0  # one hot day

    out = compare_mod.median_of_shifted_copies(df)

    assert out["wind_speed"].max() == pytest.approx(3.0)
    # The daily cycle is kept (hour of day is not moved); the hot day is gone.
    assert out["temp_air"].max() == pytest.approx(25.0)
    assert out["temp_air"].min() == pytest.approx(15.0)
    assert (out.index == df.index).all()
    assert (out["hour"] == df["hour"]).all()


def test_median_of_shifted_copies_keeps_a_seasonal_trend(compare_mod) -> None:
    import numpy as np

    df = _hourly_frame()
    day_of_year = np.repeat(np.arange(365.0), 24)
    df["temp_air"] = day_of_year

    out = compare_mod.median_of_shifted_copies(df)

    # Offsets are symmetric about zero, so a straight line is unchanged
    # away from the year-end wrap.
    inside = slice(24 * 20, 24 * 340)
    assert np.allclose(out["temp_air"].to_numpy()[inside], day_of_year[inside])


def test_median_of_shifted_copies_needs_a_whole_year(compare_mod) -> None:
    with pytest.raises(ValueError, match="8760"):
        compare_mod.median_of_shifted_copies(_hourly_frame().iloc[:-24])


def _pair(group: str, metric: str, wrf: float, tmyx: float, tmyx4: float) -> dict:
    return {
        "group": group,
        "metric": metric,
        "wrf": wrf,
        "tmyx": tmyx,
        "diff": round(wrf - tmyx, 3),
        "tmyx_median4": tmyx4,
        "diff_median4": round(wrf - tmyx4, 3),
    }


def test_summarise_fields_counts_signs_per_group_and_overall(compare_mod) -> None:
    pairs = [
        _pair("coastal", "ws_p99", 6.0, 9.0, 7.0),
        _pair("coastal", "ws_p99", 7.0, 8.0, 7.0),  # zero against the median reference
        _pair("coastal", "ws_p99", 9.0, 8.0, 6.0),
        _pair("desert", "ws_p99", 5.0, 10.0, 6.0),
        _pair("desert", "rh_mean", 30.0, float("nan"), 28.0),  # dropped: no station value
        _pair("desert", "rh_mean", 30.0, 35.0, 34.0),
    ]

    rows = {(r["group"], r["metric"]): r for r in compare_mod.summarise_fields(pairs)}

    coastal = rows[("coastal", "ws_p99")]
    assert coastal["n"] == 3
    assert coastal["median_diff"] == -1.0
    assert (coastal["min_diff"], coastal["max_diff"]) == (-3.0, 1.0)
    assert (coastal["n_positive"], coastal["n_negative"]) == (1, 2)
    assert coastal["median_diff_median4"] == 0.0
    assert (coastal["n_positive_median4"], coastal["n_negative_median4"]) == (1, 1)
    assert coastal["median_ratio"] == pytest.approx(0.875)

    overall = rows[("all", "ws_p99")]
    assert overall["n"] == 4
    assert (overall["n_positive"], overall["n_negative"]) == (1, 3)

    humidity = rows[("desert", "rh_mean")]
    assert humidity["n"] == 1
    assert humidity["median_diff"] == -5.0
    # A ratio is reported for spreads and tails only.
    assert humidity["median_ratio"] is None
    # Groups come out in STATION_GROUPS order, "all" last.
    assert [r["group"] for r in compare_mod.summarise_fields(pairs)][-1] == "all"


def test_batch_fields_writes_tidy_rows_and_drops_repeated_pairs(
    compare_mod, tmp_path, monkeypatch, capsys
) -> None:
    manifest = {
        "cz03_oakland": "OAK.epw",
        "cz03_alameda": "OAK.epw",  # same sampling point and station as Oakland
        "cz13_fresno": "FAT.epw",
        "cz16_truckee": "MISSING.epw",
    }
    root, tmyx, mpath = _setup(tmp_path, manifest)
    (tmyx / "MISSING.epw").unlink()

    def fake_field_metrics(path, median_of_four=False):
        name = pathlib.Path(path).name
        if "baseline" in name:
            wind = 2.0 if "fresno" in name else 3.0
            return {"ws_mean": wind, "rh_mean": 60.0}
        return {"ws_mean": 3.5 if median_of_four else 4.0, "rh_mean": 55.0}

    monkeypatch.setattr(compare_mod, "field_metrics", fake_field_metrics)
    fields_csv, groups_csv = tmp_path / "fields.csv", tmp_path / "groups.csv"
    compare_mod.batch_fields(root, mpath, tmyx, fields_csv, groups_csv)

    rows = list(csv.DictReader(fields_csv.open()))
    assert len(rows) == 6  # three locations with a station, two metrics each
    assert "skip cz16_truckee: missing reference" in capsys.readouterr().out
    oakland = next(r for r in rows if r["slug"] == "cz03_oakland" and r["metric"] == "ws_mean")
    assert oakland["zone"] == "CZ03"
    assert oakland["group"] == "coastal"
    assert oakland["station"] == "OAK"
    assert (oakland["wrf"], oakland["tmyx"], oakland["diff"]) == ("3.0", "4.0", "-1.0")
    assert (oakland["tmyx_median4"], oakland["diff_median4"]) == ("3.5", "-0.5")
    assert {r["slug"]: r["distinct"] for r in rows} == {
        "cz03_oakland": "True",
        "cz03_alameda": "False",
        "cz13_fresno": "True",
    }

    groups = {(r["group"], r["metric"]): r for r in csv.DictReader(groups_csv.open())}
    # The repeated Oakland pair is counted once.
    assert groups[("coastal", "ws_mean")]["n"] == "1"
    assert groups[("all", "ws_mean")]["n"] == "2"
    assert groups[("all", "ws_mean")]["n_negative"] == "2"
    assert groups[("all", "rh_mean")]["n_positive"] == "2"


@pytest.mark.parametrize(
    "argv",
    [
        ["--groups-csv", "g.csv"],
        ["--fields-csv", "f.csv"],
    ],
)
def test_field_check_options_need_their_parent_option(compare_mod, monkeypatch, argv) -> None:
    monkeypatch.setattr(sys, "argv", ["compare_epw.py", *argv])
    with pytest.raises(SystemExit) as exc:
        compare_mod.main()
    assert exc.value.code == 2
