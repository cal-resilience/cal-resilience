"""Unit tests for :mod:`cal_resilience.data_sources.cgs_landslide`.

Mocks urllib so the fast suite never hits the CGS REST endpoint. The
slow integration test (real network calls) is marked ``slow`` and only
runs when explicitly requested.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from cal_resilience.data_sources.cgs_landslide import (
    CgsLandslideSource,
    class_value_to_label,
)


class TestClassMapping:
    @pytest.mark.parametrize(
        "value,expected",
        [
            (0, "low"),
            (1, "low"),
            (2, "low"),
            (3, "moderate"),
            (5, "moderate"),
            (6, "high"),
            (8, "high"),
            (9, "very_high"),
            (10, "very_high"),
        ],
    )
    def test_value_to_label(self, value: int, expected: str) -> None:
        assert class_value_to_label(value) == expected

    def test_out_of_range_raises(self) -> None:
        with pytest.raises(ValueError):
            class_value_to_label(-1)
        with pytest.raises(ValueError):
            class_value_to_label(11)


class TestIdentifyFallback:
    def _patched_urlopen(self, payload: dict):
        class _Resp:
            def __init__(self, body: bytes) -> None:
                self._body = body

            def read(self) -> bytes:
                return self._body

            def __enter__(self) -> _Resp:
                return self

            def __exit__(self, *args: object) -> None:
                return None

        return patch(
            "urllib.request.urlopen",
            return_value=_Resp(json.dumps(payload).encode("utf-8")),
        )

    def test_identify_returns_class_value(self, tmp_path: Path) -> None:
        cache = tmp_path / "c.json"
        src = CgsLandslideSource(raster_path=None, identify_cache_path=cache)
        payload = {
            "results": [
                {
                    "attributes": {
                        "Raster.Value": "10",
                        "UniqueValue.Pixel Value": "10",
                    }
                }
            ]
        }
        with self._patched_urlopen(payload):
            assert src.class_value(35.8678, -121.4327) == 10
            assert src.classify(35.8678, -121.4327) == "very_high"

    def test_identify_uses_point_centered_mapextent(self, tmp_path: Path) -> None:
        """The identify request must use a small extent centered on the point,
        not the fixed statewide extent (~2 km/pixel). Issue #36."""
        import urllib.parse

        cache = tmp_path / "c.json"
        src = CgsLandslideSource(raster_path=None, identify_cache_path=cache)
        payload = {
            "results": [{"attributes": {"Raster.Value": "1", "UniqueValue.Pixel Value": "1"}}]
        }

        class _Resp:
            def read(self) -> bytes:
                return json.dumps(payload).encode("utf-8")

            def __enter__(self) -> _Resp:
                return self

            def __exit__(self, *args: object) -> None:
                return None

        captured: dict[str, str] = {}

        def fake_urlopen(req, timeout=None):  # type: ignore[no-untyped-def]
            captured["url"] = req.full_url
            return _Resp()

        lat, lon = 35.8678, -121.4327
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            src.class_value(lat, lon)

        qs = urllib.parse.parse_qs(urllib.parse.urlparse(captured["url"]).query)
        map_extent = qs["mapExtent"][0]
        assert map_extent != "-125,32,-114,42"  # not the statewide default
        xmin, ymin, xmax, ymax = (float(v) for v in map_extent.split(","))
        assert xmin < lon < xmax and ymin < lat < ymax  # centered on the point
        assert (xmax - xmin) < 0.05 and (ymax - ymin) < 0.05  # small, fine-resolution

    def test_identify_caches_results(self, tmp_path: Path) -> None:
        cache = tmp_path / "c.json"
        src = CgsLandslideSource(raster_path=None, identify_cache_path=cache)
        payload = {"results": [{"attributes": {"Raster.Value": "5"}}]}
        with self._patched_urlopen(payload):
            assert src.class_value(35.8, -121.4) == 5
        # Second call should hit the cache, even if the network mock
        # is gone.
        assert src.class_value(35.8, -121.4) == 5
        assert cache.exists()

    def test_no_results_treated_as_low(self, tmp_path: Path) -> None:
        cache = tmp_path / "c.json"
        src = CgsLandslideSource(raster_path=None, identify_cache_path=cache)
        with self._patched_urlopen({"results": []}):
            # A point off-raster (e.g. ocean) returns 0/low rather than raising.
            assert src.class_value(40.0, -130.0) == 0
            assert src.classify(40.0, -130.0) == "low"

    def test_unreachable_raises_runtime_error(self, tmp_path: Path) -> None:
        import urllib.error

        cache = tmp_path / "c.json"
        src = CgsLandslideSource(raster_path=None, identify_cache_path=cache)
        with (
            patch(
                "urllib.request.urlopen",
                side_effect=urllib.error.URLError("network down"),
            ),
            pytest.raises(RuntimeError, match="CGS MS58 identify failed"),
        ):
            src.class_value(37.0, -122.0)


class TestDescribe:
    def test_describe_carries_vintage(self) -> None:
        src = CgsLandslideSource(raster_path=None, identify_cache_path=None)
        meta = src.describe()
        assert meta["source_metadata_key"] == "cgs_landslide_ms58"
        assert "2011" in meta["vintage"]
        assert "0" in meta["scale_classes"]


@pytest.mark.slow
class TestLiveIdentify:
    """Live REST-endpoint sanity check; deselected by default."""

    def test_big_sur_mud_creek_is_very_high(self, tmp_path: Path) -> None:
        # Mud Creek (the 2017 Big Sur slide that closed Highway 1) is
        # textbook class-10 territory.
        src = CgsLandslideSource(raster_path=None, identify_cache_path=tmp_path / "c.json")
        assert src.classify(35.8678, -121.4327) == "very_high"

    def test_sacramento_is_low(self, tmp_path: Path) -> None:
        src = CgsLandslideSource(raster_path=None, identify_cache_path=tmp_path / "c.json")
        assert src.classify(38.5460, -121.3406) == "low"
