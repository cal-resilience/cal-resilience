"""One vote per GCM (ensemble_handling.md decision 2, #355).

LOCA2-Hybrid publishes up to ten runs for some GCMs and one for others. The
fetch layer returns every run, labelled ``LOCA2_<GCM>_<member>``. Before #355
every scored percentile was taken over runs, so MPI-ESM1-2-HR's ten runs cast
ten votes against GFDL-ESM4's one. Run 016 measured the effect: Hargreaves
SPEI at -2.0, end-century, banded 30/36/34 per run and 2.5/44/53.5 per GCM.

The fixtures here use real LOCA2 labels with several runs per GCM. The
existing hazard tests use one bare GCM name per run, so they cannot see this
defect.
"""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from cal_resilience import load_config
from cal_resilience.hazards._climate_utils import per_member_indicator, percentile_threshold
from cal_resilience.hazards._ensemble import (
    collapse_da_to_gcm,
    collapse_to_gcm,
    gcm_of,
    member_of,
    representative_runs,
    select_gcm_runs,
)
from cal_resilience.hazards.base import IndicatorResult
from cal_resilience.portfolio.schema import Facility

MPI = [f"LOCA2_MPI-ESM1-2-HR_r{i}i1p1f1" for i in range(1, 7)]
HADGEM = [f"LOCA2_HadGEM3-GC31-LL_r{i}i1p1f3" for i in (3, 1, 2)]  # no r1i1p1f1
CNRM = ["LOCA2_CNRM-ESM2-1_r1i1p1f2"]  # one run, not r1i1p1f1


def _series(labels: list[str], values: list[float]) -> xr.DataArray:
    times = pd.date_range("1961-01-01", periods=10, freq="D")
    data = np.tile(np.asarray(values, dtype=float), (len(times), 1))
    return xr.DataArray(
        data, dims=["time", "simulation"], coords={"time": times, "simulation": labels}
    )


class TestLabels:
    def test_parses_loca2_labels(self) -> None:
        assert gcm_of("LOCA2_MPI-ESM1-2-HR_r2i1p1f1") == "MPI-ESM1-2-HR"
        assert gcm_of("LOCA2_EC-Earth3-Veg_r1i1p1f1") == "EC-Earth3-Veg"
        assert member_of("LOCA2_CNRM-ESM2-1_r1i1p1f2") == "r1i1p1f2"

    def test_bare_names_are_their_own_gcm(self) -> None:
        """The existing hazard fixtures label runs with bare GCM names; the
        rule must be a no-op on them."""
        assert gcm_of("ACCESS-CM2") == "ACCESS-CM2"
        assert member_of("ACCESS-CM2") is None


class TestSelection:
    def test_keeps_r1_and_every_run_of_a_gcm_without_it(self) -> None:
        da = _series(MPI + HADGEM + CNRM, [0.0] * 10)
        kept = list(select_gcm_runs(da).simulation.values)
        assert kept == [MPI[0], *HADGEM, CNRM[0]]

    def test_representative_is_r1_else_lowest_member(self) -> None:
        da = _series(MPI + HADGEM + CNRM, [0.0] * 10)
        kept = list(representative_runs(da).simulation.values)
        assert kept == [MPI[0], "LOCA2_HadGEM3-GC31-LL_r1i1p1f3", CNRM[0]]

    def test_member_numbers_sort_numerically(self) -> None:
        labels = ["LOCA2_X_r10i1p1f2", "LOCA2_X_r2i1p1f2"]
        kept = list(representative_runs(_series(labels, [0.0, 0.0])).simulation.values)
        assert kept == ["LOCA2_X_r2i1p1f2"]

    def test_per_member_indicator_applies_the_rule(self) -> None:
        da = _series(MPI + CNRM, [1.0] * 7)
        assert list(per_member_indicator(da).simulation.values) == [MPI[0], CNRM[0]]


class TestCollapse:
    def test_r1_value_wins_over_its_siblings(self) -> None:
        vals, names, n_runs = collapse_to_gcm([1.0, 9.0, 9.0, 9.0, 9.0, 9.0], MPI)
        assert vals.tolist() == [1.0]
        assert names == ("MPI-ESM1-2-HR",)
        assert n_runs == 6

    def test_gcm_without_r1_takes_the_median_of_its_runs(self) -> None:
        vals, names, _ = collapse_to_gcm([3.0, 1.0, 2.0], HADGEM)
        assert vals.tolist() == [2.0]
        assert names == ("HadGEM3-GC31-LL",)

    def test_nan_runs_are_dropped_before_the_vote(self) -> None:
        vals, _, n_runs = collapse_to_gcm([np.nan, 1.0, 5.0], HADGEM)
        assert vals.tolist() == [3.0]
        assert n_runs == 2

    def test_misaligned_labels_raise(self) -> None:
        """The defect #355 found: baseline labels (70 runs) reused for a
        projection (62 values). It must fail loudly, not mis-assign."""
        with pytest.raises(ValueError, match="labels"):
            collapse_to_gcm([1.0, 2.0], MPI)

    def test_dataarray_collapse_matches(self) -> None:
        da = _series(MPI + HADGEM, [1, 9, 9, 9, 9, 9, 3, 1, 2])
        out = collapse_da_to_gcm(da)
        assert list(out.simulation.values) == ["MPI-ESM1-2-HR", "HadGEM3-GC31-LL"]
        assert out.isel(time=0).values.tolist() == [1.0, 2.0]


class TestFromEnsemble:
    def test_a_six_run_gcm_counts_once(self) -> None:
        """MPI's r1 run at 0 with five siblings at 100, plus one run each of two
        GCMs at 0. Per run the median is 100 (five of eight runs); per GCM it is
        the median of (0, 0, 0) -> 0."""
        labels = [*MPI, "LOCA2_GFDL-ESM4_r1i1p1f1", *CNRM]
        ir = IndicatorResult.from_ensemble(
            indicator_name="x",
            horizon_id="h",
            values=[0.0, 100.0, 100.0, 100.0, 100.0, 100.0, 0.0, 0.0],
            units=None,
            gcm_labels=tuple(labels),
        )
        # MPI's vote is its r1 run (0.0), not its siblings.
        assert ir.ensemble_size == 3
        assert ir.p50 == 0.0
        assert ir.gcm_labels == ("MPI-ESM1-2-HR", "GFDL-ESM4", "CNRM-ESM2-1")
        assert ir.source_metadata["ensemble_runs"] == 8
        assert ir.source_metadata["ensemble_size"] == 3
        assert ir.source_metadata["ensemble_weighting"] == "equal_per_gcm"

    def test_without_labels_values_pass_through(self) -> None:
        ir = IndicatorResult.from_ensemble(
            indicator_name="x", horizon_id="h", values=[1.0, np.nan, 3.0], units=None
        )
        assert ir.ensemble_size == 2


class TestPooledThreshold:
    def test_threshold_pools_one_run_per_gcm(self) -> None:
        """Five hot MPI siblings must not drag the pooled threshold up."""
        da = _series(MPI + CNRM, [70.0, 200.0, 200.0, 200.0, 200.0, 200.0, 70.0])
        assert percentile_threshold(da, 98) == pytest.approx(70.0)


class _MockCalAdapt:
    """Baseline: MPI (6 runs), HadGEM3 (3, no r1i1p1f1), CNRM (1, f2).
    ssp370: MPI (6) and CNRM; HadGEM3 publishes no ssp370, as in the catalog.
    MPI's non-r1 runs are 40 °F hotter, so per-run weighting would show."""

    source_metadata_key = "cal_adapt"

    def is_available(self) -> bool:
        return True

    def describe(self) -> dict:
        return {"source_metadata_key": self.source_metadata_key, "mock": True}

    def fetch_point_cached(self, *, variable, lat, lon, scenario, start_year, end_year, **_kw):
        times = pd.date_range(f"{start_year}-01-01", f"{end_year}-12-31", freq="D")
        doy = (times.dayofyear - 1).values
        seasonal = 20.0 * np.cos(2 * np.pi * (doy - 200) / 365.25)
        if scenario == "historical":
            labels = MPI + HADGEM + CNRM
            means = [75.0] + [115.0] * 5 + [75.0, 75.0, 75.0] + [75.0]
        else:
            labels = MPI + CNRM
            means = [90.0] + [130.0] * 5 + [90.0]
        data_f = np.stack([m + seasonal for m in means], axis=1)
        data_k = (data_f - 32.0) * 5.0 / 9.0 + 273.15
        return xr.DataArray(
            data_k,
            dims=["time", "simulation"],
            coords={"time": times, "simulation": labels},
            attrs={"units": "K"},
        )


class TestThroughAHazard:
    def test_extreme_heat_votes_per_gcm_at_every_horizon(self) -> None:
        from cal_resilience.hazards import extreme_heat as heat_mod
        from cal_resilience.hazards import registry as hazard_registry

        cfg = load_config()
        saved = dict(hazard_registry._REGISTRY)  # type: ignore[attr-defined]
        try:
            hazard_registry.clear()
            hazard_registry.register("extreme_heat")(heat_mod.ExtremeHeatHazard)
            with patch.object(heat_mod, "get_source", return_value=_MockCalAdapt()):
                hazard = hazard_registry.get("extreme_heat", cfg)
            facility = Facility(
                bldg_id="T",
                bldg_name="t",
                address="1 Main",
                city="Sacramento",
                county="Sacramento",
                latitude=38.58,
                longitude=-121.49,
            )
            result = hazard.assess(facility, cfg.default_horizon_specs())
        finally:
            hazard_registry._REGISTRY.clear()  # type: ignore[attr-defined]
            hazard_registry._REGISTRY.update(saved)  # type: ignore[attr-defined]

        by_h = {
            ir.horizon_id: ir
            for ir in result.indicator_results
            if ir.indicator_name == "annual_mean_max_temp"
        }
        horizons = cfg.default_horizon_specs()
        base, end = by_h[horizons[0].id], by_h[horizons[-1].id]

        # 15 vs 14 GCMs in the real catalog; here 3 vs 2. The projection uses
        # its OWN labels, not the baseline's.
        assert base.ensemble_size == 3
        assert base.source_metadata["ensemble_runs"] == 5  # MPI r1 + 3 HadGEM + CNRM
        assert end.ensemble_size == 2
        assert end.gcm_labels == ("MPI-ESM1-2-HR", "CNRM-ESM2-1")
        # Per GCM the hot MPI siblings carry no weight.
        assert end.p50 == pytest.approx(90.0, abs=0.5)
        assert base.p50 == pytest.approx(75.0, abs=0.5)
        # The EHT pools one run per GCM, so it sits near the 75 °F climate's
        # p98 (~95 °F), not near the 115 °F siblings' (~135 °F).
        eht = base.source_metadata["eht_f"]
        assert eht < 100.0


class TestReducedEnsembleDisclosure:
    """Decision 3 amendment (2026-10-05): an indicator may be scored on fewer
    models only when it says so -- in provenance and in the workbook."""

    @staticmethod
    def _row(indicators):
        from cal_resilience.hazards.base import HazardResult
        from cal_resilience.scoring.leed_v5 import assess_to_leed_row

        facility = Facility(
            bldg_id="T", bldg_name="t", address="1 Main", city="Sacramento", county="Sacramento"
        )
        hr = HazardResult(
            hazard_id="h",
            facility_bldg_id="T",
            current_score="low",
            service_life_score="low",
            indicator_results=indicators,
            risk_class=1,
        )
        return assess_to_leed_row(facility, [hr])["h"]

    @staticmethod
    def _ir(n_gcms: int, **meta):
        return IndicatorResult.from_ensemble(
            indicator_name="x",
            horizon_id="end",
            values=[float(i) for i in range(n_gcms)],
            units=None,
            source_metadata=meta,
        )

    def test_full_ensemble_shows_the_count(self) -> None:
        assert self._row([self._ir(14)])["ensemble_gcms"] == "14"

    def test_reduced_ensemble_is_marked(self) -> None:
        ir = self._ir(10, reduced_ensemble=True, reduced_ensemble_variable="wspeed")
        assert self._row([ir])["ensemble_gcms"] == "10 (reduced: wspeed)"

    def test_unscored_companions_do_not_count(self) -> None:
        """PM SPEI is reduced but unscored; the column describes the SCORE."""
        pm = self._ir(8, scored=False, reduced_ensemble=True, reduced_ensemble_variable="wspeed")
        assert self._row([self._ir(14), pm])["ensemble_gcms"] == "14"

    def test_no_ensemble_is_a_dash(self) -> None:
        cat = IndicatorResult(
            indicator_name="fhsz_class", horizon_id="end", value="high", units=None
        )
        assert self._row([cat])["ensemble_gcms"] == "—"

    def test_wind_and_wildfire_declare_their_reduction(self) -> None:
        """Asserted on the source: both scored reduced-ensemble indicators must
        carry the provenance flag (a behavioural test needs live LOCA2)."""
        from pathlib import Path

        from cal_resilience.hazards import high_wind, wildfire

        for mod in (high_wind, wildfire):
            src = Path(mod.__file__).read_text()
            assert '"reduced_ensemble": True' in src, mod.__name__
            assert '"reduced_ensemble_variable"' in src, mod.__name__


class TestGeojsonCarriesTheModelCount:
    """The map is what most readers see. A reduced ensemble disclosed only in
    the CSV is effectively hidden, so the GeoJSON carries it as flat keys a
    map can style on."""

    def test_flat_keys_per_hazard(self, tmp_path) -> None:
        import json

        from cal_resilience.hazards.base import HazardResult
        from cal_resilience.pipeline import FacilityAssessment, PortfolioAssessment

        def hr(hazard_id, indicators):
            return HazardResult(
                hazard_id=hazard_id,
                facility_bldg_id="T",
                current_score="low",
                service_life_score="low",
                indicator_results=indicators,
                risk_class=1,
            )

        def ens(n, **meta):
            return IndicatorResult.from_ensemble(
                indicator_name="x",
                horizon_id="end",
                values=[float(i) for i in range(n)],
                units=None,
                source_metadata=meta,
            )

        results = [
            hr("extreme_heat", [ens(14)]),
            hr("high_wind", [ens(10, reduced_ensemble=True, reduced_ensemble_variable="wspeed")]),
            hr("flooding", [IndicatorResult("zone", "end", "X", None)]),
        ]
        fa = FacilityAssessment(
            facility=Facility(
                bldg_id="T",
                bldg_name="t",
                address="1 Main",
                city="Sacramento",
                county="Sacramento",
                latitude=38.58,
                longitude=-121.49,
            ),
            hazard_results=results,
            leed_row={r.hazard_id: {"risk": "low"} for r in results},
        )
        out = PortfolioAssessment(facilities=[fa], scenario="ssp370", horizons=[]).to_geojson(
            tmp_path / "m.geojson"
        )
        props = json.loads(out.read_text())["features"][0]["properties"]

        assert props["ensemble_gcms_extreme_heat"] == "14"
        assert props["reduced_ensemble_extreme_heat"] is False
        assert props["ensemble_gcms_high_wind"] == "10 (reduced: wspeed)"
        assert props["reduced_ensemble_high_wind"] is True
        # A static layer has no ensemble: null, not False.
        assert props["ensemble_gcms_flooding"] == "—"
        assert props["reduced_ensemble_flooding"] is None
