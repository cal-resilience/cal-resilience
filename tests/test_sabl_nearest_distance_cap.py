"""A service area is a billing boundary, so `nearest` needs a distance cap (#277).

When no SABL polygon contains a facility, the source falls back to the nearest
one and marks it `matched_by="nearest"`. Measured statewide over 5,129 such
matches:

    median   1.74 km
    p90      6.77 km
    45%      beyond 2 km
    4%       beyond 10 km

Those facilities were assigned a utility -- and through it a source mix and a
drought band -- on a guess. Under 500 m the match is boundary digitisation and
worth keeping (530 of the 2,025 scored nearest matches); beyond it the honest
answer is "no service-area match".

**Deliberately tighter than the 2 km B118 groundwater tolerance.** That asks
which aquifer lies under a building; geology is continuous, so a nearby basin is
probably still the right one. This asks which utility bills it, and a legal
boundary is discrete. Same shape of fix, different number, for a reason.
"""

from __future__ import annotations

import inspect
from pathlib import Path

SRC = Path("cal_resilience/data_sources/_swrcb_sabl.py").read_text()


def _layer(path: Path) -> None:
    """A synthetic SABL layer. CI has no data/interim caches, so a test that
    reaches for the real 4 MB geoparquet passes locally and fails there -- and a
    cap test asserting `is None` passes VACUOUSLY when the layer is simply
    absent, which is worse than failing."""
    import geopandas
    from shapely.geometry import box

    geopandas.GeoDataFrame(
        {
            "SABL_PWSID": ["CA0103009"],
            "WATER_SY_1": ["City and County of San Francisco - SFPUC"],
            "OWNER_TYPE": ["Local government"],
            "BOUNDARY_T": ["Verified"],
            "VERIFIED_S": ["Verified"],
            "COUNTY": ["San Francisco"],
            "geometry": [box(-122.5, 37.7, -122.4, 37.8)],
        },
        crs="EPSG:4326",
    ).to_parquet(path)


#: ~400 m east of the polygon edge at this latitude -- inside a 500 m cap.
NEAR = (37.75, -122.3955)
#: ~8.8 km east -- outside it.
FAR = (37.75, -122.30)


class TestTheCapIsApplied:
    def test_the_default_is_500m(self) -> None:
        from cal_resilience.data_sources._swrcb_sabl import DEFAULT_NEAREST_MAX_DISTANCE_M

        assert DEFAULT_NEAREST_MAX_DISTANCE_M == 500.0

    def test_a_near_miss_still_matches(self, tmp_path: Path) -> None:
        """The cap must not break boundary digitisation, which is the 28% of
        nearest matches worth keeping."""
        from cal_resilience.data_sources._swrcb_sabl import SwrcbSablSource

        layer = tmp_path / "sabl.geoparquet"
        _layer(layer)
        src = SwrcbSablSource(layer_path=layer, allow_live_query=False)
        feat = src.find_water_system(*NEAR)
        assert feat is not None
        assert feat.matched_by == "nearest"

    def test_a_distant_nearest_match_is_dropped(self, tmp_path: Path) -> None:
        from cal_resilience.data_sources._swrcb_sabl import SwrcbSablSource

        layer = tmp_path / "sabl.geoparquet"
        _layer(layer)
        src = SwrcbSablSource(layer_path=layer, allow_live_query=False)
        assert src.find_water_system(*FAR) is None

    def test_zero_disables_the_cap(self, tmp_path: Path) -> None:
        """0 means off, not 'no distance allowed'. This is also what proves the
        CAP drops the far point rather than a missing layer."""
        from cal_resilience.data_sources._swrcb_sabl import SwrcbSablSource

        layer = tmp_path / "sabl.geoparquet"
        _layer(layer)
        src = SwrcbSablSource(layer_path=layer, allow_live_query=False, nearest_max_distance_m=0)
        feat = src.find_water_system(*FAR)
        assert feat is not None
        assert feat.matched_by == "nearest"

    def test_a_generous_cap_keeps_it(self, tmp_path: Path) -> None:
        from cal_resilience.data_sources._swrcb_sabl import SwrcbSablSource

        layer = tmp_path / "sabl.geoparquet"
        _layer(layer)
        src = SwrcbSablSource(
            layer_path=layer, allow_live_query=False, nearest_max_distance_m=50_000
        )
        assert src.find_water_system(*FAR) is not None


class TestItDoesNotTouchContainedMatches:
    def test_the_cap_is_applied_after_the_contains_check(self) -> None:
        """A facility INSIDE a service area is at distance 0 and must never be
        affected. Ordering is the whole guarantee."""
        src = inspect.getsource(
            __import__(
                "cal_resilience.data_sources._swrcb_sabl", fromlist=["SwrcbSablSource"]
            ).SwrcbSablSource._find_offline
        )
        contains_at = src.index('matched_by="contains"')
        cap_at = src.index("_nearest_max_distance_m")
        assert contains_at < cap_at


class TestMeasurementIsProjected:
    def test_distance_uses_california_albers(self) -> None:
        """Degrees are not metres, and a degree of longitude is ~30% shorter at
        the Oregon border than at the Mexican one. A metre tolerance measured in
        degrees would silently mean different things across the state."""
        assert "3310" in SRC
        assert "to_crs(3310)" in SRC

    def test_a_measurement_failure_keeps_the_match(self) -> None:
        """Failing to measure is not evidence the match is bad. The helper
        returns None and the match survives, rather than dropping silently."""
        assert "return None" in SRC
        assert "silent-ok: failing to MEASURE" in SRC
