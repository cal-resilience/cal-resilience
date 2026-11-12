"""EPW hours on the non-leap calendar in local standard time (weather-library
v0.1.0/v0.1.1 erratum: daylight saving, 29 February, positional alignment)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from cal_resilience.weather_library import tmy
from cal_resilience.weather_library.tmy import TMYGenerator, align_to_calendar


def _member(times: pd.DatetimeIndex, offset: float = 0.0) -> pd.DataFrame:
    hours = np.arange(len(times), dtype=float)
    return pd.DataFrame(
        {
            "time": times.strftime("%Y-%m-%d %H:%M"),
            "Air Temperature at 2m": hours + offset,
            "simulation": "s",
        }
    )


def _year(year: int) -> pd.DatetimeIndex:
    return pd.date_range(f"{year}-01-01 00:00", f"{year}-12-31 23:00", freq="h")


def test_feb_29_is_dropped_and_the_year_is_8760_hours() -> None:
    out, filled = align_to_calendar(_member(_year(2004)))
    assert len(out) == 8760 and filled == 0
    assert not out.time.str.contains("-02-29").any()
    assert out.time.iloc[-1] == "2004-12-31 23:00"


def test_a_leap_day_dropped_in_utc_moves_back_not_filled() -> None:
    """climakitae drops 29 Feb in UTC, then shifts to local time: 28 Feb
    16-23 h local is absent and 29 Feb 16-23 h (1 Mar 00-07 UTC) remains."""
    utc = pd.date_range("2004-01-01 08:00", "2005-01-01 07:00", freq="h")
    utc = utc[~((utc.month == 2) & (utc.day == 29))]
    member = _member(utc - pd.Timedelta(hours=8))
    out, filled = align_to_calendar(member)
    assert filled == 0 and len(out) == 8760
    evening = out.time.tolist().index("2004-02-28 16:00")
    march_1_utc = member.time.tolist().index("2004-02-29 16:00")
    assert (
        out["Air Temperature at 2m"].iloc[evening]
        == member["Air Temperature at 2m"].iloc[march_1_utc]
    )


def test_a_dst_gap_is_filled_and_reported() -> None:
    t = _year(2001)
    t = t[t != pd.Timestamp("2001-04-01 02:00")]  # the spring-forward hour
    out, filled = align_to_calendar(_member(t))
    assert filled == 1 and len(out) == 8760
    gap = out.time.tolist().index("2001-04-01 02:00")
    temps = out["Air Temperature at 2m"]
    assert temps[gap] == pytest.approx((temps[gap - 1] + temps[gap + 1]) / 2)


def test_a_repeated_hour_keeps_the_first() -> None:
    t = _year(2001)
    t = t.append(pd.DatetimeIndex([pd.Timestamp("2001-11-04 01:00")])).sort_values()
    out, filled = align_to_calendar(_member(t))
    assert len(out) == 8760 and filled == 0


def test_too_many_absent_hours_are_refused() -> None:
    t = _year(2001)[48:]
    with pytest.raises(ValueError, match="lacks 48"):
        align_to_calendar(_member(t), label="m")


def test_members_are_matched_by_date_not_position() -> None:
    # Member b carries 29 February (24 extra rows early in the year). Matched
    # by position, every later hour would pair b's day d with a's day d+1.
    a = _member(_year(2001))
    b = _member(_year(2004))
    b["Air Temperature at 2m"] = np.where(
        pd.to_datetime(b.time).dt.month == 2, -100.0, 50.0
    )  # February cold, the rest warm
    a["Air Temperature at 2m"] = np.where(pd.to_datetime(a.time).dt.month == 2, -100.0, 50.0)
    agg = TMYGenerator._aggregate({"a": a, "b": b}, method="median")
    march_1 = agg.time.tolist().index("2001-03-01 00:00")
    assert agg["Air Temperature at 2m"].iloc[march_1] == 50.0
    assert len(agg) == 8760


def test_standard_time_has_no_daylight_saving() -> None:
    utc = pd.date_range("2001-03-01", "2001-11-30 23:00", freq="h")
    da = xr.DataArray(
        np.zeros(len(utc)), coords={"time": utc, "lat": 36.3, "lon": -119.4}, dims="time"
    )
    out = tmy.to_standard_time(da)
    local = pd.DatetimeIndex(out.time.values)
    assert (local == utc - pd.Timedelta(hours=8)).all()
    assert not local.duplicated().any()
    assert (np.diff(local.asi8) == 3600 * 10**9).all()


def test_the_structural_validator_catches_the_v011_defects(tmp_path) -> None:
    from cal_resilience.weather_library.validators import validate_epw_structure

    head = [
        "LOCATION,X,CA,USA,s,1,36.3,-119.4,-8.0,89.0",
        "DESIGN CONDITIONS,0",
        "TYPICAL/EXTREME PERIODS,0",
        "GROUND TEMPERATURES,0",
        "HOLIDAYS/DAYLIGHT SAVINGS,No,0,0,0",
        "COMMENTS 1,x",
        "COMMENTS 2,x",
    ]
    rest = ",".join(["0"] * 30)

    def write(name, data_periods, times):
        rows = [f"{t.year},{t.month},{t.day},{t.hour + 1},0,{rest}" for t in times]
        p = tmp_path / name
        p.write_text("\n".join([*head, data_periods, *rows]) + "\n")
        return validate_epw_structure(p)

    good = write("good.epw", "DATA PERIODS,1,1,Data,Sunday,1/ 1,12/31", _year(2001))
    assert good.ok, good.issues
    blank = write("blank.epw", "DATA PERIODS,1,1,Data,,1/ 1,12/31", _year(2001))
    assert any("start day of week" in i for i in blank.issues)
    leap = write("leap.epw", "DATA PERIODS,1,1,Data,Sunday,1/ 1,12/31", _year(2004)[:8760])
    assert any("29 February" in i for i in leap.issues)
    t = _year(2001)
    gap = t[t != pd.Timestamp("2001-04-01 02:00")].append(
        pd.DatetimeIndex([pd.Timestamp("2001-12-31 23:00")])
    )
    dst = write("dst.epw", "DATA PERIODS,1,1,Data,Sunday,1/ 1,12/31", gap)
    assert any("contiguous" in i for i in dst.issues)


def _fake_tmy_module(monkeypatch, **attrs):
    import types

    import climakitae.explore.typical_meteorological_year as real

    fake = types.ModuleType(real.__name__)
    for name, value in attrs.items():
        setattr(fake, name, value)
    monkeypatch.setitem(__import__("sys").modules, real.__name__, fake)
    monkeypatch.setattr(
        __import__("climakitae.explore").explore, "typical_meteorological_year", fake
    )
    monkeypatch.setattr(tmy, "_CLIMAKITAE_STANDARD_TIME_PATCHED", False)
    return fake


def test_the_dst_conversion_is_rebound_where_climakitae_imports_it(monkeypatch) -> None:
    """climakitae 1.5.x: the named-time-zone conversion is replaced."""
    fake = _fake_tmy_module(monkeypatch, convert_to_local_time=lambda d, **k: d)
    tmy._ensure_climakitae_standard_time_patch()
    assert fake.convert_to_local_time is tmy.to_standard_time


def test_a_build_already_on_standard_time_needs_no_patch(monkeypatch) -> None:
    """climakitae 1.6: TMY applies the fixed January offset itself."""

    class TMY:
        def _get_utc_offset_hours(self):
            return -8

    fake = _fake_tmy_module(monkeypatch, TMY=TMY)
    tmy._ensure_climakitae_standard_time_patch()
    assert not hasattr(fake, "convert_to_local_time")


def test_a_build_with_neither_conversion_is_refused(monkeypatch) -> None:
    class TMY:
        pass

    _fake_tmy_module(monkeypatch, TMY=TMY)
    with pytest.raises(RuntimeError, match="local time"):
        tmy._ensure_climakitae_standard_time_patch()


def test_ensemble_wind_direction_is_a_vector_not_a_median_of_angles() -> None:
    def member(direction):
        return pd.DataFrame({"Wind direction at 10m": [direction], "Wind speed at 10m": [3.0]})

    members = {"a": member(350.0), "b": member(10.0)}
    (median,) = tmy._vector_wind_direction(members, "median")
    assert min(median, 360 - median) < 1e-6  # north, not 180
    agg = TMYGenerator._aggregate(members, method="median")
    assert (
        min(agg["Wind direction at 10m"].iloc[0], 360 - agg["Wind direction at 10m"].iloc[0]) < 1e-6
    )


def test_winds_must_reach_the_tmy_earth_relative_and_rotated_once(monkeypatch) -> None:
    import types

    import climakitae.core.data_load as real_load

    def run(load_attrs, rows):
        fake_load = types.ModuleType(real_load.__name__)
        for k, val in load_attrs.items():
            setattr(fake_load, k, val)
        monkeypatch.setitem(__import__("sys").modules, real_load.__name__, fake_load)
        monkeypatch.setattr(__import__("climakitae.core").core, "data_load", fake_load)
        monkeypatch.setattr(tmy, "_wrf_wind_store_paths", lambda: tuple(rows))
        monkeypatch.setattr(tmy, "_CLIMAKITAE_WINDS_CHECKED", False)
        tmy._ensure_climakitae_earth_relative_winds()

    def store(src, var, earth=True):
        return (
            src,
            var,
            f"s3://cadcat/wrf/ucla/{src.lower()}/historical/1hr/{var}{'_earth' if earth else ''}/d03/",
        )

    sources = [sim.split("_")[1] for sim in tmy.DEFAULT_WRF_SIMULATIONS]
    earth = [store(s, v) for s in sources for v in ("u10", "v10")]
    run({}, [*earth, store("ERA5", "u10", earth=False)])  # catalog rotates; ERA5 unused
    with pytest.raises(RuntimeError, match="rotated twice"):  # 1.5.x rotates again
        run({"_get_Uearth": lambda s: None}, earth)
    with pytest.raises(RuntimeError, match="35 degrees"):
        run({}, [*earth[:-1], store(sources[-1], "v10", earth=False)])
    with pytest.raises(RuntimeError, match="missing"):
        run({}, earth[2:])
