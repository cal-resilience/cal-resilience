"""Unit tests for :class:`NoahMpBasinsSource` (v0.3 water-supply adapter).

Builds small fixture ``Summarized_Basins.nc`` files in a local cache tree that
mirror the real Noah-MP structure — ``(GageID, Time)`` variables plus the
GageID-keyed ``KGE`` / ``Calibrated`` global-attr JSON strings — so the adapter
never touches S3. Verified real-file facts these fixtures encode are documented
in ``scripts/inspect_noah_mp_basins.py`` (issues R1/R2, #91/#92).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from cal_resilience.data_sources._noah_mp_basins import (
    VARIABLE_UNITS,
    NoahMpBasinsSource,
    _norm_scenario,
)


def test_norm_scenario_maps_caladapt_to_noah_naming() -> None:
    # The hazard passes Cal-Adapt names; Noah-MP files are keyed by compact IPCC
    # codes. Without this map every surface-B2 fetch fails ("no GCM members").
    assert _norm_scenario("ssp3-7.0") == "ssp370"
    assert _norm_scenario("ssp2-4.5") == "ssp245"
    assert _norm_scenario("ssp5-8.5") == "ssp585"
    assert _norm_scenario("historical") == "historical"
    assert _norm_scenario("ssp370") == "ssp370"  # idempotent on compact names


GAGES = ["TLG", "FOL", "BigPine"]
KGE = {"TLG": 0.81, "FOL": 0.77, "BigPine": float("nan")}
CALIBRATED = {"TLG": 1, "FOL": 1, "BigPine": 0}


def _make_fixture(cache_dir: Path, gcm: str, scenario: str, start: str, end: str) -> None:
    """Write a small Summarized_Basins.nc at the adapter's local-cache path."""
    time = pd.date_range(start, end, freq="D")
    n_g, n_t = len(GAGES), len(time)
    rng = np.random.default_rng(abs(hash((gcm, scenario))) % (2**32))
    # RNFRATE: give TLG a clear historical-vs-future contrast so deficit tests
    # downstream are deterministic; add mild noise so annual means are non-degenerate.
    base = np.array([2.0, 1.5, 0.5])[:, None]  # per-gage baseline mm/day
    scale = 0.5 if scenario == "historical" else 0.3  # future = drier for the test
    rnfrate = base * scale + rng.normal(0, 0.05, size=(n_g, n_t))
    sneqv = np.abs(rng.normal(200, 20, size=(n_g, n_t)))

    ds = xr.Dataset(
        {
            "RNFRATE": (("GageID", "Time"), rnfrate),
            "SNEQV": (("GageID", "Time"), sneqv),
        },
        coords={"GageID": np.array(GAGES, dtype="<U26"), "Time": time},
    )
    ds.attrs["KGE"] = json.dumps(KGE)
    ds.attrs["Calibrated"] = json.dumps(CALIBRATED)

    path = cache_dir / "LOCA2" / gcm / scenario / "r1i1p1f1" / "Summarized_Basins.nc"
    path.parent.mkdir(parents=True, exist_ok=True)
    ds.to_netcdf(path)  # default engine (netCDF4), same as the adapter's local read


@pytest.fixture()
def source(tmp_path: Path) -> NoahMpBasinsSource:
    for gcm in ("ACCESS-CM2", "MIROC6"):
        _make_fixture(tmp_path, gcm, "historical", "2008-01-01", "2014-12-31")
        _make_fixture(tmp_path, gcm, "ssp370", "2015-01-01", "2020-12-31")
    # MIROC6 has no ssp585 file -> exercises the drop-on-missing path.
    _make_fixture(tmp_path, "ACCESS-CM2", "ssp585", "2015-01-01", "2020-12-31")
    # allow_s3_fallback=False keeps the test hermetic: a missing local file
    # raises rather than streaming the real ~940 MB file from S3.
    return NoahMpBasinsSource(cache_dir=tmp_path, allow_s3_fallback=False)


def test_list_gage_ids(source: NoahMpBasinsSource) -> None:
    assert source.list_gage_ids() == GAGES


def test_kge_calibrated_and_noncalibrated(source: NoahMpBasinsSource) -> None:
    assert source.get_basin_kge("TLG") == pytest.approx(0.81)
    assert source.is_calibrated("TLG") is True
    # BigPine is non-calibrated: KGE is NaN in-file -> None, is_calibrated False.
    assert source.get_basin_kge("BigPine") is None
    assert source.is_calibrated("BigPine") is False


def test_fetch_historical_subset(source: NoahMpBasinsSource) -> None:
    da = source.fetch_basin_timeseries(
        "TLG", "RNFRATE", scenario="historical", start_year=2010, end_year=2012
    )
    years = np.unique(da["Time"].dt.year.values)
    assert set(years) == {2010, 2011, 2012}
    assert da.attrs["units"] == VARIABLE_UNITS["RNFRATE"] == "mm/day"


def test_fetch_ssp_splices_historical_and_future(source: NoahMpBasinsSource) -> None:
    # Range 2013-2017 crosses 2014 -> historical(2013-2014) + ssp370(2015-2017).
    da = source.fetch_basin_timeseries(
        "TLG", "RNFRATE", scenario="ssp370", start_year=2013, end_year=2017
    )
    years = set(np.unique(da["Time"].dt.year.values).tolist())
    assert years == {2013, 2014, 2015, 2016, 2017}


def test_fetch_ssp_future_only_no_splice(source: NoahMpBasinsSource) -> None:
    da = source.fetch_basin_timeseries(
        "TLG", "RNFRATE", scenario="ssp370", start_year=2016, end_year=2018
    )
    years = set(np.unique(da["Time"].dt.year.values).tolist())
    assert years == {2016, 2017, 2018}


def test_fetch_members_returns_map_and_drops_missing(source: NoahMpBasinsSource) -> None:
    # ssp585 exists only for ACCESS-CM2; MIROC6 must be dropped, not raise.
    members = source.fetch_basin_members(
        "TLG",
        "RNFRATE",
        scenario="ssp585",
        start_year=2016,
        end_year=2018,
        gcms=["ACCESS-CM2", "MIROC6"],
    )
    assert set(members) == {"ACCESS-CM2"}
    assert members["ACCESS-CM2"].sizes["Time"] > 0


def test_unknown_gage_and_variable_raise(source: NoahMpBasinsSource) -> None:
    with pytest.raises(KeyError):
        source.fetch_basin_timeseries(
            "NOPE", "RNFRATE", scenario="historical", start_year=2010, end_year=2011
        )
    with pytest.raises(KeyError):
        source.fetch_basin_timeseries(
            "TLG", "NOTAVAR", scenario="historical", start_year=2010, end_year=2011
        )


def test_describe_is_serialisable(source: NoahMpBasinsSource) -> None:
    d = source.describe()
    assert d["source_metadata_key"] == "noah_mp_basins"
    json.dumps(d)  # must be JSON-serialisable for provenance embedding


def test_per_gcm_realization_in_paths(tmp_path: Path) -> None:
    # The realization is per-GCM, not global: CNRM-ESM2-1 = r1i1p1f2,
    # HadGEM3-GC31-LL = r1i1p1f3, everything else the default. A hardcoded
    # r1i1p1f1 silently drops those GCMs from the ensemble.
    src = NoahMpBasinsSource(cache_dir=tmp_path)
    assert src._realization_for("ACCESS-CM2") == "r1i1p1f1"
    assert src._realization_for("CNRM-ESM2-1") == "r1i1p1f2"
    assert src._realization_for("HadGEM3-GC31-LL") == "r1i1p1f3"
    # Path + S3 key carry the GCM-specific realization (dir *and* filename).
    assert str(src._local_path("LOCA2", "CNRM-ESM2-1", "historical")).endswith(
        "CNRM-ESM2-1/historical/r1i1p1f2/Summarized_Basins.nc"
    )
    assert "r1i1p1f3/Processed_Runoff_Output/Summarized_Basins_r1i1p1f3.nc" in src._s3_key(
        "LOCA2", "HadGEM3-GC31-LL", "ssp370"
    )
