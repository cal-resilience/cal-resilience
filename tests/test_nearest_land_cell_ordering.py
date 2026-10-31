"""Which neighbour `nearest_land_cell` picks, and how ties resolve (#199).

The search is ring by ring but exhaustive *within* a ring: every candidate on
the perimeter is measured and the closest wins. At California latitudes that
ordering is fixed by geometry, because 1/32 degree of longitude is shorter on
the ground than 1/32 degree of latitude -- E/W beats N/S beats diagonal.

East and west are therefore ALWAYS exactly equidistant, as are north and south,
and the comparison in the implementation is strict (`<`), so the first candidate
the loop visits wins. The loop runs `di` south-to-north outside `dj`
west-to-east, giving SW, S, SE, W, E, NW, N, NE -- so **west beats east and
south beats north**.

That is arbitrary. It follows from loop order, not from any claim that the
western cell represents the site better. These tests exist because the
behaviour is arbitrary: it is deterministic and reproducible, which is what
matters, and it must not drift silently in a refactor. If someone changes the
ordering deliberately, this file should fail and be updated in the same commit
-- every already-published substituted facility moves with it.

The source is stubbed rather than driven off the real cache: the question is
purely which candidate the search prefers, and a cache-backed test would be
answering a different one (and would pass vacuously wherever the cache is
absent, the failure #298 had to fix).
"""

from __future__ import annotations

import pytest

from cal_resilience.data_sources.cal_adapt import (
    LOCA2_CELL_DEG,
    CalAdaptSource,
)

# Mid-California, where cos(lat) ~ 0.80.
LAT, LON = 36.6332, -121.9348
PROBE = dict(scenario="historical", start_year=1961, end_year=1990)


def _source_with_land_at(offsets: set[tuple[int, int]]) -> CalAdaptSource:
    """A source whose only cells with data are at the given (di, dj) offsets."""
    src = CalAdaptSource.__new__(CalAdaptSource)

    def has_grid_data(lat: float, lon: float, **kw: object) -> bool:
        di = round((lat - LAT) / LOCA2_CELL_DEG)
        dj = round((lon - LON) / LOCA2_CELL_DEG)
        return (di, dj) in offsets

    src.has_grid_data = has_grid_data  # type: ignore[method-assign]
    return src


def _offset_of(result: tuple[float, float, float]) -> tuple[int, int]:
    return (
        round((result[0] - LAT) / LOCA2_CELL_DEG),
        round((result[1] - LON) / LOCA2_CELL_DEG),
    )


class TestGeometryDecidesTheOrder:
    @pytest.mark.parametrize(
        "available, expected, why",
        [
            ({(0, -1), (-1, 0)}, (0, -1), "W beats S: 2.79 km vs 3.48 km"),
            ({(0, 1), (1, 0)}, (0, 1), "E beats N"),
            ({(-1, 0), (-1, -1)}, (-1, 0), "S beats SW: 3.48 km vs 4.46 km"),
            ({(0, 1), (-1, -1)}, (0, 1), "E beats SW even though SW is visited first"),
        ],
    )
    def test_the_closer_candidate_wins_regardless_of_visit_order(
        self, available, expected, why
    ) -> None:
        got = _source_with_land_at(available).nearest_land_cell(LAT, LON, **PROBE)
        assert got is not None
        assert _offset_of(got) == expected, why

    def test_the_ring_is_searched_exhaustively_not_first_hit(self) -> None:
        """SW is visited first but E is closer. A first-hit search returns SW."""
        got = _source_with_land_at({(-1, -1), (0, 1)}).nearest_land_cell(LAT, LON, **PROBE)
        assert got is not None
        assert _offset_of(got) == (0, 1)
        assert got[2] == pytest.approx(2.79, abs=0.05)

    def test_east_west_really_are_shorter_than_north_south_here(self) -> None:
        """The premise the whole ordering rests on. It is a property of
        California's latitudes, not of the grid."""
        e = _source_with_land_at({(0, 1)}).nearest_land_cell(LAT, LON, **PROBE)
        n = _source_with_land_at({(1, 0)}).nearest_land_cell(LAT, LON, **PROBE)
        assert e is not None and n is not None
        assert e[2] < n[2]


class TestTiesResolveByIterationOrder:
    """Documented, not endorsed. See the module docstring."""

    def test_west_wins_an_exact_tie_with_east(self) -> None:
        got = _source_with_land_at({(0, -1), (0, 1)}).nearest_land_cell(LAT, LON, **PROBE)
        assert got is not None
        assert _offset_of(got) == (0, -1), "west is visited first and the comparison is strict"

    def test_south_wins_an_exact_tie_with_north(self) -> None:
        got = _source_with_land_at({(-1, 0), (1, 0)}).nearest_land_cell(LAT, LON, **PROBE)
        assert got is not None
        assert _offset_of(got) == (-1, 0)

    def test_the_tie_is_exact_not_approximate(self) -> None:
        """If E and W differed even slightly the tie-break would never fire and
        this whole class would be testing nothing."""
        w = _source_with_land_at({(0, -1)}).nearest_land_cell(LAT, LON, **PROBE)
        e = _source_with_land_at({(0, 1)}).nearest_land_cell(LAT, LON, **PROBE)
        assert w is not None and e is not None
        assert w[2] == e[2]


class TestTheCapStillRefuses:
    def test_nothing_in_range_returns_none(self) -> None:
        assert _source_with_land_at(set()).nearest_land_cell(LAT, LON, **PROBE) is None

    def test_a_ring_two_cell_is_out_of_reach_by_default(self) -> None:
        """max_rings defaults to 1, so the cap and the search radius are the
        same thing. A Catalina-like site must refuse, not reach further."""
        assert _source_with_land_at({(0, -2)}).nearest_land_cell(LAT, LON, **PROBE) is None

    def test_ring_two_cannot_beat_ring_one_at_these_latitudes(self) -> None:
        """Why the early return is sound: ring 2's closest candidate (5.48 km)
        is beyond ring 1's farthest (4.54 km). This rests on the grid's aspect
        ratio, so it is asserted rather than assumed."""
        far = _source_with_land_at({(0, -2)}).nearest_land_cell(LAT, LON, max_rings=2, **PROBE)
        diag = _source_with_land_at({(-1, -1)}).nearest_land_cell(LAT, LON, **PROBE)
        assert far is not None and diag is not None
        assert diag[2] < far[2]
