"""The nearest-basin fallback is a curation aid, not a resolution path (#279).

A SABL service-area centroid can fall just outside its own B118 basin as a
centroid artefact: Cal Poly Pomona is 75 m from San Gabriel Valley, Atascadero
State Hospital 352 m from Salinas Valley. Those are unambiguous. Past roughly
2 km the misses stop being artefacts and start being real hard-rock systems
adjacent to an alluvial basin they do not pump -- CSP Bodie is 7.6 km from the
nearest basin and pumps neither.

The danger is not the fallback; it is the fallback becoming invisible. These
tests pin the two properties that keep it honest: it never changes what
`basin_at` and `groundwater_band` answer, and it is off unless asked for.
"""

from __future__ import annotations

import inspect
from pathlib import Path

SGMA_SRC = Path("cal_resilience/data_sources/_dwr_sgma.py").read_text()
ENRICH_SRC = Path("scripts/enrich_groundwater_basins.py").read_text()


class TestItDoesNotLeakIntoScoring:
    def test_basin_at_does_not_call_nearest(self) -> None:
        """`basin_at` answers "which basin is this point IN". Outside a
        delineated basin the honest answer is None. Folding a nearest-neighbour
        fallback in would silently give every hard-rock facility a neighbouring
        basin's band."""
        from cal_resilience.data_sources._dwr_sgma import DwrSgmaSource

        src = inspect.getsource(DwrSgmaSource.basin_at)
        assert "nearest" not in src

    def test_groundwater_band_does_not_call_nearest(self) -> None:
        from cal_resilience.data_sources._dwr_sgma import DwrSgmaSource

        src = inspect.getsource(DwrSgmaSource.groundwater_band)
        assert "nearest" not in src

    def test_zero_tolerance_returns_nothing(self) -> None:
        """The flag defaults to 0 and 0 must mean off, not "unbounded"."""
        from cal_resilience.data_sources._dwr_sgma import DwrSgmaSource

        src = inspect.getsource(DwrSgmaSource.nearest_basin)
        assert "if max_distance_m <= 0:" in src
        assert "return None" in src


class TestTheEnricherKeepsItVisible:
    def test_the_flag_defaults_off(self) -> None:
        assert "default=0.0," in ENRICH_SRC

    def test_a_nearest_hit_gets_a_distinct_status(self) -> None:
        """It must not be indistinguishable from a clean point-in-polygon
        resolution in the report a reviewer reads."""
        assert 'f"nearest_b118:{distance_m:.0f}m"' in ENRICH_SRC
        assert '"resolved"' in ENRICH_SRC

    def test_the_summary_flags_rows_needing_review(self) -> None:
        assert "REVIEW EACH BEFORE PROMOTING" in ENRICH_SRC


class TestDistanceIsProjected:
    def test_it_reprojects_before_measuring(self) -> None:
        """Degrees are not metres, and the error grows with latitude. A
        tolerance expressed in metres has to be measured in a projected CRS --
        EPSG:3310 is California Albers."""
        from cal_resilience.data_sources._dwr_sgma import DwrSgmaSource

        src = inspect.getsource(DwrSgmaSource.nearest_basin)
        assert "3310" in src
        assert "to_crs" in src
