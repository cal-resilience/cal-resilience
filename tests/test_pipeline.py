"""End-to-end pipeline integration test (mocked Cal-Adapt)."""

from __future__ import annotations

import importlib
import json
from collections.abc import Generator
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import openpyxl
import pandas as pd
import pytest
import xarray as xr

from cal_resilience import load_config
from cal_resilience.config import AppConfig
from cal_resilience.data_sources import registry as ds_registry
from cal_resilience.hazards import registry as hazard_registry
from cal_resilience.pipeline import Pipeline
from cal_resilience.portfolio.schema import Facility, Portfolio


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture()
def cfg() -> AppConfig:
    return load_config()


@pytest.fixture()
def mini_portfolio() -> Portfolio:
    return Portfolio(
        facilities=[
            Facility(
                bldg_id="SAC-001",
                bldg_name="Downtown Sacramento Building",
                address="100 First St",
                city="Sacramento",
                county="Sacramento",
                property_type="Courthouse",
                construction_year=2005,
                latitude=38.58,
                longitude=-121.49,
            ),
            Facility(
                bldg_id="LA-001",
                bldg_name="Downtown Los Angeles Building",
                address="200 Second St",
                city="Los Angeles",
                county="Los Angeles",
                property_type="Courthouse",
                construction_year=1958,
                latitude=34.05,
                longitude=-118.24,
            ),
            Facility(
                bldg_id="SF-001",
                bldg_name="San Francisco Civic Center",
                address="100 Example St",
                city="San Francisco",
                county="San Francisco",
                property_type="Courthouse",
                construction_year=1995,
                latitude=37.78,
                longitude=-122.42,
            ),
        ],
        source="test_pipeline",
    )


class _MockCalAdapt:
    """Stub that returns a synthetic tasmax DataArray."""

    name = "cal_adapt"
    source_metadata_key = "cal_adapt_analytics_engine"

    def is_available(self) -> bool:
        return True

    def describe(self) -> dict:
        return {"source_metadata_key": self.source_metadata_key, "mock": True}

    def fetch_point_cached(
        self,
        *,
        variable: str,
        lat: float,
        lon: float,
        scenario: str,
        start_year: int,
        end_year: int,
        timescale: str = "daily",
        downscaling_method: str = "Statistical",
    ) -> xr.DataArray:
        times = pd.date_range(f"{start_year}-01-01", f"{end_year}-12-31", freq="D")
        mean_f = 75.0 if scenario == "historical" else 90.0
        amp = 20.0
        day_of_year = (times.dayofyear - 1).values
        seasonal = amp * np.cos(2 * np.pi * (day_of_year - 200) / 365.25)
        rng = np.random.default_rng(int(abs(lat * 1000 + lon * 1000)))
        daily_f = mean_f + seasonal + rng.normal(0, 2.0, size=len(times))
        daily_k = (daily_f - 32.0) * 5.0 / 9.0 + 273.15
        data = daily_k.reshape(len(times), 1, 1, 1)
        return xr.DataArray(
            data,
            dims=["time", "simulation", "y", "x"],
            coords={"time": times, "simulation": [0], "y": [lat], "x": [lon]},
            attrs={"units": "K"},
        )


@pytest.fixture(autouse=True)
def _fresh_registries() -> Generator[None, None, None]:
    saved_h = dict(hazard_registry._REGISTRY)  # type: ignore[attr-defined]
    saved_d_cls = dict(ds_registry._REGISTRY)  # type: ignore[attr-defined]
    saved_d_inst = dict(ds_registry._INSTANCES)  # type: ignore[attr-defined]
    yield
    hazard_registry._REGISTRY.clear()  # type: ignore[attr-defined]
    hazard_registry._REGISTRY.update(saved_h)  # type: ignore[attr-defined]
    ds_registry._REGISTRY.clear()  # type: ignore[attr-defined]
    ds_registry._REGISTRY.update(saved_d_cls)  # type: ignore[attr-defined]
    ds_registry._INSTANCES.clear()  # type: ignore[attr-defined]
    ds_registry._INSTANCES.update(saved_d_inst)  # type: ignore[attr-defined]


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #
class TestPipeline:
    def test_three_facility_end_to_end(
        self,
        cfg: AppConfig,
        mini_portfolio: Portfolio,
        tmp_path: Path,
    ) -> None:
        # Replace the cal_adapt instance for this run
        ds_registry._INSTANCES["cal_adapt"] = _MockCalAdapt()  # type: ignore[attr-defined]

        # Only run extreme_heat in this test so we don't exercise stubs
        pipeline = Pipeline(cfg)
        with patch(
            "cal_resilience.hazards.extreme_heat.get_source",
            return_value=_MockCalAdapt(),
        ):
            assessment = pipeline.assess_portfolio(
                mini_portfolio,
                scenario="ssp3-7.0",
                hazards=["extreme_heat"],
            )

        assert len(assessment.facilities) == 3
        assert assessment.scenario == "ssp3-7.0"
        assert len(assessment.skipped) == 0

        out_xlsx = tmp_path / "assessment.xlsx"
        out_csv = tmp_path / "summary.csv"
        out_geojson = tmp_path / "portfolio.geojson"

        assessment.to_leed_workbook(out_xlsx)
        assessment.to_summary_csv(out_csv)
        assessment.to_geojson(out_geojson)

        # --- Workbook ---
        wb = openpyxl.load_workbook(out_xlsx)
        assert "Portfolio Summary" in wb.sheetnames
        assert "Ensemble Brackets" in wb.sheetnames
        assert "Indicator Bands" in wb.sheetnames
        non_summary = [
            n
            for n in wb.sheetnames
            if n not in {"Portfolio Summary", "Ensemble Brackets", "Indicator Bands"}
        ]
        assert len(non_summary) == 3

        # --- CSV ---
        df = pd.read_csv(out_csv)
        assert len(df) == 3  # one row per (facility, hazard) = 3
        assert set(df["bldg_id"].unique()) == {"SAC-001", "LA-001", "SF-001"}
        # Both the primary likely-range bracket and the 5/95 very-likely-range
        # overlay are present as their own columns.
        assert "ensemble_range" in df.columns
        assert "overlay_range" in df.columns

        # --- GeoJSON ---
        import json

        geo = json.loads(out_geojson.read_text())
        assert geo["type"] == "FeatureCollection"
        assert len(geo["features"]) == 3
        for feat in geo["features"]:
            assert "risk" in feat["properties"]
            assert "extreme_heat" in feat["properties"]["risk"]

    def test_skips_ungeocoded_facility(
        self,
        cfg: AppConfig,
        tmp_path: Path,
    ) -> None:
        portfolio = Portfolio(
            facilities=[
                Facility(
                    bldg_id="NOGEO-001",
                    bldg_name="no coords",
                    address="x",
                    city="x",
                    county="x",
                ),
                Facility(
                    bldg_id="SAC-001",
                    bldg_name="Sacramento",
                    address="100 First St",
                    city="Sacramento",
                    county="Sacramento",
                    property_type="Courthouse",
                    latitude=38.58,
                    longitude=-121.49,
                ),
            ]
        )

        ds_registry._INSTANCES["cal_adapt"] = _MockCalAdapt()  # type: ignore[attr-defined]

        pipeline = Pipeline(cfg)
        with patch(
            "cal_resilience.hazards.extreme_heat.get_source",
            return_value=_MockCalAdapt(),
        ):
            assessment = pipeline.assess_portfolio(
                portfolio,
                scenario="ssp3-7.0",
                hazards=["extreme_heat"],
            )

        assert len(assessment.facilities) == 1
        assert len(assessment.skipped) == 1
        assert assessment.skipped[0][0] == "NOGEO-001"

    def test_stub_hazards_listed_as_failures(
        self,
        cfg: AppConfig,
        mini_portfolio: Portfolio,
    ) -> None:
        ds_registry._INSTANCES["cal_adapt"] = _MockCalAdapt()  # type: ignore[attr-defined]

        pipeline = Pipeline(cfg)
        with patch(
            "cal_resilience.hazards.extreme_heat.get_source",
            return_value=_MockCalAdapt(),
        ):
            # wildfire_smoke is the one hazard still on StubHazard, so its
            # assess() raises NotImplementedError. wildfire is fully
            # implemented and is NOT a stub -- this test used to name it and
            # passed only because a cleared data-source registry made the
            # assessor unbuildable, producing the same *count* of failures for
            # an entirely different reason.
            assessment = pipeline.assess_portfolio(
                mini_portfolio,
                scenario="ssp3-7.0",
                hazards=["extreme_heat", "wildfire_smoke"],
            )

        # 3 facilities x 1 stub failure each
        stub_failures = [f for f in assessment.failures if f[1] == "wildfire_smoke"]
        assert len(stub_failures) == 3
        # Assert the reason, not just the count -- that is what would have
        # caught the original mislabelling.
        assert {f[2] for f in stub_failures} == {"stub"}


class TestCli:
    def test_summarize_prints_expected_lines(self, tmp_path: Path) -> None:
        import subprocess
        import sys

        df = pd.DataFrame(
            {
                "bldg_id": ["A", "A", "B"],
                "hazard_id": ["extreme_heat", "flooding", "extreme_heat"],
                "risk": ["high", "low", "medium"],
            }
        )
        csv = tmp_path / "summary.csv"
        df.to_csv(csv, index=False)
        result = subprocess.run(
            [sys.executable, "-m", "cal_resilience.cli", "summarize", "--assessment", str(csv)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        assert "rows: 3" in result.stdout


class TestPatternACellMemoization:
    """Pattern-A hazards are assessed once per LOCA2 cell, not once per facility
    (issue #83). The memo key is resolution-aware: per-cell for Pattern A, and
    per-*point* for the finer static overlays (see TestPointMemoization).
    Hazards whose output depends on anything a key cannot capture keep the safe
    base default of ``None``."""

    def test_memo_key_is_cell_for_pattern_a_and_none_for_static(self, cfg: AppConfig) -> None:
        from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell
        from cal_resilience.hazards.base import HazardAssessor
        from cal_resilience.hazards.extreme_heat import ExtremeHeatHazard
        from cal_resilience.hazards.wildfire import WildfireHazard

        with patch("cal_resilience.hazards.extreme_heat.get_source", return_value=_MockCalAdapt()):
            heat = ExtremeHeatHazard(cfg)

        def _fac(bldg_id: str, lat: float | None, lon: float | None) -> Facility:
            return Facility(
                bldg_id=bldg_id,
                bldg_name=bldg_id,
                address="a",
                city="c",
                county="c",
                latitude=lat,
                longitude=lon,
            )

        a = _fac("A", 37.870, -122.300)
        b = _fac("B", 37.871, -122.301)  # same LOCA2 1/32° cell as A
        c = _fac("C", 34.05, -118.24)  # different cell

        assert heat.memo_key(a) == snap_to_loca2_cell(37.870, -122.300)
        assert heat.memo_key(a) == heat.memo_key(b)  # same cell -> same key
        assert heat.memo_key(a) != heat.memo_key(c)  # different cell -> different key
        assert heat.memo_key(_fac("N", None, None)) is None  # no coords -> not memoized
        # A per-point (static) hazard does NOT override memo_key -> inherits the
        # safe base default (None), so it is never memoized coarser than it samples.
        assert WildfireHazard.memo_key is HazardAssessor.memo_key

    def test_pattern_a_assessed_once_per_cell(self, cfg: AppConfig, monkeypatch) -> None:
        from cal_resilience.hazards.extreme_heat import ExtremeHeatHazard

        ds_registry._INSTANCES["cal_adapt"] = _MockCalAdapt()  # type: ignore[attr-defined]

        calls: list[str] = []
        original_assess = ExtremeHeatHazard.assess

        def counting_assess(self, facility, horizons, detail=None):  # type: ignore[no-untyped-def]
            calls.append(facility.bldg_id)
            return original_assess(self, facility, horizons, detail)

        monkeypatch.setattr(ExtremeHeatHazard, "assess", counting_assess)

        def _fac(bldg_id: str, lat: float, lon: float) -> Facility:
            return Facility(
                bldg_id=bldg_id,
                bldg_name=bldg_id,
                address="a",
                city="c",
                county="c",
                latitude=lat,
                longitude=lon,
            )

        portfolio = Portfolio(
            facilities=[
                _fac("A", 37.870, -122.300),
                _fac("B", 37.871, -122.301),  # same cell as A -> should reuse
                _fac("C", 34.05, -118.24),  # different cell -> own assess
            ],
            source="memo-test",
        )
        pipeline = Pipeline(cfg)
        with patch("cal_resilience.hazards.extreme_heat.get_source", return_value=_MockCalAdapt()):
            assessment = pipeline.assess_portfolio(
                portfolio, scenario="ssp3-7.0", hazards=["extreme_heat"]
            )

        # A and C are computed; B is served from the per-cell memo -> 2 calls, not 3.
        assert calls == ["A", "C"]
        rows = {fa.facility.bldg_id: fa.leed_row["extreme_heat"] for fa in assessment.facilities}
        assert set(rows) == {"A", "B", "C"}
        # The memo's contract: same-cell facilities get identical scores.
        assert rows["A"]["current"] == rows["B"]["current"]
        assert rows["A"]["service_life"] == rows["B"]["service_life"]


class TestPointMemoization:
    """The four static overlay hazards (earthquake, flooding, landslides,
    tsunami) sample a fixed raster/polygon at the facility point, so they are
    assessed once per distinct coordinate rather than once per facility. Their
    lookups are the expensive kind — live USGS/CGS HTTPS calls and probes into
    multi-hundred-MB geoparquets — and a real portfolio repeats coordinates
    heavily (statewide SPI: 26,207 facilities over 5,770 distinct points)."""

    OVERLAY_HAZARDS = ("earthquake", "flooding", "landslides", "tsunami")

    @staticmethod
    def _fac(bldg_id: str, lat: float | None, lon: float | None) -> Facility:
        return Facility(
            bldg_id=bldg_id,
            bldg_name=bldg_id,
            address="a",
            city="c",
            county="Los Angeles",
            latitude=lat,
            longitude=lon,
        )

    def _assessor(self, hazard_id: str, cfg: AppConfig):  # type: ignore[no-untyped-def]
        from cal_resilience.hazards import load_builtin_hazards

        load_builtin_hazards()
        module = importlib.import_module(f"cal_resilience.hazards.{hazard_id}")
        # Every overlay resolves its data source in __init__; memo_key never
        # touches it, so a stub keeps the test offline.
        with patch.object(module, "get_source", return_value=MagicMock()):
            return hazard_registry.get(hazard_id, cfg)

    @pytest.mark.parametrize("hazard_id", OVERLAY_HAZARDS)
    def test_same_point_shares_a_key_and_nearby_points_do_not(
        self, hazard_id: str, cfg: AppConfig
    ) -> None:
        assessor = self._assessor(hazard_id, cfg)

        same_a = self._fac("A", 34.05223, -118.24368)
        same_b = self._fac("B", 34.05223, -118.24368)  # same address, another building
        # ~12 m away: inside the same LOCA2 cell, but a flood-zone or
        # susceptibility boundary can run between the two, so they must NOT
        # share a key. This is what makes the point key correct where a cell
        # key would be wrong.
        near = self._fac("C", 34.05234, -118.24368)

        assert assessor.memo_key(same_a) == assessor.memo_key(same_b)
        assert assessor.memo_key(same_a) != assessor.memo_key(near)
        # No coordinates -> never memoized.
        assert assessor.memo_key(self._fac("N", None, None)) is None

    def test_earthquake_key_separates_differing_site_classes(self, cfg: AppConfig) -> None:
        """Earthquake is the one overlay that also reads Tier 2 detail, so two
        buildings at one address with different site classes must not share a
        memo entry — otherwise one inherits the other's amplified PGA."""
        from cal_resilience.portfolio.detail import FacilityDetail

        assessor = self._assessor("earthquake", cfg)
        facility = self._fac("A", 34.05223, -118.24368)

        def _detail(site_class: str | None) -> FacilityDetail:
            payload: dict = {"bldg_id": "A"}
            if site_class is not None:
                payload["building"] = {
                    "site_class_asce_7": {
                        "value": site_class,
                        "source": "geotech report",
                        "confidence": "high",
                    }
                }
            return FacilityDetail.model_validate(payload)

        key_none = assessor.memo_key(facility, None)
        key_d = assessor.memo_key(facility, _detail("d"))
        key_e = assessor.memo_key(facility, _detail("e"))

        assert key_d != key_e, "different site classes must not share a memo entry"
        assert key_none != key_d, "an undetailed facility must not reuse an amplified result"
        assert key_d == assessor.memo_key(facility, _detail("d"))

    def test_overlay_hazard_assessed_once_per_point(self, cfg: AppConfig, monkeypatch) -> None:
        """End-to-end through the pipeline: three facilities, two coordinates,
        two assess() calls — and the duplicate still gets its own scored row."""
        from cal_resilience.hazards.tsunami import TsunamiHazard

        source = MagicMock()
        source.in_hazard_area.return_value = False
        source.describe.return_value = {"source": "mock-cgs"}
        ds_registry._INSTANCES["cgs_tsunami"] = source  # type: ignore[attr-defined]

        calls: list[str] = []
        original_assess = TsunamiHazard.assess

        def counting_assess(self, facility, horizons, detail=None):  # type: ignore[no-untyped-def]
            calls.append(facility.bldg_id)
            return original_assess(self, facility, horizons, detail)

        monkeypatch.setattr(TsunamiHazard, "assess", counting_assess)

        portfolio = Portfolio(
            facilities=[
                self._fac("A", 33.34000, -118.33000),
                self._fac("B", 33.34000, -118.33000),  # same point as A -> reuse
                self._fac("C", 38.57000, -121.49000),  # different point -> own assess
            ],
            source="point-memo-test",
        )
        assessment = Pipeline(cfg).assess_portfolio(
            portfolio, scenario="ssp3-7.0", hazards=["tsunami"]
        )

        assert calls == ["A", "C"], "B should be served from the point memo"
        rows = {fa.facility.bldg_id: fa.leed_row["tsunami"] for fa in assessment.facilities}
        assert set(rows) == {"A", "B", "C"}
        assert rows["A"]["current"] == rows["B"]["current"]
        # The reused result must be re-labelled, not carry A's identity through.
        by_id = {fa.facility.bldg_id: fa for fa in assessment.facilities}
        assert by_id["B"].facility.bldg_id == "B"


class TestCoordinateChunking:
    """The parallel path splits work with ``coordinate_chunks``. Its two jobs are
    to keep same-key facilities in one chunk (so per-worker memoization stays
    effective) and to carry each facility's original index (so output order is
    restored regardless of which worker finishes first)."""

    @staticmethod
    def _fac(bldg_id: str, lat: float | None, lon: float | None) -> Facility:
        return Facility(
            bldg_id=bldg_id,
            bldg_name=bldg_id,
            address="a",
            city="c",
            county="c",
            latitude=lat,
            longitude=lon,
        )

    def test_every_facility_appears_exactly_once_with_its_index(self) -> None:
        from cal_resilience.pipeline import coordinate_chunks

        facilities = [self._fac(f"F{i}", 34.0 + i * 0.01, -118.0) for i in range(10)]
        chunks = coordinate_chunks(facilities, 3)

        pairs = [pair for chunk in chunks for pair in chunk]
        assert len(pairs) == 10
        assert sorted(i for i, _ in pairs) == list(range(10))
        # The index must point back at the right facility, not just be unique.
        for index, facility in pairs:
            assert facilities[index] is facility

    def test_identical_coordinates_land_in_one_chunk(self) -> None:
        """The memo-locality property. If duplicates scattered across chunks,
        each worker would repeat the same expensive lookup."""
        from cal_resilience.pipeline import coordinate_chunks

        # 12 facilities over 3 distinct points, interleaved in portfolio order so
        # only the sort can bring them together.
        points = [(34.05, -118.24), (36.77, -119.41), (38.58, -121.49)]
        facilities = [
            self._fac(f"F{i}", *points[i % 3]) for i in range(12)  # type: ignore[arg-type]
        ]
        chunks = coordinate_chunks(facilities, 3)

        for point in points:
            holding = {
                ci
                for ci, chunk in enumerate(chunks)
                for _, f in chunk
                if (f.latitude, f.longitude) == point
            }
            assert len(holding) == 1, f"{point} was split across chunks {holding}"

    def test_uncoordinated_facilities_sort_last_and_survive(self) -> None:
        from cal_resilience.pipeline import coordinate_chunks

        facilities = [
            self._fac("NOCOORD", None, None),
            self._fac("A", 34.0, -118.0),
            self._fac("B", 35.0, -118.0),
        ]
        chunks = coordinate_chunks(facilities, 2)
        flat = [f.bldg_id for chunk in chunks for _, f in chunk]
        assert flat[-1] == "NOCOORD"
        assert set(flat) == {"A", "B", "NOCOORD"}

    def test_degenerate_inputs(self) -> None:
        from cal_resilience.pipeline import coordinate_chunks

        assert coordinate_chunks([], 4) == []
        single = coordinate_chunks([self._fac("A", 34.0, -118.0)], 8)
        assert len(single) == 1 and len(single[0]) == 1


@pytest.mark.slow
class TestParallelSerialParity:
    """``workers > 1`` must be an execution detail, never a result detail.

    This spawns real worker processes, so it needs a hazard whose data source
    resolves offline — the CGS landslide adapter reads its JSON identify cache.
    Skipped where that cache has not been prefetched."""

    CACHE = Path("data/interim/cgs_landslide/identify_cache.json")

    @pytest.fixture()
    def cached_facilities(self) -> list[Facility]:
        if not self.CACHE.exists():
            pytest.skip(f"{self.CACHE} not present; run the landslide prefetch to enable")
        entries = json.loads(self.CACHE.read_text())
        points = [tuple(float(v) for v in key.split(",")) for key in list(entries)[:6]]
        if len(points) < 6:
            pytest.skip("landslide cache too small for a parity check")
        # Duplicate a point so the run exercises the memo alongside the split,
        # and interleave so portfolio order differs from coordinate order.
        points = [*points, points[0], points[3]]
        return [
            Facility(
                bldg_id=f"P{i:02d}",
                bldg_name=f"P{i:02d}",
                address="a",
                city="c",
                county="c",
                latitude=lat,
                longitude=lon,
            )
            for i, (lat, lon) in enumerate(points)
        ]

    def test_parallel_matches_serial(self, cfg: AppConfig, cached_facilities) -> None:  # type: ignore[no-untyped-def]
        portfolio = Portfolio(facilities=cached_facilities, source="parity-test")

        serial = Pipeline(cfg).assess_portfolio(
            portfolio, scenario="ssp3-7.0", hazards=["landslides"], workers=1
        )
        parallel = Pipeline(cfg).assess_portfolio(
            portfolio, scenario="ssp3-7.0", hazards=["landslides"], workers=3
        )

        # Order is part of the contract, so compare sequences, not sets.
        assert [fa.facility.bldg_id for fa in parallel.facilities] == [
            fa.facility.bldg_id for fa in serial.facilities
        ]
        assert parallel.skipped == serial.skipped
        assert parallel.failures == serial.failures
        for got, want in zip(parallel.facilities, serial.facilities, strict=True):
            assert got.leed_row == want.leed_row


# --------------------------------------------------------------------------- #
# Default-run offline-readiness skip-guard (v0.3 ca_material flip, #98)
# --------------------------------------------------------------------------- #
class TestOfflineSkipGuard:
    """water_supply_drought is now a default (ca_material) hazard, but a default
    run must not attempt live SABL/Noah-MP calls when the offline caches are
    absent — it skips instead (recorded in skipped_hazards). Explicit --hazard
    runs bypass the guard."""

    def _prep(self, *, sabl_ready: bool, noah_ready: bool) -> None:
        """Register the hazards and inject offline-readiness stubs for
        water-supply's two required sources, so the guard's behaviour is
        deterministic regardless of ambient registry / cache state."""
        from cal_resilience.hazards import load_builtin_hazards

        load_builtin_hazards()  # ensure_module_registered — robust after a clear

        class _Src:
            def __init__(self, ready: bool):
                self._ready = ready

            def is_offline_ready(self) -> bool:
                return self._ready

        ds_registry._INSTANCES["swrcb_sabl"] = _Src(sabl_ready)  # type: ignore[assignment]
        ds_registry._INSTANCES["noah_mp_basins"] = _Src(noah_ready)  # type: ignore[assignment]

    def test_default_run_skips_water_supply_when_caches_absent(self, cfg: AppConfig) -> None:
        self._prep(sabl_ready=False, noah_ready=False)
        ids, skipped_hazards = Pipeline(cfg)._resolve_hazards(None)
        # Material (ca_material: true) but the offline caches aren't built.
        assert "water_supply_drought" not in ids
        reasons = dict(skipped_hazards)
        assert "water_supply_drought" in reasons
        assert "prefetch" in reasons["water_supply_drought"]

    def test_default_run_includes_water_supply_when_offline_ready(self, cfg: AppConfig) -> None:
        self._prep(sabl_ready=True, noah_ready=True)
        ids, skipped_hazards = Pipeline(cfg)._resolve_hazards(None)
        assert "water_supply_drought" in ids
        assert all(h != "water_supply_drought" for h, _ in skipped_hazards)

    def test_default_run_skips_when_only_one_source_ready(self, cfg: AppConfig) -> None:
        # Both required sources must be offline-ready; one missing still skips.
        self._prep(sabl_ready=True, noah_ready=False)
        ids, skipped_hazards = Pipeline(cfg)._resolve_hazards(None)
        assert "water_supply_drought" not in ids
        assert "noah_mp_basins" in dict(skipped_hazards)["water_supply_drought"]

    def test_explicit_hazard_bypasses_the_guard(self, cfg: AppConfig) -> None:
        # An explicit request runs as-is, no offline gating, no skips.
        ids, skipped_hazards = Pipeline(cfg)._resolve_hazards(["water_supply_drought"])
        assert ids == ["water_supply_drought"]
        assert skipped_hazards == []
