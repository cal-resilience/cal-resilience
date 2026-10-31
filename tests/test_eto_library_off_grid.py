"""The ETo library samples coastal stations from their substitute cell (#300).

A CIMIS station on a pier or a spit snaps to a LOCA2 cell that is entirely
ocean, and an ocean cell carries no data at all. The framework's answer is the
capped nearest-land-cell substitution in ``off_grid_facilities.md``: the
prefetch warms the substitute and records the choice in
``data/interim/off_grid_substitutes.yaml`` so everything downstream samples the
cell that was actually warmed.

The first full build did not read that census. It snapped each station's own
coordinate, looked for a cache entry at a cell nobody had warmed, found none,
and dropped the station -- 4 of 261, all coastal, with their data sitting on
disk at the substitute cell the whole time.

These tests use a synthetic census in ``tmp_path`` rather than the real file.
The real one is an optional artefact that CI does not have, and a test that
asserts a negative against an absent input passes while testing nothing -- the
failure mode #298 had to fix in the SABL cap tests.
"""

from __future__ import annotations

import importlib.util
import pathlib

import pandas as pd
import pytest
import yaml

SPEC = importlib.util.spec_from_file_location("bel", "scripts/build_eto_library.py")
bel = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(bel)


@pytest.fixture
def stations() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "station": [1, 157, 193],
            "name": ["Fresno", "Point San Pedro", "Pacific Grove"],
            "county": ["Fresno", "Marin", "Monterey"],
            "lat": [36.814, 37.9955, 36.6332],
            "lon": [-119.732, -122.4677, -121.9348],
            "elev_m": [340.0, 5.0, 12.0],
        }
    )


@pytest.fixture
def census(tmp_path: pathlib.Path) -> pathlib.Path:
    path = tmp_path / "off_grid_substitutes.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "generated_at": "2026-09-18T16:32:55",
                "probe_spec": {
                    "variable": "tasmax",
                    "scenario": "historical",
                    "years": [1961, 1990],
                },
                "facilities": {
                    "CIMIS-157": {
                        "original_lat": 37.9955,
                        "original_lon": -122.4677,
                        "substitute": {"lat": 37.9955, "lon": -122.4989},
                        "displacement_km": 2.74,
                        "source": "nearest_land_cell",
                        "reason": "nearest land cell within the search cap",
                    },
                    "CIMIS-193": {
                        "original_lat": 36.6332,
                        "original_lon": -121.9348,
                        "substitute": {"lat": 36.6020, "lon": -121.9348},
                        "displacement_km": 3.48,
                        "source": "nearest_land_cell",
                        "reason": "nearest land cell within the search cap",
                    },
                    # The unresolved half of the census: no land cell in range.
                    "CIMIS-999": {
                        "original_lat": 33.0,
                        "original_lon": -119.5,
                        "substitute": None,
                        "reason": "no land cell within the search cap",
                    },
                },
            }
        )
    )
    return path


class TestTheSubstitutionIsApplied:
    def test_a_substituted_station_samples_the_land_cell(self, stations, census) -> None:
        out = bel._apply_substitutes(stations, bel._substitutes(census))
        row = out[out.station == 157].iloc[0]
        assert (row.sample_lat, row.sample_lon) == (37.9955, -122.4989)
        assert row.off_grid_substituted is True or bool(row.off_grid_substituted)
        assert row.substitute_displacement_km == pytest.approx(2.74)
        assert row.substitute_source == "nearest_land_cell"

    def test_an_on_grid_station_is_untouched(self, stations, census) -> None:
        out = bel._apply_substitutes(stations, bel._substitutes(census))
        row = out[out.station == 1].iloc[0]
        assert (row.sample_lat, row.sample_lon) == (row.lat, row.lon)
        assert not row.off_grid_substituted
        # pandas coerces the column to float once any row carries a distance,
        # so "no substitution" reads as NaN here and as an empty CSV cell.
        assert pd.isna(row.substitute_displacement_km)

    def test_the_true_coordinate_survives_as_identity(self, stations, census) -> None:
        """A user joining this dataset to a CIMIS station list must not find a
        coordinate that moved."""
        out = bel._apply_substitutes(stations, bel._substitutes(census))
        row = out[out.station == 157].iloc[0]
        assert (row.lat, row.lon) == (37.9955, -122.4677)
        assert (row.sample_lat, row.sample_lon) != (row.lat, row.lon)

    def test_elevation_is_not_moved_to_the_substitute_cell(self, stations, census) -> None:
        """Elevation enters Penman-Monteith through atmospheric pressure and is
        a property of the station, not of the cell that supplied the weather."""
        out = bel._apply_substitutes(stations, bel._substitutes(census))
        assert out[out.station == 157].iloc[0].elev_m == 5.0
        assert out[out.station == 193].iloc[0].elev_m == 12.0

    def test_an_unresolved_entry_is_not_a_substitution(self, stations, census) -> None:
        """``substitute: null`` is the half of the census with no land cell in
        range. Those stay off-grid, exactly as if unlisted."""
        subs = bel._substitutes(census)
        assert "CIMIS-999" not in subs
        assert {"CIMIS-157", "CIMIS-193"} == set(subs)


class TestItDegradesHonestly:
    def test_a_missing_census_substitutes_nothing(self, stations, tmp_path) -> None:
        out = bel._apply_substitutes(stations, bel._substitutes(tmp_path / "absent.yaml"))
        assert not out.off_grid_substituted.any()
        # And still produces the sampling columns, so the caller needs no branch.
        assert (out.sample_lat == out.lat).all()
        assert (out.sample_lon == out.lon).all()

    def test_none_disables_it(self, stations) -> None:
        out = bel._apply_substitutes(stations, bel._substitutes(None))
        assert (out.sample_lat == out.lat).all()


class TestTheGateAndTheFetchAgree:
    """Both must read the SAMPLING coordinate. If the gate reads one cell and
    the fetch another, the build passes the gate and then live-downloads."""

    def test_the_cache_gate_reads_the_sampling_coordinate(self) -> None:
        src = pathlib.Path("scripts/build_eto_library.py").read_text()
        assert "_cached(src, v, sc, y0, y1, r.sample_lat, r.sample_lon)" in src
        assert "_cached(src, v, sc, y0, y1, r.lat, r.lon)" not in src

    def test_the_fetch_reads_the_sampling_coordinate(self) -> None:
        src = pathlib.Path("scripts/build_eto_library.py").read_text()
        assert "float(r.sample_lat)" in src
        assert "float(r.sample_lon)" in src

    def test_the_coordinate_resolver_is_shared_with_the_pipeline(self) -> None:
        """Not a private re-parse. The prefetch, the assessment and this script
        must agree on which cell a coastal station is sampled from."""
        import inspect

        assert "load_substitute_cells" in inspect.getsource(bel._substitutes)


class TestProvenanceReachesTheOutput:
    def test_the_common_row_carries_the_substitution_fields(self) -> None:
        src = pathlib.Path("scripts/build_eto_library.py").read_text()
        for field in (
            '"sample_lat"',
            '"sample_lon"',
            '"off_grid_substituted"',
            '"substitute_displacement_km"',
            '"substitute_source"',
        ):
            assert field in src, f"{field} never reaches the output rows"

    def test_a_consumer_can_recover_the_strict_subset(self, stations, census) -> None:
        """`off_grid_substituted == False` must give back exactly the stations
        a run without the census would have produced."""
        out = bel._apply_substitutes(stations, bel._substitutes(census))
        strict = out[~out.off_grid_substituted]
        assert set(strict.station) == {1}
