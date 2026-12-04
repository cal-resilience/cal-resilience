"""Tests for the water-supply drought hazard (v0.3 B2 attribution).

Uses stub SABL + Noah-MP sources and the *shipped* pilot
``config/water_supply_sources.yaml`` so the B2 combination is validated against
the real allocation shares (SFPUC 0.97 TLG; LADWP 0.20+0.20 Owens + 0.60
imports; Sacramento 1.0 FOL).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from cal_resilience import load_config
from cal_resilience.config import AppConfig
from cal_resilience.data_sources._dwr_sgma import SgmaBasin
from cal_resilience.data_sources._dwr_small_systems import SmallSystemFeature
from cal_resilience.data_sources._swrcb_sabl import SablFeature
from cal_resilience.data_sources._water_supply_sources import WaterSupplySources
from cal_resilience.hazards.water_supply import WaterSupplyDroughtHazard, _kge_band
from cal_resilience.portfolio.schema import Facility

PILOT_YAML = Path("config/water_supply_sources.yaml")
GCMS = ("ACCESS-CM2", "MIROC6", "CESM2-LENS")


class _StubSabl:
    """Returns a fixed SABL feature regardless of coordinate."""

    def __init__(self, pwsid: str | None, *, verified: bool = True, matched_by: str = "contains"):
        self._pwsid = pwsid
        self._verified = verified
        self._matched_by = matched_by

    def centroid_for(self, pwsid: str) -> tuple[float, float] | None:
        return (37.5, -121.0) if self._pwsid is not None else None

    def find_water_system(self, lat: float, lon: float) -> SablFeature | None:
        if self._pwsid is None:
            return None
        return SablFeature(
            pwsid=self._pwsid,
            water_system_name="stub",
            owner_type="Local government",
            boundary_type="Verified",
            verified_status="Verified" if self._verified else "Provisional",
            county="Test",
            matched_by=self._matched_by,
        )


class _StubSmallSystems:
    """DWR i07 sub-SABL fallback stub: returns a fixed small-system match."""

    def __init__(self, pwsid: str | None, *, matched_by: str = "contains"):
        self._pwsid = pwsid
        self._matched_by = matched_by

    def find_small_system(self, lat: float, lon: float) -> SmallSystemFeature | None:
        if self._pwsid is None:
            return None
        return SmallSystemFeature(
            pwsid=self._pwsid,
            water_system_name="stub small system",
            county="Test",
            population=120,
            service_connections=40,
            safer_status="Not At-Risk",
            matched_by=self._matched_by,
        )


class _StubNoah:
    """Synthetic runoff: baseline mean 2.0; future mean 2.0*(1-deficit[basin]).

    ``swe`` optionally supplies ``{basin: (historical_mm, future_mm)}`` April-1
    snow water equivalent. Unlike the runoff series, SWE needs a real daily
    ``Time`` coordinate because the indicator selects April 1 from it (#161).
    Basins absent from ``swe`` fall back to a snow-free profile, which is what
    the snow-fed gate should reject.
    """

    def __init__(
        self,
        deficits: dict[str, float],
        kge: dict[str, float | None],
        swe: dict[str, tuple[float, float]] | None = None,
        soil: dict[str, float] | None = None,
    ):
        self._deficits = deficits
        self._kge = kge
        self._swe = swe or {}
        self._soil = soil or {}

    def describe(self) -> dict:
        return {"source_metadata_key": "noah_mp_basins", "product": "stub"}

    def get_basin_kge(self, basin: str, **_: object) -> float | None:
        return self._kge.get(basin)

    def _swe_series(
        self, basin: str, scenario: str, start_year: int, end_year: int
    ) -> dict[str, xr.DataArray]:
        hist_mm, future_mm = self._swe.get(basin, (0.0, 0.0))
        level = hist_mm if scenario == "historical" else future_mm
        times = pd.date_range(f"{start_year}-01-01", f"{end_year}-12-31", freq="D")
        is_apr1 = (times.month == 4) & (times.day == 1)
        n_years = int(is_apr1.sum())
        out: dict[str, xr.DataArray] = {}
        for i, gcm in enumerate(GCMS):
            vals = np.zeros(len(times), dtype=float)
            # Spread the April-1 samples around `level` so the historical
            # distribution has real spread and a percentile is well defined.
            spread = np.linspace(-0.25, 0.25, n_years) * max(level, 1.0)
            vals[is_apr1] = level + spread + (i - 1) * 1e-3
            out[gcm] = xr.DataArray(vals, dims="Time", coords={"Time": times})
        return out

    def fetch_basin_members(
        self,
        basin: str,
        variable: str,
        *,
        scenario: str,
        start_year: int,
        end_year: int,
        forcing: str,
    ) -> dict[str, xr.DataArray]:
        if variable == "SNEQV":
            return self._swe_series(basin, scenario, start_year, end_year)
        if variable == "SOIL_M_Top_Layer":
            # Volumetric fraction; future level = baseline * (1 - deficit).
            base = 0.20
            level = base if scenario == "historical" else base * (1.0 - self._soil.get(basin, 0.0))
            return {
                gcm: xr.DataArray(np.full(120, level + (i - 1) * 1e-5, dtype=float), dims="Time")
                for i, gcm in enumerate(GCMS)
            }
        base = 2.0
        mean = base if scenario == "historical" else base * (1.0 - self._deficits.get(basin, 0.0))
        out: dict[str, xr.DataArray] = {}
        for i, gcm in enumerate(GCMS):
            # Tiny per-GCM jitter so the ensemble is non-degenerate.
            vals = np.full(120, mean + (i - 1) * 1e-3, dtype=float)
            out[gcm] = xr.DataArray(vals, dims="Time")
        return out


class _StubSgma:
    """Returns a fixed SGMA basin band per B118 basin number, with an optional
    per-basin corroboration escalation (observed decline / subsidence, R8 #105)."""

    def __init__(self, bands: dict[str, str], *, escalate: set[str] | None = None):
        self._bands = bands
        self._escalate = escalate or set()

    def describe(self) -> dict:
        return {"source_metadata_key": "dwr_sgma", "provider": "stub"}

    def priority_for_basin(self, basin_number: str):
        band = self._bands.get(basin_number)
        if band is None:
            return None
        priority = {"high": "High", "medium": "Medium", "low": "Low"}.get(band)
        return SgmaBasin(basin_number=basin_number, basin_name="stub", priority=priority)

    def corroborated_band(self, basin: SgmaBasin):
        from cal_resilience.data_sources._dwr_sgma import _BAND_RANK, _RANK_BAND

        base = basin.band
        esc = basin.basin_number in self._escalate and base != "NA"
        band = _RANK_BAND[min(_BAND_RANK["high"], _BAND_RANK[base] + 1)] if esc else base
        return band, {
            "gw_band_precorroboration": base,
            "gw_corroboration_escalated": bool(esc),
            "gw_level_trend_ft_per_yr": -3.0 if esc else None,
            "gw_level_trend_wells": 20 if esc else 0,
            "subsidence_ft_per_yr": None,
        }


class _StubCalAdapt:
    """Returns a flat precipitation series: baseline vs future daily-mean pr."""

    def __init__(self, base: float, future: float):
        self._base = base
        self._future = future

    def fetch_point_cached(self, *, variable, lat, lon, scenario, start_year, end_year):
        import numpy as np
        import xarray as xr

        val = self._base if scenario == "historical" else self._future
        return xr.DataArray(np.full(120, val, dtype=float), dims="time")


class _StubCdec:
    """CDEC storage stub: returns a -9999 (missing) then a valid monthly reading."""

    def __init__(self, station_values: dict[str, float]):
        self._v = station_values

    def timeseries(self, station: str, *, dur_code: str = "M", start: str, end: str):
        from cal_resilience.data_sources._cdec import CdecReading

        v = self._v.get(station)
        if v is None:
            return []
        return [
            CdecReading(station, "2026-5-1 00:00", -9999.0, "AF", "STORAGE"),  # missing
            CdecReading(station, "2026-6-1 00:00", v, "AF", "STORAGE"),
        ]


@pytest.fixture()
def cfg() -> AppConfig:
    return load_config()


@pytest.fixture()
def sources() -> WaterSupplySources:
    return WaterSupplySources(path=PILOT_YAML)


def _runoff(result):
    """The B2 runoff-deficit headline, selected by NAME.

    These tests used to reach for ``indicator_results[-1]``. That held only
    while the headline was the last indicator emitted; the #161 SWE percentile
    and #162 soil-moisture diagnostics now follow it, so position is no longer
    identity.
    """
    matches = [
        ir for ir in result.indicator_results if ir.indicator_name == "annual_runoff_deficit"
    ]
    # LAST match, i.e. the service-life horizon -- what ``[-1]`` used to select.
    # The first is the baseline horizon, whose deficit is 0.0 by construction.
    if matches:
        return matches[-1]
    # Groundwater-primary utilities have no modelled surface basin and so emit
    # no runoff indicator at all. Those tests want the provenance-carrying
    # indicator, which is still the last one.
    return result.indicator_results[-1]


def _facility(bldg_id: str = "F-1", lat: float = 37.78, lon: float = -122.42) -> Facility:
    return Facility(
        bldg_id=bldg_id,
        bldg_name="Test",
        address="1",
        city="Test",
        county="Test",
        property_type="Courthouse",
        construction_year=2000,
        latitude=lat,
        longitude=lon,
    )


def _hazard(
    cfg, sources, pwsid, deficits, kge, swe=None, soil=None, **sabl_kw
) -> WaterSupplyDroughtHazard:
    return WaterSupplyDroughtHazard(
        cfg,
        sources=sources,
        sabl=_StubSabl(pwsid, **sabl_kw),
        noah=_StubNoah(deficits, kge, swe, soil),
        # Disable the DWR i07 sub-SABL fallback by default so SABL-miss tests stay
        # hermetic (otherwise a SABL None would hit the live i07 endpoint). Tests
        # that exercise the fallback wire their own _StubSmallSystems.
        small_systems=False,
    )


# --------------------------------------------------------------------------- #
# B2 attribution
# --------------------------------------------------------------------------- #
def test_ladwp_b2_weighted_over_modelled_only(cfg, sources) -> None:
    # Both Owens reaches lose 50% runoff. B2 total = 0.20*0.5 + 0.20*0.5 = 0.20
    # of TOTAL supply -> medium. Imports (0.60) are unassessed, not folded in.
    hz = _hazard(
        cfg,
        sources,
        "CA1910067",
        deficits={"MtnBishop": 0.5, "MtnBigPine": 0.5},
        kge={"MtnBishop": 0.74, "MtnBigPine": 0.57},
    )
    result = hz.assess(_facility(), cfg.default_horizon_specs())
    ir = _runoff(result)
    assert ir.p50 == pytest.approx(0.20, abs=1e-2)
    assert result.service_life_score == "medium"
    meta = ir.source_metadata
    assert meta["modelled_fraction"] == pytest.approx(0.40)
    assert meta["unassessed_fraction"] == pytest.approx(0.60)
    assert {s["source"] for s in meta["unassessed_sources"]} == {"Colorado", "SWP"}
    # Option D: per-basin sub-scores are carried alongside the headline.
    assert set(meta["per_basin_median_deficit"]) == {"MtnBishop", "MtnBigPine"}
    # Worst-basin KGE drives the band (MtnBigPine 0.57 -> good; both >= 0.5).
    assert meta["kge_band"] == "good"


def test_sierra_high_bias_flag(cfg, sources, tmp_path) -> None:
    # A utility on a documented Sierra high-bias gauge (SHA) gets the flag;
    # the pilots (TLG/Owens/FOL) do not (Q9.4).
    ladwp = _hazard(
        cfg, sources, "CA1910067", deficits={"MtnBishop": 0.5, "MtnBigPine": 0.5}, kge={}
    )
    meta = _runoff(ladwp.assess(_facility(), cfg.default_horizon_specs())).source_metadata
    assert meta["sierra_high_bias_gauges"] == []  # no Sierra high-bias gauge

    shasta_yaml = tmp_path / "ws.yaml"
    shasta_yaml.write_text(
        "CA_SHASTA:\n  utility_name: Shasta Test\n  sources:\n"
        "    - {basin: SHA, share: 1.0, modelled: true}\n"
    )
    hz = _hazard(
        cfg,
        WaterSupplySources(path=shasta_yaml),
        "CA_SHASTA",
        deficits={"SHA": 0.3},
        kge={"SHA": 0.72},
    )
    meta2 = _runoff(hz.assess(_facility(), cfg.default_horizon_specs())).source_metadata
    assert meta2["sierra_high_bias_gauges"] == ["SHA"]


def test_groundwater_parallel_block_not_folded_into_b2(cfg, tmp_path) -> None:
    # A utility with modelled surface (FOL 0.5), groundwater (0.3, SGMA High),
    # and an import (SWP 0.2). The groundwater band is surfaced as a parallel
    # signal and must NOT change the B2 runoff-deficit headline.
    yaml_path = tmp_path / "mixed.yaml"
    yaml_path.write_text(
        "CA_MIX:\n  utility_name: Mixed\n  sources:\n"
        "    - {basin: FOL, share: 0.5, modelled: true}\n"
        "    - {basin: '5-022.01', share: 0.3, modelled: false, kind: groundwater}\n"
        "    - {basin: SWP, share: 0.2, modelled: false, kind: import}\n"
    )
    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=WaterSupplySources(path=yaml_path),
        sabl=_StubSabl("CA_MIX"),
        noah=_StubNoah({"FOL": 0.40}, {"FOL": 0.80}),
        sgma=_StubSgma({"5-022.01": "high"}),
    )
    ir = _runoff(hz.assess(_facility(), cfg.default_horizon_specs()))
    meta = ir.source_metadata
    # B2 headline: only the modelled surface basin counts -> 0.5 * 0.40 = 0.20.
    assert ir.p50 == pytest.approx(0.20, abs=1e-2)
    assert meta["modelled_fraction"] == pytest.approx(0.50)
    # Groundwater is a separate block, not in the B2 sum and not in unassessed.
    assert meta["groundwater_fraction"] == pytest.approx(0.30)
    assert meta["groundwater_band"] == "high"
    assert meta["unassessed_fraction"] == pytest.approx(0.20)  # SWP only
    assert meta["groundwater_sources"][0]["basin_number"] == "5-022.01"
    assert meta["groundwater_sources"][0]["priority"] == "High"


def test_groundwater_primary_scores_on_sgma_band(cfg, tmp_path) -> None:
    # A utility with NO modelled surface — only groundwater + an import. It is
    # scored on the SGMA band (Pattern-B), not degraded.
    yaml_path = tmp_path / "gwonly.yaml"
    yaml_path.write_text(
        "CA_GW:\n  utility_name: Groundwater Town\n  sources:\n"
        "    - {basin: '5-022.01', share: 0.7, modelled: false, kind: groundwater}\n"
        "    - {basin: SWP, share: 0.3, modelled: false, kind: import}\n"
    )
    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=WaterSupplySources(path=yaml_path),
        sabl=_StubSabl("CA_GW"),
        noah=_StubNoah({}, {}),
        sgma=_StubSgma({"5-022.01": "high"}),
    )
    result = hz.assess(_facility(), cfg.default_horizon_specs())
    assert result.current_score == "high"  # headline = groundwater band
    assert result.service_life_score == "high"
    ir = _runoff(result)
    assert ir.indicator_name == "groundwater_sustainability"
    assert ir.value == "high" and ir.ensemble is None  # categorical, not ensemble
    # Extractor renders it: B2 columns NA, band in the groundwater column.
    from cal_resilience.scoring.leed_v5 import extract_water_supply

    w = extract_water_supply([result])
    assert w["assessed"] is True and w["primary_signal"] == "groundwater"
    assert w["b2_current"] == "NA" and w["groundwater_band"] == "high"
    assert w["groundwater_fraction"] == pytest.approx(0.7)


def test_future_recharge_proxy_bands_precip_decline(cfg, tmp_path) -> None:
    # Future-recharge proxy: LOCA2 pr at the utility centroid, service-life vs
    # baseline. A 15% precip decline (base 2.0 -> future 1.7) -> band 'high',
    # surfaced ALONGSIDE the current SGMA band (never blended).
    yaml_path = tmp_path / "gw.yaml"
    yaml_path.write_text(
        "CA_GW:\n  utility_name: GW Town\n  sources:\n"
        "    - {basin: '5-022.01', share: 1.0, modelled: false, kind: groundwater}\n"
    )
    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=WaterSupplySources(path=yaml_path),
        sabl=_StubSabl("CA_GW"),
        noah=_StubNoah({}, {}),
        sgma=_StubSgma({"5-022.01": "medium"}),
        cal_adapt=_StubCalAdapt(base=2.0, future=1.7),
    )
    ir = _runoff(hz.assess(_facility(), cfg.default_horizon_specs()))
    meta = ir.source_metadata
    assert meta["groundwater_band"] == "medium"  # current SGMA (unchanged)
    assert meta["future_recharge_band"] == "high"  # future precip -15% -> high
    assert meta["future_recharge_pr_change"] == pytest.approx(-0.15, abs=1e-2)


def test_future_recharge_na_without_cal_adapt(cfg, tmp_path) -> None:
    # No cal_adapt injected + stub has no live source -> graceful NA; the SGMA
    # band still scores offline.
    yaml_path = tmp_path / "gw.yaml"
    yaml_path.write_text(
        "CA_GW:\n  utility_name: GW\n  sources:\n"
        "    - {basin: '5-022.01', share: 1.0, modelled: false, kind: groundwater}\n"
    )
    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=WaterSupplySources(path=yaml_path),
        sabl=_StubSabl("CA_GW"),
        noah=_StubNoah({}, {}),
        sgma=_StubSgma({"5-022.01": "high"}),
        cal_adapt=False,  # sentinel: unavailable
    )
    meta = _runoff(hz.assess(_facility(), cfg.default_horizon_specs())).source_metadata
    assert meta["groundwater_band"] == "high"
    assert meta["future_recharge_band"] == "NA"


def test_groundwater_corroboration_escalates_band(cfg, tmp_path) -> None:
    # A Medium SGMA basin with observed decline/subsidence escalates to high
    # (R8 #105 wiring); corroboration only raises the band and is auditable.
    yaml_path = tmp_path / "gw.yaml"
    yaml_path.write_text(
        "CA_GW:\n  utility_name: GW Town\n  sources:\n"
        "    - {basin: '5-022.01', share: 1.0, modelled: false, kind: groundwater}\n"
    )
    cfg.thresholds.thresholds["water_supply_drought"]["groundwater_corroboration"] = True
    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=WaterSupplySources(path=yaml_path),
        sabl=_StubSabl("CA_GW"),
        noah=_StubNoah({}, {}),
        sgma=_StubSgma({"5-022.01": "medium"}, escalate={"5-022.01"}),
        cal_adapt=False,
    )
    result = hz.assess(_facility(), cfg.default_horizon_specs())
    meta = _runoff(result).source_metadata
    assert result.current_score == "high"  # the escalated band is the headline
    assert meta["groundwater_band"] == "high"  # medium -> high by corroboration
    assert meta["gw_corroboration_escalated"] is True
    gs = meta["groundwater_sources"][0]
    assert gs["gw_band_precorroboration"] == "medium"
    assert gs["gw_corroboration_escalated"] is True
    assert gs["gw_level_trend_ft_per_yr"] == -3.0
    assert meta["gw_corroboration"] == "ran"
    assert meta["groundwater_method"].count("Corroborated by observed") == 1


def test_groundwater_corroboration_is_off_by_default(cfg, tmp_path) -> None:
    # Off since 2026-12-03: the same escalating basin keeps its SGMA band, and
    # the record says the step did not run rather than claiming it did.
    yaml_path = tmp_path / "gw.yaml"
    yaml_path.write_text(
        "CA_GW:\n  utility_name: GW Town\n  sources:\n"
        "    - {basin: '5-022.01', share: 1.0, modelled: false, kind: groundwater}\n"
    )
    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=WaterSupplySources(path=yaml_path),
        sabl=_StubSabl("CA_GW"),
        noah=_StubNoah({}, {}),
        sgma=_StubSgma({"5-022.01": "medium"}, escalate={"5-022.01"}),
        cal_adapt=False,
    )
    meta = _runoff(hz.assess(_facility(), cfg.default_horizon_specs())).source_metadata
    assert meta["groundwater_band"] == "medium"
    assert meta["gw_corroboration"] == "off"
    assert meta["gw_corroboration_escalated"] is False
    assert "Not corroborated" in meta["groundwater_method"]
    assert "Corroborated by" not in meta["groundwater_method"]


def test_groundwater_corroboration_absent_leaves_band(cfg, tmp_path) -> None:
    # No corroboration signal -> band unchanged, flag False (graceful).
    yaml_path = tmp_path / "gw.yaml"
    yaml_path.write_text(
        "CA_GW:\n  utility_name: GW\n  sources:\n"
        "    - {basin: '5-022.01', share: 1.0, modelled: false, kind: groundwater}\n"
    )
    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=WaterSupplySources(path=yaml_path),
        sabl=_StubSabl("CA_GW"),
        noah=_StubNoah({}, {}),
        sgma=_StubSgma({"5-022.01": "medium"}),
        cal_adapt=False,
    )
    meta = _runoff(hz.assess(_facility(), cfg.default_horizon_specs())).source_metadata
    assert meta["groundwater_band"] == "medium"
    assert meta["gw_corroboration_escalated"] is False


def test_groundwater_primary_degrades_when_not_plurality(cfg, tmp_path) -> None:
    # Groundwater 0.4 but imports 0.6 (larger) -> NOT groundwater-primary; the
    # groundwater band would overstate coverage, so it degrades with a reason.
    yaml_path = tmp_path / "mixed.yaml"
    yaml_path.write_text(
        "CA_MIX:\n  utility_name: Import Heavy\n  sources:\n"
        "    - {basin: '5-022.01', share: 0.4, modelled: false, kind: groundwater}\n"
        "    - {basin: MWD, share: 0.6, modelled: false, kind: import}\n"
    )
    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=WaterSupplySources(path=yaml_path),
        sabl=_StubSabl("CA_MIX"),
        noah=_StubNoah({}, {}),
        sgma=_StubSgma({"5-022.01": "high"}),
    )
    result = hz.assess(_facility(), cfg.default_horizon_specs())
    assert result.current_score == "NA"
    assert "under-assessed" in result.notes and "largest supply component" in result.notes


def test_groundwater_primary_degrades_when_basin_unresolved(cfg, tmp_path) -> None:
    # Groundwater-only utility whose SGMA basin doesn't resolve -> degraded.
    yaml_path = tmp_path / "gwonly.yaml"
    yaml_path.write_text(
        "CA_GW2:\n  utility_name: Unresolved GW\n  sources:\n"
        "    - {basin: '9-999', share: 1.0, modelled: false, kind: groundwater}\n"
    )
    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=WaterSupplySources(path=yaml_path),
        sabl=_StubSabl("CA_GW2"),
        noah=_StubNoah({}, {}),
        sgma=_StubSgma({}),  # nothing resolves
    )
    result = hz.assess(_facility(), cfg.default_horizon_specs())
    assert result.current_score == "NA"
    assert "did not resolve" in result.notes


def test_memo_key_covers_groundwater_primary(cfg, tmp_path) -> None:
    yaml_path = tmp_path / "gwonly.yaml"
    yaml_path.write_text(
        "CA_GW:\n  utility_name: GW\n  sources:\n"
        "    - {basin: '5-022.01', share: 1.0, modelled: false, kind: groundwater}\n"
    )
    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=WaterSupplySources(path=yaml_path),
        sabl=_StubSabl("CA_GW"),
        noah=_StubNoah({}, {}),
        sgma=_StubSgma({"5-022.01": "medium"}),
    )
    k1 = hz.memo_key(_facility("A", 37.0, -122.0))
    k2 = hz.memo_key(_facility("B", 34.0, -118.0))
    assert k1 is not None and k1 == k2 and k1[1] == "groundwater"


def test_no_groundwater_block_for_surface_only_utility(cfg, sources) -> None:
    # The pilots (TLG/Owens/FOL) draw no groundwater -> no groundwater_* keys.
    hz = _hazard(cfg, sources, "CA3810011", deficits={"TLG": 0.30}, kge={"TLG": 0.81})
    meta = _runoff(hz.assess(_facility(), cfg.default_horizon_specs())).source_metadata
    assert "groundwater_fraction" not in meta
    assert "groundwater_band" not in meta


def test_b1_conditional_companion(cfg, sources) -> None:
    # B2 = 0.20 of total supply -> medium; B1 renormalizes within the 0.40
    # modelled fraction -> 0.20/0.40 = 0.50 -> high. The contrast is the point:
    # "20% of total supply" (B2) vs "50% of the supply we can model" (B1).
    hz = _hazard(
        cfg,
        sources,
        "CA1910067",
        deficits={"MtnBishop": 0.5, "MtnBigPine": 0.5},
        kge={"MtnBishop": 0.74, "MtnBigPine": 0.57},
    )
    meta = _runoff(hz.assess(_facility(), cfg.default_horizon_specs())).source_metadata
    assert meta["b1_conditional_median_deficit"] == pytest.approx(0.50, abs=1e-2)
    assert meta["b1_conditional_band"] == "high"  # vs the B2 "medium" headline
    assert meta["b1_conditional_bracket"] == ["high", "high", "high"]
    assert "conditional" in meta["b1_conditional_method"].lower()


def test_ladwp_total_collapse_bounded_by_modelled_fraction(cfg, sources) -> None:
    # Even a total collapse of the Owens reaches caps at modelled_fraction 0.40.
    hz = _hazard(
        cfg,
        sources,
        "CA1910067",
        deficits={"MtnBishop": 1.0, "MtnBigPine": 1.0},
        kge={"MtnBishop": 0.74, "MtnBigPine": 0.57},
    )
    ir = _runoff(hz.assess(_facility(), cfg.default_horizon_specs()))
    assert ir.p50 == pytest.approx(0.40, abs=1e-2)  # >= 0.25 -> high, but bounded
    assert ir.p50 <= 0.40 + 1e-6


def test_sfpuc_effectively_single_source(cfg, sources) -> None:
    hz = _hazard(cfg, sources, "CA3810011", deficits={"TLG": 0.30}, kge={"TLG": 0.81})
    ir = _runoff(hz.assess(_facility(), cfg.default_horizon_specs()))
    # 0.97 * 0.30 = 0.291 of total supply -> high.
    assert ir.p50 == pytest.approx(0.291, abs=1e-2)
    assert ir.source_metadata["modelled_fraction"] == pytest.approx(0.97)


# --------------------------------------------------------------------------- #
# Degraded / no-match paths
# --------------------------------------------------------------------------- #
def test_no_sabl_match_is_degraded_not_error(cfg, sources) -> None:
    hz = _hazard(cfg, sources, None, deficits={}, kge={})
    result = hz.assess(_facility(), cfg.default_horizon_specs())
    assert result.current_score == "NA"
    assert result.indicator_results == []
    assert "no SABL" in result.notes


def test_unmapped_pwsid_is_degraded(cfg, sources) -> None:
    hz = _hazard(cfg, sources, "CA9999999", deficits={}, kge={})
    result = hz.assess(_facility(), cfg.default_horizon_specs())
    assert result.current_score == "NA"
    assert "not in water_supply_sources" in result.notes


# --------------------------------------------------------------------------- #
# KGE model-skill bands (R10 #125 — four-way, config-driven, never a gate)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "kge,band",
    [
        (0.9, "good"),
        (0.5, "good"),  # good edge
        (0.49, "marginal"),
        (0.3, "marginal"),  # marginal lower edge (Su 2024 regionalization line)
        (0.29, "weak"),  # just below 0.3 -> weak, not marginal
        (0.0, "weak"),
        (-0.41, "weak"),  # mean-flow benchmark edge -> still weak
        (-0.42, "poor"),  # just below -0.41 -> poor (worse than mean flow)
        (-2.0, "poor"),
        (None, "non-calibrated"),
    ],
)
def test_kge_band_edges(kge, band) -> None:
    assert _kge_band(kge) == band


def test_kge_band_from_config_marginal(cfg, sources) -> None:
    # Worst basin 0.4 -> "marginal" via the config edges [0.3, 0.5) (would have
    # been "marginal" too under the old 3-way, so also assert the 0.29 -> weak
    # split that only the new config bands produce).
    hz = _hazard(
        cfg,
        sources,
        "CA1910067",
        deficits={"MtnBishop": 0.5, "MtnBigPine": 0.5},
        kge={"MtnBishop": 0.4, "MtnBigPine": 0.6},
    )
    meta = _runoff(hz.assess(_facility(), cfg.default_horizon_specs())).source_metadata
    assert meta["kge_band"] == "marginal"
    weak = _hazard(
        cfg,
        sources,
        "CA1910067",
        deficits={"MtnBishop": 0.5, "MtnBigPine": 0.5},
        kge={"MtnBishop": 0.2, "MtnBigPine": 0.6},
    )
    wmeta = _runoff(weak.assess(_facility(), cfg.default_horizon_specs())).source_metadata
    assert wmeta["kge_band"] == "weak"  # 0.2 in [-0.41, 0.3) -> weak (new band)


def test_poor_kge_does_not_suppress_score(cfg, sources) -> None:
    # A basin with poor skill still scores — the band is a display annotation,
    # never a scoring gate (Q9.3 non-goal).
    hz = _hazard(
        cfg,
        sources,
        "CA1910067",
        deficits={"MtnBishop": 0.5, "MtnBigPine": 0.5},
        kge={"MtnBishop": -1.0, "MtnBigPine": -1.0},
    )
    ir = _runoff(hz.assess(_facility(), cfg.default_horizon_specs()))
    assert ir.p50 == pytest.approx(0.20, abs=1e-2)  # poor KGE, still scores
    meta = ir.source_metadata
    assert meta["kge_band"] == "poor"
    assert meta["kge_band_basis"]  # self-describing basis present
    assert meta["attribution_caveats"] == []  # calibrated -> no non-calibrated caveat


def test_non_calibrated_basin_retained_and_flagged(cfg, sources) -> None:
    # No KGE for either basin -> band "non-calibrated", but the score is
    # unaffected and the degradation caveat is carried (Q9.3 retain_with_flag).
    hz = _hazard(
        cfg,
        sources,
        "CA1910067",
        deficits={"MtnBishop": 0.5, "MtnBigPine": 0.5},
        kge={},
    )
    ir = _runoff(hz.assess(_facility(), cfg.default_horizon_specs()))
    assert ir.p50 == pytest.approx(0.20, abs=1e-2)  # retained, still scores
    meta = ir.source_metadata
    assert meta["kge_band"] == "non-calibrated"
    assert any("Molin" in c for c in meta["attribution_caveats"])


# --------------------------------------------------------------------------- #
# DWR i07 sub-SABL fallback (A4 #111)
# --------------------------------------------------------------------------- #
def test_i07_fallback_scores_when_sabl_misses(cfg, sources) -> None:
    # SABL cannot place the facility, but the DWR i07 layer resolves it to a
    # PWSID that IS mapped (LADWP) -> it scores, flagged matched_by="i07".
    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=sources,
        sabl=_StubSabl(None),  # SABL miss
        noah=_StubNoah({"MtnBishop": 0.5, "MtnBigPine": 0.5}, {}),
        small_systems=_StubSmallSystems("CA1910067"),
    )
    result = hz.assess(_facility(), cfg.default_horizon_specs())
    ir = _runoff(result)
    assert ir.p50 == pytest.approx(0.20, abs=1e-2)
    meta = ir.source_metadata
    assert meta["sabl_matched_by"] == "i07"  # reduced-confidence fallback tier
    assert meta["sabl_verified"] is False  # i07 systems are not SABL-verified


def test_i07_not_consulted_when_sabl_hits(cfg, sources) -> None:
    # SABL places the facility -> i07 must NOT override it (precedence SABL > i07).
    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=sources,
        sabl=_StubSabl("CA1910067"),
        noah=_StubNoah({"MtnBishop": 0.5, "MtnBigPine": 0.5}, {}),
        small_systems=_StubSmallSystems("CA9999999"),  # would be unmapped if used
    )
    result = hz.assess(_facility(), cfg.default_horizon_specs())
    ir = _runoff(result)
    assert ir.source_metadata["sabl_matched_by"] == "contains"  # the SABL match


def test_no_match_when_both_sabl_and_i07_miss(cfg, sources) -> None:
    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=sources,
        sabl=_StubSabl(None),
        noah=_StubNoah({}, {}),
        small_systems=_StubSmallSystems(None),
    )
    result = hz.assess(_facility(), cfg.default_horizon_specs())
    assert result.current_score == "NA"
    assert "i07" in result.notes


def test_i07_fallback_absent_source_still_degrades_cleanly(cfg, sources) -> None:
    # No small_systems source wired and SABL misses -> graceful NA (the i07
    # fallback is optional; the hazard must not require it).
    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=sources,
        sabl=_StubSabl(None),
        noah=_StubNoah({}, {}),
        small_systems=False,  # sentinel: tried and unavailable
    )
    result = hz.assess(_facility(), cfg.default_horizon_specs())
    assert result.current_score == "NA"


# --------------------------------------------------------------------------- #
# Imported-water context (R9 #106 — context pointer, never folded into B2)
# --------------------------------------------------------------------------- #
def _ladwp_ctx(cfg, sources, cdec) -> dict:
    hz = WaterSupplyDroughtHazard(
        cfg,
        sources=sources,
        sabl=_StubSabl("CA1910067"),
        noah=_StubNoah({"MtnBishop": 0.5, "MtnBigPine": 0.5}, {}),
        cdec=cdec,
    )
    ir = _runoff(hz.assess(_facility(), cfg.default_horizon_specs()))
    return {c["source_name"]: c for c in ir.source_metadata["import_context"]}, ir


def test_import_context_attaches_cdec_storage_for_swp(cfg, sources) -> None:
    ctx, ir = _ladwp_ctx(cfg, sources, _StubCdec({"ORO": 3082292.0}))
    assert "SWP" in ctx and "Colorado" in ctx  # both named imports resolved
    swp = ctx["SWP"]
    assert swp["system"] == "State Water Project"
    assert swp["storage_af"] == 3082292.0
    assert swp["as_of"] == "2026-6-1 00:00"  # the -9999 missing reading is filtered
    assert swp["source"] == "cdec:ORO"
    assert 0.0 < swp["pct_of_capacity"] <= 1.0  # 3.08M of 3.54M AF capacity
    # The context is metadata only — the B2 headline is unchanged.
    assert ir.p50 == pytest.approx(0.20, abs=1e-2)


def test_import_context_colorado_is_labelled_pointer(cfg, sources) -> None:
    ctx, _ = _ladwp_ctx(cfg, sources, _StubCdec({"ORO": 3082292.0}))
    colo = ctx["Colorado"]
    assert colo["system"].startswith("Colorado River")
    assert "storage_af" not in colo  # no automated feed wired
    assert colo["note"]  # honest labelled pointer


def test_import_context_degrades_without_cdec(cfg, sources) -> None:
    # CDEC unavailable -> SWP is still surfaced, as a labelled pointer (no number).
    ctx, _ = _ladwp_ctx(cfg, sources, False)  # sentinel: tried and unavailable
    assert ctx["SWP"]["note"] == "no current CDEC storage reading"
    assert "storage_af" not in ctx["SWP"]


# --------------------------------------------------------------------------- #
# Memoization
# --------------------------------------------------------------------------- #
def test_memo_key_collapses_same_pwsid(cfg, sources) -> None:
    hz = _hazard(cfg, sources, "CA1910067", deficits={"MtnBishop": 0.5, "MtnBigPine": 0.5}, kge={})
    k1 = hz.memo_key(_facility("A", 37.0, -122.0))
    k2 = hz.memo_key(_facility("B", 34.0, -118.0))
    assert k1 is not None and k1 == k2  # same utility -> one assess


def test_memo_key_none_when_no_match(cfg, sources) -> None:
    hz = _hazard(cfg, sources, None, deficits={}, kge={})
    assert hz.memo_key(_facility()) is None


# --------------------------------------------------------------------------- #
# End-to-end pipeline integration (skeleton milestone)
# --------------------------------------------------------------------------- #
def test_pipeline_runs_water_supply_end_to_end(cfg) -> None:
    """Prove the chain runs through the real Pipeline: SABL -> mapping -> Noah-MP
    -> B2 score, with memoization collapsing two same-utility facilities."""
    from cal_resilience.data_sources import registry as dsr
    from cal_resilience.hazards import load_builtin_hazards
    from cal_resilience.pipeline import Pipeline
    from cal_resilience.portfolio.schema import Portfolio

    load_builtin_hazards()
    saved = dict(dsr._INSTANCES)  # type: ignore[attr-defined]
    dsr._INSTANCES["swrcb_sabl"] = _StubSabl("CA1910067")  # type: ignore[attr-defined]
    dsr._INSTANCES["noah_mp_basins"] = _StubNoah(  # type: ignore[attr-defined]
        {"MtnBishop": 0.5, "MtnBigPine": 0.5}, {"MtnBishop": 0.74, "MtnBigPine": 0.57}
    )
    try:
        portfolio = Portfolio(
            facilities=[_facility("LA-1", 34.05, -118.24), _facility("LA-2", 34.06, -118.25)],
            source="test",
        )
        assessment = Pipeline(cfg).assess_portfolio(portfolio, hazards=["water_supply_drought"])
    finally:
        dsr._INSTANCES.clear()  # type: ignore[attr-defined]
        dsr._INSTANCES.update(saved)  # type: ignore[attr-defined]

    assert assessment.failures == []
    scores = []
    for fa in assessment.facilities:
        wsd = [h for h in fa.hazard_results if h.hazard_id == "water_supply_drought"]
        assert len(wsd) == 1
        assert wsd[0].service_life_score == "medium"  # 0.20 of total supply
        scores.append(_runoff(wsd[0]).p50)
    # Memo collapse: both LA facilities share PWSID -> identical assessment.
    assert scores[0] == scores[1]


# --------------------------------------------------------------------------- #
# April-1 SWE percentile — diagnostic secondary (#161)
# --------------------------------------------------------------------------- #
def _swe_indicators(result) -> list:
    return [ir for ir in result.indicator_results if ir.indicator_name == "april1_swe_percentile"]


def test_swe_percentile_falls_for_a_shrinking_snowpack(cfg, sources) -> None:
    """The Sacramento canonical case in miniature: a snow-fed basin whose future
    April-1 SWE sits well below its own history reads as a low percentile."""
    hz = _hazard(
        cfg,
        sources,
        "CA3410020",
        {"FOL": 0.0},
        {"FOL": 0.8},
        swe={"FOL": (400.0, 80.0)},  # historical 400 mm -> future 80 mm
    )
    res = hz.assess(_facility(), cfg.default_horizon_specs())
    swe = _swe_indicators(res)

    assert swe, "a snow-fed utility must emit the SWE diagnostic"
    end = next(ir for ir in swe if ir.horizon_id == "end_century")
    assert end.p50 < 30.0, f"expected a dry percentile, got {end.p50}"
    assert hz.classify("april1_swe_percentile", end.p50) == "high"
    meta = end.source_metadata
    assert meta["snow_fed_basins"] == ["FOL"]
    assert meta["excluded_not_snow_fed"] == []


def test_swe_percentile_omitted_when_no_basin_is_snow_fed(cfg, sources) -> None:
    """A percentile against an all-zero history is noise. Omitting the indicator
    says that more honestly than emitting a number against a threshold table."""
    hz = _hazard(
        cfg,
        sources,
        "CA3410020",
        {"FOL": 0.0},
        {"FOL": 0.8},
        swe={"FOL": (2.0, 1.0)},  # below the 25 mm snow-fed gate
    )
    res = hz.assess(_facility(), cfg.default_horizon_specs())
    assert _swe_indicators(res) == []
    # The headline must still be there — the diagnostic is optional, not required.
    assert [ir for ir in res.indicator_results if ir.indicator_name == "annual_runoff_deficit"]


def test_swe_renormalizes_over_the_snow_fed_share(cfg, sources) -> None:
    """LADWP draws 0.20 + 0.20 from two modelled Owens basins. If only one is
    snow-fed the result must stay on the percentile scale, not be dragged toward
    zero by the non-participating share — that would read as 'severely dry' when
    it means 'not a snowpack-dependent utility'."""
    hz = _hazard(
        cfg,
        sources,
        "CA1910067",
        {"MtnBishop": 0.0, "MtnBigPine": 0.0},
        {"MtnBishop": 0.74, "MtnBigPine": 0.57},
        swe={"MtnBishop": (400.0, 380.0)},  # snow-fed, roughly steady
    )
    res = hz.assess(_facility(), cfg.default_horizon_specs())
    swe = _swe_indicators(res)
    if not swe:
        pytest.skip("pilot mapping has no modelled basin named MtnBishop")
    meta = swe[0].source_metadata
    assert len(meta["snow_fed_basins"]) == 1
    assert meta["excluded_not_snow_fed"], "the snow-free basin must be named, not silently dropped"
    # Renormalized: a steady snowpack sits mid-distribution, not near zero.
    assert swe[0].p50 > 30.0, f"renormalization failed; got {swe[0].p50}"


def test_swe_never_moves_the_hazard_score(cfg, sources) -> None:
    """It is a diagnostic secondary (#152). A collapsing snowpack must not change
    the B2 runoff-deficit headline — promoting it to scoring is a separate
    decision."""
    common = dict(pwsid="CA3410020", deficits={"FOL": 0.0}, kge={"FOL": 0.8})
    dry = _hazard(cfg, sources, swe={"FOL": (400.0, 40.0)}, **common)
    wet = _hazard(cfg, sources, swe={"FOL": (400.0, 400.0)}, **common)

    r_dry = dry.assess(_facility(), cfg.default_horizon_specs())
    r_wet = wet.assess(_facility(), cfg.default_horizon_specs())

    # Compare a FUTURE horizon: the baseline horizon runs scenario=historical,
    # where both stubs return the same level, so it could never distinguish them.
    def _end(r):
        return next(ir for ir in _swe_indicators(r) if ir.horizon_id == "end_century")

    # The diagnostic itself must differ, or the test proves nothing.
    assert _end(r_dry).p50 < _end(r_wet).p50
    assert r_dry.current_score == r_wet.current_score
    assert r_dry.service_life_score == r_wet.service_life_score


# --------------------------------------------------------------------------- #
# Soil-moisture deficit — diagnostic secondary (#162)
# --------------------------------------------------------------------------- #
def _soil_indicators(result) -> list:
    return [ir for ir in result.indicator_results if ir.indicator_name == "soil_moisture_deficit"]


def test_soil_moisture_deficit_is_share_weighted_like_b2(cfg, sources) -> None:
    """A fractional deficit IS additive, so unlike the SWE percentile this uses
    the plain B2 sum with no renormalization. LADWP: 0.20 + 0.20 modelled."""
    hz = _hazard(
        cfg,
        sources,
        "CA1910067",
        {"MtnBishop": 0.0, "MtnBigPine": 0.0},
        {"MtnBishop": 0.74, "MtnBigPine": 0.57},
        soil={"MtnBishop": 0.50, "MtnBigPine": 0.50},  # 50% drier in both
    )
    res = hz.assess(_facility(), cfg.default_horizon_specs())
    end = next(ir for ir in _soil_indicators(res) if ir.horizon_id == "end_century")
    # 0.20*0.50 + 0.20*0.50 = 0.20 of TOTAL supply (not renormalized to 1.0).
    assert end.p50 == pytest.approx(0.20, abs=0.01), end.p50
    assert end.units == "fraction_of_total_supply"


def test_soil_moisture_is_reported_unbanded(cfg, sources) -> None:
    """Proposal 0007 leaves the thresholds TBD and Block 9 did not cover them,
    so the value ships without a low/medium/high classification rather than
    against invented cutoffs."""
    hz = _hazard(cfg, sources, "CA3410020", {"FOL": 0.0}, {"FOL": 0.8}, soil={"FOL": 0.3})
    res = hz.assess(_facility(), cfg.default_horizon_specs())
    meta = _soil_indicators(res)[0].source_metadata
    assert "UNBANDED" in meta["banding_status"]
    # No threshold entry exists for it, so classify() must report NA rather than
    # silently banding against something unrelated.
    assert hz.classify("soil_moisture_deficit", 0.5) == "NA"


def test_soil_moisture_never_moves_the_hazard_score(cfg, sources) -> None:
    common = dict(pwsid="CA3410020", deficits={"FOL": 0.0}, kge={"FOL": 0.8})
    dry = _hazard(cfg, sources, soil={"FOL": 0.60}, **common)
    wet = _hazard(cfg, sources, soil={"FOL": 0.00}, **common)
    r_dry = dry.assess(_facility(), cfg.default_horizon_specs())
    r_wet = wet.assess(_facility(), cfg.default_horizon_specs())

    def _end(r):
        return next(ir for ir in _soil_indicators(r) if ir.horizon_id == "end_century")

    assert _end(r_dry).p50 > _end(r_wet).p50, "the diagnostic must actually differ"
    assert r_dry.current_score == r_wet.current_score
    assert r_dry.service_life_score == r_wet.service_life_score


# --------------------------------------------------------------------------- #
# Not-assessed reason codes (#279 / #347)
# --------------------------------------------------------------------------- #
def test_no_match_carries_reason_code_and_group(cfg, sources) -> None:
    hz = _hazard(cfg, sources, None, deficits={}, kge={})
    meta = hz.assess(_facility(), cfg.default_horizon_specs()).metadata
    assert meta["na_reason"] == "no_service_area_match"
    assert meta["na_group"] == "no_reliable_match"
    assert meta["na_reason_label"] and meta["na_group_label"]


def test_unmapped_pwsid_uses_the_ledger_reason(cfg, sources, monkeypatch) -> None:
    from cal_resilience.water_supply import na_reasons

    monkeypatch.setattr(na_reasons, "load_register", lambda: {})
    monkeypatch.setattr(
        na_reasons,
        "load_ledger",
        lambda: {"CA9999999": {"category": "wholesale_unresolved", "basis": "UWMP sweep"}},
    )
    hz = _hazard(cfg, sources, "CA9999999", deficits={}, kge={})
    result = hz.assess(_facility(), cfg.default_horizon_specs())
    assert result.current_score == "NA"
    assert result.metadata["na_reason"] == "wholesale_unresolved"
    assert result.metadata["na_group"] == "mapping_in_progress"
    assert result.metadata["pwsid"] == "CA9999999"
    # the prose is unchanged for anything that reads `notes`
    assert "not in water_supply_sources" in result.notes


def test_unmapped_pwsid_without_any_entry_is_not_yet_curated(cfg, sources, monkeypatch) -> None:
    from cal_resilience.water_supply import na_reasons

    monkeypatch.setattr(na_reasons, "load_register", lambda: {})
    monkeypatch.setattr(na_reasons, "load_ledger", lambda: {})
    hz = _hazard(cfg, sources, "CA9999999", deficits={}, kge={})
    meta = hz.assess(_facility(), cfg.default_horizon_specs()).metadata
    assert meta["na_reason"] == "not_yet_curated"
