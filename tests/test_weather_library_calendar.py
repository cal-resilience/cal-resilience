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
