"""Unit tests for :mod:`cal_resilience.data_sources.opc_slr`.

Builds a synthetic GeoTIFF DEM in ``tmp_path`` so the tests can exercise
both the projection interpolation and the elevation-comparison logic
without touching the network or requiring a pre-downloaded NED tile.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from cal_resilience.data_sources.opc_slr import (
    DEFAULT_DEM_PATH,
    OpcSlrSource,
    _scenario_alias,
    interpolate_projection,
    load_projections,
)


# --------------------------------------------------------------------------- #
# Projection table
# --------------------------------------------------------------------------- #
class TestProjectionLoading:
    def test_defaults_load(self) -> None:
        projections = load_projections()
        assert "projections" in projections
        assert 2050 in projections["projections"]
        assert projections["units"] == "feet"

    @pytest.mark.parametrize(
        "alias,expected",
        [
            ("intermediate-high", "intermediate_high"),
            ("Intermediate_High", "intermediate_high"),
            ("INT_HIGH", "intermediate_high"),
            ("Intermediate High", "intermediate_high"),
            ("high", "high"),
            ("median", "intermediate"),
            ("Intermediate-Low", "intermediate_low"),
            ("int_low", "intermediate_low"),
        ],
    )
    def test_scenario_alias(self, alias: str, expected: str) -> None:
        assert _scenario_alias(alias) == expected

    def test_scenario_alias_unknown_raises(self) -> None:
        with pytest.raises(KeyError):
            _scenario_alias("rcp8.5-legacy")


class TestInterpolation:
    def test_exact_year_match(self) -> None:
        projections = load_projections()
        v = interpolate_projection(projections, 2050, "intermediate_high")
        assert v == pytest.approx(projections["projections"][2050]["intermediate_high"])

    def test_midpoint_is_linearly_interpolated(self) -> None:
        projections = load_projections()
        v_lo = projections["projections"][2050]["intermediate_high"]
        v_hi = projections["projections"][2060]["intermediate_high"]
        v_mid = interpolate_projection(projections, 2055, "intermediate_high")
        assert v_mid == pytest.approx((v_lo + v_hi) / 2)

    def test_out_of_range_raises(self) -> None:
        projections = load_projections()
        with pytest.raises(ValueError):
            interpolate_projection(projections, 2029, "intermediate_high")
        with pytest.raises(ValueError):
            interpolate_projection(projections, 2101, "intermediate_high")


# --------------------------------------------------------------------------- #
# DEM-based exposure
# --------------------------------------------------------------------------- #
def _make_synthetic_dem(path: Path, *, elevation_meters: float = 1.0) -> Path:
    """Write a tiny GeoTIFF centered on the California coast for tests."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # 10x10 grid at 0.01-degree spacing, centered on (lat=37.56, lon=-122.27)
    # which is roughly Foster City.
    transform = from_origin(-122.32, 37.61, 0.01, 0.01)
    data = np.full((10, 10), elevation_meters, dtype="float32")
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=10,
        width=10,
        count=1,
        dtype="float32",
        crs="EPSG:4326",
        transform=transform,
    ) as dst:
        dst.write(data, 1)
    return path


class TestDemPathResolution:
    """``dem_path`` precedence: explicit arg > CAL_RESILIENCE_DEM_PATH > default."""

    def test_env_var_sets_dem_path(self, monkeypatch, tmp_path: Path) -> None:
        dem = _make_synthetic_dem(tmp_path / "env_dem.tif")
        monkeypatch.setenv("CAL_RESILIENCE_DEM_PATH", str(dem))
        # No dem_path argument → the env var is used.
        assert OpcSlrSource()._dem_path == dem

    def test_explicit_arg_overrides_env(self, monkeypatch, tmp_path: Path) -> None:
        env_dem = _make_synthetic_dem(tmp_path / "env.tif")
        explicit = _make_synthetic_dem(tmp_path / "explicit.tif")
        monkeypatch.setenv("CAL_RESILIENCE_DEM_PATH", str(env_dem))
        assert OpcSlrSource(dem_path=explicit)._dem_path == explicit

    def test_explicit_none_forces_epqs_even_with_env(self, monkeypatch, tmp_path: Path) -> None:
        monkeypatch.setenv("CAL_RESILIENCE_DEM_PATH", str(tmp_path / "ignored.tif"))
        # Explicit None means "no DEM, use EPQS" — the env var must not override it.
        assert OpcSlrSource(dem_path=None)._dem_path is None

    def test_default_when_no_arg_and_no_env(self, monkeypatch) -> None:
        monkeypatch.delenv("CAL_RESILIENCE_DEM_PATH", raising=False)
        assert OpcSlrSource()._dem_path == DEFAULT_DEM_PATH


class TestDescribeElevationSource:
    """Provenance names the elevation source actually used (#83)."""

    def test_missing_dem_reports_epqs(self, tmp_path: Path) -> None:
        src = OpcSlrSource(dem_path=tmp_path / "absent.tif")
        d = src.describe()
        assert d["elevation_source"] == "usgs_epqs"
        assert d["dem_path"] is None

    def test_no_dem_reports_epqs(self) -> None:
        d = OpcSlrSource(dem_path=None).describe()
        assert d["elevation_source"] == "usgs_epqs"
        assert d["dem_path"] is None

    def test_present_dem_is_named(self, tmp_path: Path) -> None:
        dem = _make_synthetic_dem(tmp_path / "dem.tif")
        d = OpcSlrSource(dem_path=dem).describe()
        assert d["elevation_source"] == "dem"
        assert d["dem_path"] == str(dem)


class TestExposure:
    def test_sacramento_not_exposed_at_2100(self, tmp_path: Path) -> None:
        # Synthetic DEM at 50 meters (~164 ft) for all pixels
        dem = _make_synthetic_dem(tmp_path / "sac_dem.tif", elevation_meters=50.0)
        src = OpcSlrSource(dem_path=dem)
        # Downtown Sacramento coords (roughly inside the DEM bbox, since
        # the raster covers a wider latitude range when indexed nearest).
        exposed = src.is_exposed(lat=37.56, lon=-122.27, year=2100, scenario="intermediate_high")
        assert exposed is False

    def test_foster_city_exposed_at_2100(self, tmp_path: Path) -> None:
        # DEM at 0.3 meters (~1.0 ft) — typical Foster City ground elevation
        dem = _make_synthetic_dem(tmp_path / "fc_dem.tif", elevation_meters=0.3)
        src = OpcSlrSource(dem_path=dem)
        exposed = src.is_exposed(lat=37.56, lon=-122.27, year=2100, scenario="intermediate_high")
        assert exposed is True

    def test_elevation_feet_conversion(self, tmp_path: Path) -> None:
        # 10 meters → 32.8084 feet
        dem = _make_synthetic_dem(tmp_path / "dem.tif", elevation_meters=10.0)
        src = OpcSlrSource(dem_path=dem)
        feet = src.elevation_feet(lat=37.56, lon=-122.27)
        assert feet == pytest.approx(32.8084, abs=0.05)

    def test_missing_dem_falls_back_to_epqs(self, tmp_path: Path) -> None:
        """Without a DEM, ``elevation_feet`` reaches for USGS EPQS.

        We mock urllib so the test stays offline. Verifies the fallback
        path is taken and the cache is populated."""
        from unittest.mock import patch

        cache_path = tmp_path / "epqs_cache.json"
        src = OpcSlrSource(dem_path="/nonexistent/path.tif", epqs_cache_path=cache_path)

        class _Resp:
            def __init__(self, payload: bytes) -> None:
                self._payload = payload

            def read(self) -> bytes:
                return self._payload

            def __enter__(self) -> _Resp:
                return self

            def __exit__(self, *args: object) -> None:
                return None

        with patch(
            "urllib.request.urlopen",
            return_value=_Resp(b'{"value": 42.0}'),
        ):
            elev = src.elevation_feet(lat=37.56, lon=-122.27)
        assert elev == pytest.approx(42.0)
        assert cache_path.exists()

    def test_epqs_nodata_sentinel_rejected(self, tmp_path: Path) -> None:
        """A DEM-coverage no-data sentinel (large negative) must raise rather
        than be treated as far-below-sea-level (which would silently flag the
        facility SLR-exposed). Issue #35."""
        from unittest.mock import patch

        cache_path = tmp_path / "epqs_cache.json"
        src = OpcSlrSource(dem_path="/nonexistent/path.tif", epqs_cache_path=cache_path)

        class _Resp:
            def __init__(self, payload: bytes) -> None:
                self._payload = payload

            def read(self) -> bytes:
                return self._payload

            def __enter__(self) -> _Resp:
                return self

            def __exit__(self, *args: object) -> None:
                return None

        with (
            patch(
                "urllib.request.urlopen",
                return_value=_Resp(b'{"value": -1000000.0}'),
            ),
            pytest.raises(RuntimeError, match="no-data sentinel"),
        ):
            src.elevation_feet(lat=37.56, lon=-122.27)
        # The sentinel must NOT be cached as a real elevation.
        assert not cache_path.exists()

    def test_describe(self) -> None:
        src = OpcSlrSource()
        meta = src.describe()
        assert meta["source_metadata_key"] == "opc_slr_guidance"
        assert meta["vintage"] == "OPC 2024"


class TestMaxProjectionFeet:
    """The unconditional ceiling behind the SLR short-circuit (#226 phase 1)."""

    def test_it_returns_the_table_maximum_per_scenario(self) -> None:
        from cal_resilience.data_sources.opc_slr import OpcSlrSource

        src = OpcSlrSource(dem_path=None)
        # OPC 2024 statewide, 2100 row.
        assert src.max_projection_feet("high") == pytest.approx(6.6)
        assert src.max_projection_feet("intermediate_high") == pytest.approx(4.9)
        assert src.max_projection_feet("low") == pytest.approx(1.0)

    def test_the_table_is_opc_2024(self) -> None:
        """OPC 2024 statewide scenarios (Coastal Commission 2024 guidance,
        ch. 3, table 3). Through statewide-run-018 the table was a draft whose
        High row read 1.8 / 7.4 ft."""
        table = load_projections()["projections"]
        names = ("low", "intermediate_low", "intermediate", "intermediate_high", "high")
        assert [table[2050][n] for n in names] == [0.5, 0.6, 0.8, 1.0, 1.2]
        assert [table[2100][n] for n in names] == [1.0, 1.6, 3.1, 4.9, 6.6]

    def test_it_is_at_least_every_year_it_can_project(self) -> None:
        """The point of the number is that nothing in the table exceeds it. A
        max taken over the wrong axis would still look plausible."""
        from cal_resilience.data_sources.opc_slr import OpcSlrSource

        src = OpcSlrSource(dem_path=None)
        ceiling = src.max_projection_feet("high")
        years = sorted(int(y) for y in src.projections()["projections"])
        assert all(src.slr_feet(y, "high") <= ceiling for y in years)

    def test_it_accepts_scenario_aliases(self) -> None:
        from cal_resilience.data_sources.opc_slr import OpcSlrSource

        src = OpcSlrSource(dem_path=None)
        assert src.max_projection_feet("int_high") == src.max_projection_feet("intermediate_high")
