"""A facility on a water/masked LOCA2 cell must not be scored (#199).

LOCA2 is masked to land. A coordinate over water snaps to a cell whose every
value is NaN -- verified live at (37.9400, -122.4876), in San Francisco Bay:
``shape=(365, 70) finite=0.0%``. Not sparse, not arid. Empty.

Every Pattern-A hazard scored such a facility anyway, and they disagreed:
high_wind said NA, extreme_cold said "low" off a frost count taken over an
all-NaN array, and drought said HIGH off a failed SPEI fit. Four of 420
facilities in one real portfolio were in this state.

These tests pin the decision being made once, at the boundary, rather than
improvised per hazard.
"""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pytest
import xarray as xr

from cal_resilience.data_sources.cal_adapt import CalAdaptSource
from cal_resilience.portfolio.schema import Facility

#: Verified live: an all-NaN LOCA2 cell in San Francisco Bay.
WATER = (37.9400, -122.4876)
LAND = (38.5800, -121.4900)  # Sacramento


def _series(fill: float) -> xr.DataArray:
    return xr.DataArray(
        np.full((5,), fill, dtype="float64"),
        dims=("time",),
        coords={"time": np.arange(5)},
        name="tasmax",
    )


class TestHasGridData:
    def test_all_nan_cell_is_off_grid(self, tmp_path) -> None:
        src = CalAdaptSource(cache_dir=tmp_path, fetch_backend="direct_s3")
        with patch.object(CalAdaptSource, "fetch_point", return_value=_series(np.nan)):
            assert (
                src.has_grid_data(*WATER, scenario="historical", start_year=1961, end_year=1990)
                is False
            )

    def test_a_cell_with_data_is_on_grid(self, tmp_path) -> None:
        src = CalAdaptSource(cache_dir=tmp_path, fetch_backend="direct_s3")
        with patch.object(CalAdaptSource, "fetch_point", return_value=_series(290.0)):
            assert (
                src.has_grid_data(*LAND, scenario="historical", start_year=1961, end_year=1990)
                is True
            )

    def test_one_finite_value_is_enough(self, tmp_path) -> None:
        """Partial coverage is a data-quality question, not an off-grid one."""
        src = CalAdaptSource(cache_dir=tmp_path, fetch_backend="direct_s3")
        mostly_nan = _series(np.nan)
        mostly_nan[2] = 291.0
        with patch.object(CalAdaptSource, "fetch_point", return_value=mostly_nan):
            assert (
                src.has_grid_data(*LAND, scenario="historical", start_year=1961, end_year=1990)
                is True
            )

    def test_a_probe_error_is_not_an_off_grid_verdict(self, tmp_path) -> None:
        """Otherwise a transient fetch failure becomes a permanent
        'this building has no climate' verdict."""
        src = CalAdaptSource(cache_dir=tmp_path, fetch_backend="direct_s3")
        with patch.object(CalAdaptSource, "fetch_point", side_effect=OSError("boom")):
            assert (
                src.has_grid_data(*LAND, scenario="historical", start_year=1961, end_year=1990)
                is True
            )

    def test_the_verdict_is_memoised_per_cell(self, tmp_path) -> None:
        """CDCR collapses 3,739 facilities onto 38 cells. Asking per facility
        would be 98x the work."""
        src = CalAdaptSource(cache_dir=tmp_path, fetch_backend="direct_s3")
        calls = {"n": 0}

        def _stub(*a, **k):
            calls["n"] += 1
            return _series(np.nan)

        with patch.object(CalAdaptSource, "fetch_point", _stub):
            for _ in range(5):
                src.has_grid_data(*WATER, scenario="historical", start_year=1961, end_year=1990)
            # a nudge well inside the same 1/32-degree cell
            src.has_grid_data(
                WATER[0] + 0.001,
                WATER[1] - 0.001,
                scenario="historical",
                start_year=1961,
                end_year=1990,
            )
        assert calls["n"] == 1, f"probed {calls['n']} times for one cell"


class TestPipelineGuard:
    """The guard skips only the hazards that read cal_adapt."""

    def test_reason_names_the_cell_and_the_coordinate(self) -> None:
        from cal_resilience.config import HorizonDefinition
        from cal_resilience.pipeline import _off_grid_reason

        class _F:
            bldg_id = "X1"
            latitude, longitude = WATER

        h = [
            HorizonDefinition(
                id="baseline",
                label="Baseline",
                start_year=1961,
                end_year=1990,
                scenario="historical",
            )
        ]

        class _Src:
            def has_grid_data(self, *a, **k):
                return False

            def nearest_land_cell(self, *a, **k):
                return None  # nothing within the cap

        with patch("cal_resilience.data_sources.get_source", return_value=_Src()):
            v = _off_grid_reason(_F(), h)
        assert v is not None
        assert v.substitute is None and v.source == ""
        assert "off-grid" in v.reason
        assert "37.9400" in v.reason and "-122.4876" in v.reason
        # It must tell the reader what to do about it.
        assert "manual_coordinates.yaml" in v.reason

    def test_nearest_land_cell_is_used_when_one_is_close(self) -> None:
        """A waterfront building's climate is well represented by the adjacent
        land cell -- the displacement is smaller than the grid spacing."""
        from cal_resilience.config import HorizonDefinition
        from cal_resilience.pipeline import _off_grid_reason

        class _F:
            bldg_id = "X1"
            latitude, longitude = WATER

        h = [
            HorizonDefinition(
                id="baseline",
                label="Baseline",
                start_year=1961,
                end_year=1990,
                scenario="historical",
            )
        ]

        class _Src:
            def has_grid_data(self, *a, **k):
                return False

            def nearest_land_cell(self, *a, **k):
                return (WATER[0] + 0.03125, WATER[1], 3.48)

        with patch("cal_resilience.data_sources.get_source", return_value=_Src()):
            v = _off_grid_reason(_F(), h)
        assert v is not None
        assert v.substitute == (WATER[0] + 0.03125, WATER[1])
        assert v.source == "nearest_land_cell"
        assert "3.48 km" in v.reason

    def test_a_declared_substitute_beats_the_automatic_search(self) -> None:
        """The escape hatch for a case the cap gets wrong. Explicit, so it needs
        no distance justification -- someone decided it on purpose."""
        from cal_resilience.config import HorizonDefinition
        from cal_resilience.pipeline import _off_grid_reason

        class _F:
            bldg_id = "SITE-02"
            latitude, longitude = 33.3439, -118.3263  # off Catalina

        h = [
            HorizonDefinition(
                id="baseline",
                label="Baseline",
                start_year=1961,
                end_year=1990,
                scenario="historical",
            )
        ]

        class _Src:
            def has_grid_data(self, *a, **k):
                return False

            def nearest_land_cell(self, *a, **k):
                raise AssertionError("a declared substitute must short-circuit the search")

        with patch("cal_resilience.data_sources.get_source", return_value=_Src()):
            v = _off_grid_reason(_F(), h, {"SITE-02": (33.3900, -118.4200, "declared")})
        assert v is not None
        assert v.substitute == (33.3900, -118.4200)
        assert v.source == "declared"

    def test_on_grid_returns_no_reason(self) -> None:
        from cal_resilience.config import HorizonDefinition
        from cal_resilience.pipeline import _off_grid_reason

        class _F:
            bldg_id = "X1"
            latitude, longitude = LAND

        h = [
            HorizonDefinition(
                id="baseline",
                label="Baseline",
                start_year=1961,
                end_year=1990,
                scenario="historical",
            )
        ]

        class _Src:
            def has_grid_data(self, *a, **k):
                return True

        with patch("cal_resilience.data_sources.get_source", return_value=_Src()):
            assert _off_grid_reason(_F(), h) is None

    def test_no_horizons_is_not_an_off_grid_verdict(self) -> None:
        from cal_resilience.pipeline import _off_grid_reason

        class _F:
            bldg_id = "X1"
            latitude, longitude = WATER

        assert _off_grid_reason(_F(), []) is None


# --------------------------------------------------------------------------- #
# The off-grid census: prefetch writes it, assessment reads it (#199)
# --------------------------------------------------------------------------- #
class TestSubstituteCensus:
    """The prefetch and the assessment must agree on which cell a coastal
    facility is sampled from. If they disagree, the assessment cache-misses
    every spec for a cell nobody warmed and silently falls back to live fetches
    -- thousands of them statewide, which is the failure this project has hit
    three times (#158, #178, #181).

    Reading a written census rather than both re-deriving it is what makes
    divergence impossible.
    """

    def _write(self, path, facilities: dict) -> None:
        import yaml

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            yaml.safe_dump({"generated_at": "2026-08-21T00:00:00", "facilities": facilities})
        )

    def test_round_trip(self, tmp_path) -> None:
        from cal_resilience.pipeline import load_substitute_cells

        path = tmp_path / "off_grid_substitutes.yaml"
        self._write(
            path,
            {
                "SITE-18": {
                    "original_lat": 37.7851,
                    "original_lon": -122.3957,
                    "substitute": {"lat": 37.8164, "lon": -122.3957},
                    "displacement_km": 3.48,
                }
            },
        )
        assert load_substitute_cells(path) == {"SITE-18": (37.8164, -122.3957, "declared")}

    def test_unresolved_entries_stay_off_grid(self, tmp_path) -> None:
        """The census records the WHOLE off-grid population, including the
        facilities nothing could be found for. Those must not become
        substitutes -- a null is a verdict, not a gap."""
        from cal_resilience.pipeline import load_substitute_cells

        path = tmp_path / "c.yaml"
        self._write(
            path,
            {
                "SITE-02": {"substitute": None, "reason": "no land cell within the cap"},
                "SITE-18": {"substitute": {"lat": 37.8164, "lon": -122.3957}},
            },
        )
        got = load_substitute_cells(path)
        assert "SITE-02" not in got
        assert got == {"SITE-18": (37.8164, -122.3957, "declared")}

    def test_a_missing_census_is_not_an_error(self, tmp_path) -> None:
        """An assessment can legitimately run without a prefetch. The live
        search is then the fallback -- slow, but correct."""
        from cal_resilience.pipeline import load_substitute_cells

        assert load_substitute_cells(tmp_path / "nope.yaml") == {}
        assert load_substitute_cells(None) == {}

    def test_a_malformed_entry_is_skipped_not_fatal(self, tmp_path) -> None:
        from cal_resilience.pipeline import load_substitute_cells

        path = tmp_path / "c.yaml"
        self._write(
            path,
            {
                "A": {"substitute": {"lat": 1.0}},  # no lon
                "B": {"substitute": {"lat": 2.0, "lon": 3.0}},
                "C": {},
            },
        )
        assert load_substitute_cells(path) == {"B": (2.0, 3.0, "declared")}


class TestSubstituteReachesClimateHazardsOnly:
    """A substituted coordinate must not move the static overlays.

    The first implementation reassigned `facility`, so every hazard saw the
    substitute. That is wrong in a way the climate substitution is not: a ~3 km
    displacement is INSIDE LOCA2's resolution -- the whole justification for the
    cap -- but nowhere near inside the resolution of a FEMA flood zone, a CGS
    landslide polygon or an Alquist-Priolo fault zone, which are parcel-scale.

    Observed on a real run: all four off-grid facilities had their landslide,
    flood and earthquake lookups performed one cell of longitude away from the
    building, and SITE-02 came back susceptibility=moderate off a polygon at a
    point it is not at.
    """

    def test_overlays_see_the_real_coordinate_and_climate_sees_the_substitute(
        self, tmp_path
    ) -> None:
        from cal_resilience.pipeline import _assess_one_facility

        real = (37.7851, -122.3957)
        sub = (37.7851, -122.4270)
        seen: dict[str, tuple[float, float]] = {}

        class _Assessor:
            def __init__(self, hazard_id, sources):
                self.hazard_id = hazard_id
                self.required_sources = sources

            def memo_key(self, facility, detail=None):
                return None

            def assess(self, facility, horizons, detail=None):
                seen[self.hazard_id] = (facility.latitude, facility.longitude)
                raise NotImplementedError  # recorded, then skipped

        sampling: dict[str, object] = {}

        class _Wildfire(_Assessor):
            # climate plus a parcel-scale overlay (the fire hazard zones)
            reads_point_overlays = True

            def assess(self, facility, horizons, detail=None):
                sampling[self.hazard_id] = facility.climate_sampling_point
                return super().assess(facility, horizons, detail)

        assessors = {
            "drought": _Assessor("drought", ["cal_adapt"]),
            "landslides": _Assessor("landslides", ["cgs_landslide"]),
            "wildfire": _Wildfire("wildfire", ["calfire_fhsz", "cal_adapt"]),
        }
        fac = Facility(
            bldg_id="SITE-18",
            bldg_name="Embarcadero",
            address="1 Embarcadero",
            city="San Francisco",
            county="San Francisco",
            latitude=real[0],
            longitude=real[1],
        )

        from cal_resilience.config import HorizonDefinition

        horizons = [
            HorizonDefinition(
                id="baseline",
                label="Baseline",
                start_year=1961,
                end_year=1990,
                scenario="historical",
            )
        ]

        class _Src:
            def has_grid_data(self, *a, **k):
                return False

            def nearest_land_cell(self, *a, **k):
                return (sub[0], sub[1], 3.48)

        with patch("cal_resilience.data_sources.get_source", return_value=_Src()):
            _assess_one_facility(
                fac,
                assessors=assessors,
                hazard_ids=["drought", "landslides", "wildfire"],
                horizon_specs=horizons,
                detail_registry=None,
                enrich_from_spi=False,
                assess_memo={},
            )

        assert seen["drought"] == pytest.approx(sub), "climate must use the substitute"
        assert seen["landslides"] == pytest.approx(
            real
        ), "a parcel-scale overlay must use the building's real coordinate"
        # wildfire: its fire hazard zones stay at the building, its climate moves
        assert seen["wildfire"] == pytest.approx(real)
        assert sampling["wildfire"] == pytest.approx(sub)


class TestOffGridCrosswalk:
    """An analyst must be able to answer "which facilities were off-grid for
    hazard X" from the outputs, not the run log (#210).

    The load-bearing case is the third one: a hazard that could not be assessed
    still gets a row. Dropping it made the facility silently ABSENT for that
    hazard rather than visibly unassessed, which is the #182 shape -- a real
    outcome that looks like nothing happened.
    """

    @staticmethod
    def _fa(bldg_id, sampling, leed, km=None, source=None):
        from cal_resilience.pipeline import FacilityAssessment

        fac = Facility(
            bldg_id=bldg_id,
            bldg_name=bldg_id,
            address="1 Main St",
            city="Town",
            county="Alameda",
            latitude=37.7851,
            longitude=-122.3957,
        )
        return FacilityAssessment(
            facility=fac,
            hazard_results=[],
            leed_row=leed,
            climate_sampling=sampling,
            climate_sampling_km=km or {},
            climate_sampling_source=source or {},
        )

    @staticmethod
    def _na_row():
        return dict.fromkeys(
            [
                "current",
                "service_life",
                "exposure",
                "sensitivity",
                "adaptive_capacity",
                "risk",
                "potential_impact",
            ],
            "NA",
        )

    def test_summary_csv_carries_climate_sampling_per_hazard(self, tmp_path) -> None:
        import csv

        from cal_resilience.pipeline import PortfolioAssessment

        pa = PortfolioAssessment(
            facilities=[
                self._fa(
                    "SITE-18",
                    {"drought": "substitute_cell", "flooding": "n/a"},
                    {"drought": self._na_row(), "flooding": self._na_row()},
                    km={"drought": "3.48"},
                    source={"drought": "nearest_land_cell"},
                )
            ],
            scenario="ssp3-7.0",
            horizons=[],
        )
        out = pa.to_summary_csv(tmp_path / "s.csv")
        rows = list(csv.DictReader(out.open()))
        by_haz = {r["hazard_id"]: r["climate_sampling"] for r in rows}
        assert by_haz["drought"] == "substitute_cell"
        # An affirmative "unaffected", so nobody re-reviews a sound flood result.
        assert by_haz["flooding"] == "n/a"

    def test_the_crosswalk_names_the_affected_hazards(self, tmp_path) -> None:
        import csv

        from cal_resilience.pipeline import OFF_GRID_NO_DATA, PortfolioAssessment

        pa = PortfolioAssessment(
            facilities=[
                self._fa(
                    "SITE-02",
                    {"drought": OFF_GRID_NO_DATA, "wildfire": OFF_GRID_NO_DATA, "flooding": "n/a"},
                    {},
                )
            ],
            scenario="ssp3-7.0",
            horizons=[],
            off_grid=[("SITE-02", "off-grid: no land cell within the cap")],
        )
        rows = list(csv.DictReader(pa.to_off_grid_csv(tmp_path / "og.csv").open()))
        assert len(rows) == 1
        assert rows[0]["resolution"] == "none"
        # only the cal_adapt hazards, not the overlay
        assert rows[0]["hazards_affected"] == "drought;wildfire"

    def test_a_substituted_facility_records_distance_and_how_it_was_chosen(self, tmp_path) -> None:
        import csv

        from cal_resilience.pipeline import PortfolioAssessment

        pa = PortfolioAssessment(
            facilities=[
                self._fa(
                    "SITE-18",
                    {"drought": "substitute_cell"},
                    {},
                    km={"drought": "3.48"},
                    source={"drought": "declared"},
                )
            ],
            scenario="ssp3-7.0",
            horizons=[],
            off_grid=[("SITE-18", "off-grid: using the declared substitute")],
        )
        rows = list(csv.DictReader(pa.to_off_grid_csv(tmp_path / "og.csv").open()))
        assert rows[0]["resolution"] == "declared"
        assert rows[0]["displacement_km"] == "3.48"

    def test_an_empty_crosswalk_is_still_written(self, tmp_path) -> None:
        """A reported zero, not an ambiguous absence."""
        from cal_resilience.pipeline import PortfolioAssessment

        out = PortfolioAssessment(facilities=[], scenario="ssp3-7.0", horizons=[]).to_off_grid_csv(
            tmp_path / "og.csv"
        )
        assert out.exists()
        assert out.read_text().strip().startswith("bldg_id,")


class TestCensusProvenanceBackCompat:
    """A census written before the explicit `source:` field must still report
    the right provenance.

    #213 defaulted a missing `source` to "declared" -- reintroducing, for every
    older file, the exact bug it had just fixed. The information was already
    there: the prefetch has always written `reason: nearest land cell within
    the search cap` for an automatic choice.

    This shape is copied from a real census on the validation box.
    """

    def _write(self, path, body: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)

    def test_reason_supplies_provenance_when_source_is_absent(self, tmp_path) -> None:
        from cal_resilience.pipeline import load_substitute_cells

        p = tmp_path / "c.yaml"
        self._write(
            p,
            "facilities:\n"
            "  SITE-10:\n"
            "    displacement_km: 2.75\n"
            "    reason: nearest land cell within the search cap\n"
            "    substitute: {lat: 37.755665, lon: -122.22165}\n",
        )
        assert load_substitute_cells(p)["SITE-10"][2] == "nearest_land_cell"

    def test_an_explicit_source_wins_over_the_reason_string(self, tmp_path) -> None:
        from cal_resilience.pipeline import load_substitute_cells

        p = tmp_path / "c.yaml"
        self._write(
            p,
            "facilities:\n"
            "  SITE-10:\n"
            "    source: declared\n"
            "    reason: nearest land cell within the search cap\n"
            "    substitute: {lat: 1.0, lon: 2.0}\n",
        )
        assert load_substitute_cells(p)["SITE-10"][2] == "declared"

    def test_neither_field_falls_back_to_declared(self, tmp_path) -> None:
        """A hand-written entry states neither, and a human wrote it."""
        from cal_resilience.pipeline import load_substitute_cells

        p = tmp_path / "c.yaml"
        self._write(
            p,
            "facilities:\n  ZZ-1:\n    substitute: {lat: 1.0, lon: 2.0}\n",
        )
        assert load_substitute_cells(p)["ZZ-1"][2] == "declared"


class TestNfhlOfflineReadiness:
    """flooding must not silently fall through to per-point live FEMA queries.

    FemaNfhlSource inherited is_offline_ready() from the base, which returns
    is_available() -- True whenever live queries are permitted. So it reported
    itself offline-ready with no layer built, and the guard let flooding
    through to one live query per facility. Statewide that is 26,207 requests
    against a federal service, inside the assessment.

    Measured: 142 of 420 facilities lost flooding to `Connection reset by
    peer`, eight of which had scored high the run before.
    """

    def test_no_layer_means_not_offline_ready(self, tmp_path) -> None:
        from cal_resilience.data_sources.fema_nfhl import FemaNfhlSource

        src = FemaNfhlSource(layer_path=tmp_path / "absent.geoparquet")
        assert src.is_offline_ready() is False
        # still *available* -- live query is a legitimate opt-in, just not
        # something a default offline run should be silently doing
        assert src.is_available() is True

    def test_a_present_layer_is_offline_ready(self, tmp_path) -> None:
        from cal_resilience.data_sources.fema_nfhl import FemaNfhlSource

        layer = tmp_path / "nfhl_ca.geoparquet"
        layer.write_bytes(b"")
        assert FemaNfhlSource(layer_path=layer).is_offline_ready() is True

    def test_live_disabled_and_no_layer_is_neither(self, tmp_path) -> None:
        from cal_resilience.data_sources.fema_nfhl import FemaNfhlSource

        src = FemaNfhlSource(layer_path=tmp_path / "absent.geoparquet", allow_live_query=False)
        assert src.is_offline_ready() is False
        assert src.is_available() is False


class TestEveryFailedHazardGetsARow:
    """A hazard that fails must be visibly NA, not silently absent.

    Measured on a real run: a FEMA outage reset 142 connections and the
    workbook came out missing 142 flooding assessments -- eight of which had
    scored HIGH the run before. Nothing in the output said so.

    #210 fixed this for off-grid cal_adapt hazards only. Any other failure
    still vanished.
    """

    def test_a_failed_hazard_is_NA_with_a_reason(self, tmp_path) -> None:
        from cal_resilience.pipeline import _assess_one_facility

        class _Boom:
            required_sources: tuple = ()
            hazard_id = "flooding"

            def memo_key(self, facility, detail=None):
                return None

            def assess(self, facility, horizons, detail=None):
                raise RuntimeError("FEMA NFHL live query failed: Connection reset by peer")

        fac = Facility(
            bldg_id="SITE-13",
            bldg_name="x",
            address="1 Main St",
            city="Town",
            county="Los Angeles",
            latitude=33.9644427,
            longitude=-118.3531245,
        )
        from cal_resilience.config import HorizonDefinition

        out = _assess_one_facility(
            fac,
            assessors={"flooding": _Boom()},
            hazard_ids=["flooding"],
            horizon_specs=[
                HorizonDefinition(
                    id="baseline",
                    label="Baseline",
                    start_year=1961,
                    end_year=1990,
                    scenario="historical",
                )
            ],
            detail_registry=None,
            enrich_from_spi=False,
            assess_memo={},
        )
        a = out.assessment
        assert a is not None
        assert "flooding" in a.leed_row, "a failed hazard must still produce a row"
        assert a.leed_row["flooding"]["current"] == "NA"
        assert "Connection reset" in a.not_assessed["flooding"]

    def test_the_reason_reaches_the_summary_csv(self, tmp_path) -> None:
        import csv

        from cal_resilience.pipeline import FacilityAssessment, PortfolioAssessment

        fac = Facility(
            bldg_id="SITE-13",
            bldg_name="x",
            address="1 Main St",
            city="Town",
            county="Los Angeles",
            latitude=33.9,
            longitude=-118.3,
        )
        na = dict.fromkeys(
            [
                "current",
                "service_life",
                "exposure",
                "sensitivity",
                "adaptive_capacity",
                "risk",
                "potential_impact",
            ],
            "NA",
        )
        pa = PortfolioAssessment(
            facilities=[
                FacilityAssessment(
                    facility=fac,
                    hazard_results=[],
                    leed_row={"flooding": na},
                    not_assessed={"flooding": "FEMA NFHL live query failed"},
                )
            ],
            scenario="ssp3-7.0",
            horizons=[],
        )
        row = next(iter(csv.DictReader(pa.to_summary_csv(tmp_path / "s.csv").open())))
        assert row["current"] == "NA"
        assert "FEMA" in row["not_assessed_reason"]


class TestRunSummaryIsSelfContained:
    """The run log must answer the questions a review actually asks.

    Every question put to a real run in this project turned into a separate
    request for a CSV or a grep over a 130 MB log: how many rows were written,
    which hazards were skipped and why, what the failures actually were, how
    many facilities were off-grid. All of it was already in the assessment
    object; none of it was in the log.
    """

    @staticmethod
    def _pa(**kw):
        from cal_resilience.pipeline import FacilityAssessment, PortfolioAssessment

        row = dict.fromkeys(
            [
                "current",
                "service_life",
                "exposure",
                "sensitivity",
                "adaptive_capacity",
                "risk",
                "potential_impact",
            ],
            "low",
        )
        fas = [
            FacilityAssessment(
                facility=Facility(
                    bldg_id=f"B{i}",
                    bldg_name=f"f{i}",
                    address="1 A St",
                    city="T",
                    county="Alameda",
                    latitude=37.7,
                    longitude=-122.4,
                ),
                hazard_results=[],
                leed_row={"drought": row, "flooding": row},
                climate_sampling={"drought": "own_cell", "flooding": "n/a"},
            )
            for i in range(3)
        ]
        return PortfolioAssessment(facilities=fas, scenario="ssp3-7.0", horizons=[], **kw)

    def test_failures_are_grouped_not_listed(self) -> None:
        """420 identical lines is the shape that made the log unreadable. The
        count is the informative part."""
        pa = self._pa(failures=[(f"B{i}", "flooding", "FEMA reset") for i in range(420)])
        out = pa.run_summary()
        assert "420" in out
        assert out.count("FEMA reset") == 1, "grouped, not repeated per facility"

    def test_a_row_count_mismatch_is_flagged(self) -> None:
        """The check that would have settled 'are we missing rows?' in one look
        instead of three round-trips."""
        pa = self._pa()
        pa.facilities[0].leed_row.pop("flooding")
        out = pa.run_summary()
        assert "EXPECTED" in out

    def test_a_complete_run_is_not_flagged(self) -> None:
        assert "EXPECTED" not in self._pa().run_summary()

    def test_run_level_skips_are_distinguished_from_per_facility(self) -> None:
        pa = self._pa(
            skipped_hazards=[("wildfire_smoke", "not implemented (stub)")],
            failures=[("B1", "sea_level_rise", "EPQS timed out")],
        )
        out = pa.run_summary()
        assert "HAZARDS NOT RUN" in out and "wildfire_smoke" in out
        assert "PER-FACILITY FAILURES" in out and "sea_level_rise" in out

    def test_off_grid_none_is_stated(self) -> None:
        """A reported zero, not an absent section."""
        assert "OFF-GRID: none" in self._pa().run_summary()


class TestStubHazardsAreSkippedOnce:
    """A stub belongs in skipped_hazards, not 420 identical NA rows.

    wildfire_smoke has never been implemented. Before #217 it was dropped
    silently and simply absent from every workbook. #217 made it visible as one
    NA row per facility -- an improvement, but 420 rows saying "stub" (26,207
    statewide) states a run-level fact at per-building grain.

    The hazard does not exist yet. That is one fact, reported once.
    """

    def test_a_stub_is_reported_once_at_run_level(self) -> None:
        from cal_resilience.config import load_config
        from cal_resilience.data_sources import load_builtin_data_sources
        from cal_resilience.hazards import load_builtin_hazards
        from cal_resilience.pipeline import Pipeline

        load_builtin_data_sources()
        load_builtin_hazards()
        hazard_ids, skipped = Pipeline(load_config())._resolve_hazards(None)

        assert "wildfire_smoke" not in hazard_ids, "a stub must not reach the facility loop"
        reasons = dict(skipped)
        assert "wildfire_smoke" in reasons
        assert "stub" in reasons["wildfire_smoke"]

    def test_an_explicit_request_still_runs_it(self) -> None:
        """`--hazard wildfire_smoke` is the caller asking for it on purpose;
        they get the NotImplementedError rather than a silent no-op."""
        from cal_resilience.config import load_config
        from cal_resilience.pipeline import Pipeline

        hazard_ids, skipped = Pipeline(load_config())._resolve_hazards(["wildfire_smoke"])
        assert hazard_ids == ["wildfire_smoke"]
        assert skipped == []

    def test_implemented_hazards_are_untouched(self) -> None:
        from cal_resilience.config import load_config
        from cal_resilience.data_sources import load_builtin_data_sources
        from cal_resilience.hazards import load_builtin_hazards
        from cal_resilience.pipeline import Pipeline

        load_builtin_data_sources()
        load_builtin_hazards()
        hazard_ids, _ = Pipeline(load_config())._resolve_hazards(None)
        assert "drought" in hazard_ids
        assert "earthquake" in hazard_ids


class TestFailureGroupingCollapsesByShape:
    """29 identical failures must render as one line with a count.

    Reasons embed the specifics that make each unique -- coordinates, ids,
    durations. Grouping on the raw string groups nothing: a real run produced 29
    EPQS timeouts and rendered 12 separate lines plus "and 17 more distinct
    reason(s)", which is exactly the noise the grouping exists to remove.
    """

    def test_coordinates_do_not_defeat_grouping(self) -> None:
        from cal_resilience.pipeline import FacilityAssessment, PortfolioAssessment

        fails = [
            (
                f"B{i}",
                "sea_level_rise",
                f"EPQS lookup failed for lat=33.{i}, lon=-118.{i}: timed out",
            )
            for i in range(29)
        ]
        pa = PortfolioAssessment(
            facilities=[
                FacilityAssessment(
                    facility=Facility(
                        bldg_id="B0",
                        bldg_name="x",
                        address="1 A St",
                        city="T",
                        county="Los Angeles",
                        latitude=33.9,
                        longitude=-118.2,
                    ),
                    hazard_results=[],
                    leed_row={"sea_level_rise": {"current": "NA"}},
                )
            ],
            scenario="ssp3-7.0",
            horizons=[],
            failures=fails,
        )
        out = pa.run_summary()
        assert "29" in out
        assert out.count("EPQS lookup failed") == 1, "29 identical failures, one line"
        assert "more distinct reason" not in out

    def test_genuinely_different_reasons_stay_separate(self) -> None:
        """Collapsing must not hide a second, different problem."""
        from cal_resilience.pipeline import _normalise_reason

        assert _normalise_reason("EPQS failed at lat=1.0") == _normalise_reason(
            "EPQS failed at lat=2.5"
        )
        assert _normalise_reason("EPQS failed") != _normalise_reason("FEMA reset by peer")


class TestIndicatorsCsvCarriesTheRawNumbers:
    """The scores alone do not let a reader check the work.

    Every number behind a score already existed on IndicatorResult -- value,
    units, the 17/50/83 and 5/95 brackets, the per-GCM ensemble, the provenance
    dict -- and none of it reached a file. An analyst could see "high" and
    "[low, low, medium]" but not that the drought fraction was 0.479 or the
    ground elevation 0.7 ft. Those lived only in a 130 MB log.
    """

    @staticmethod
    def _pa():
        from cal_resilience.hazards.base import HazardResult, IndicatorResult
        from cal_resilience.pipeline import FacilityAssessment, PortfolioAssessment

        ir = IndicatorResult(
            indicator_name="spei_drought_fraction_12mo",
            horizon_id="end_century",
            value=0.479,
            units="fraction",
            source_metadata={"spei_fit_ok": True, "pet_method": "Hargreaves-Samani"},
            p17=0.31,
            p50=0.479,
            p83=0.62,
            ensemble_size=70,
            ensemble_mean=0.48,
            ensemble_std=0.11,
        )
        hr = HazardResult(
            hazard_id="drought",
            facility_bldg_id="B1",
            current_score="medium",
            service_life_score="high",
            indicator_results=[ir],
            risk_class=1,
            notes="",
        )
        fac = Facility(
            bldg_id="B1",
            bldg_name="x",
            address="1 A St",
            city="T",
            county="Alameda",
            latitude=38.0,
            longitude=-121.0,
        )
        return PortfolioAssessment(
            facilities=[
                FacilityAssessment(
                    facility=fac,
                    hazard_results=[hr],
                    leed_row={},
                    climate_sampling={"drought": "own_cell"},
                )
            ],
            scenario="ssp3-7.0",
            horizons=[],
        )

    def test_the_raw_value_and_brackets_are_written(self, tmp_path) -> None:
        import csv

        rows = list(csv.DictReader(self._pa().to_indicators_csv(tmp_path / "i.csv").open()))
        assert len(rows) == 1
        r = rows[0]
        assert r["indicator_name"] == "spei_drought_fraction_12mo"
        assert float(r["value"]) == pytest.approx(0.479)
        assert r["units"] == "fraction"
        assert float(r["p17"]) == pytest.approx(0.31)
        assert float(r["p83"]) == pytest.approx(0.62)
        assert r["ensemble_size"] == "70"

    def test_provenance_survives_as_parseable_json(self, tmp_path) -> None:
        """Flattening it into a blob would make the provenance unusable -- and
        provenance is the thing a methodology reviewer is actually after."""
        import csv
        import json

        rows = list(csv.DictReader(self._pa().to_indicators_csv(tmp_path / "i.csv").open()))
        meta = json.loads(rows[0]["source_metadata"])
        assert meta["spei_fit_ok"] is True
        assert meta["pet_method"] == "Hargreaves-Samani"

    def test_the_sampling_path_travels_with_the_number(self, tmp_path) -> None:
        import csv

        rows = list(csv.DictReader(self._pa().to_indicators_csv(tmp_path / "i.csv").open()))
        assert rows[0]["climate_sampling"] == "own_cell"
