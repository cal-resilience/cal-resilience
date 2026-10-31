"""Tests for the FEMA NFHL data adapter.

Fast suite: tests the live-REST fallback path with mocked urllib.

Slow suite: opens the cached California GeoParquet and verifies
known-good reference points classify correctly. Skipped unless the
parquet is on disk and ``-m slow`` is passed.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from cal_resilience.data_sources.fema_nfhl import (
    DEFAULT_LAYER_PATH,
    FemaNfhlSource,
)


class TestLiveRestFallback:
    """Mocked urllib responses for the live-REST query path."""

    def _patched_response(self, payload: dict):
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

    def test_live_returns_attribute(self, tmp_path: Path) -> None:
        src = FemaNfhlSource(layer_path=tmp_path / "missing.parquet", allow_live_query=True)
        with self._patched_response({"features": [{"attributes": {"FLD_ZONE": "AE"}}]}):
            assert src.classify(38.42, -121.60) == "AE"

    def test_live_no_features_returns_x(self, tmp_path: Path) -> None:
        src = FemaNfhlSource(layer_path=tmp_path / "missing.parquet", allow_live_query=True)
        with self._patched_response({"features": []}):
            assert src.classify(38.58, -121.49) == "X"

    def test_live_disabled_returns_x(self, tmp_path: Path) -> None:
        src = FemaNfhlSource(layer_path=tmp_path / "missing.parquet", allow_live_query=False)
        # No mock; the source should not even attempt the network.
        assert src.classify(38.58, -121.49) == "X"

    def test_live_network_error_raises_not_x(self, tmp_path: Path) -> None:
        """A transient live-query failure must raise, not silently score the
        facility as zone X (=> flood low). Issue #33."""
        src = FemaNfhlSource(layer_path=tmp_path / "missing.parquet", allow_live_query=True)
        with (
            patch("urllib.request.urlopen", side_effect=OSError("connection refused")),
            pytest.raises(RuntimeError, match="FEMA NFHL live query failed"),
        ):
            src.classify(38.42, -121.60)

    def test_live_error_body_raises(self, tmp_path: Path) -> None:
        """ArcGIS returns HTTP 200 with an {'error': ...} body on server-side
        failures; that must raise, not be read as 'no flood zone'. Issue #33."""
        src = FemaNfhlSource(layer_path=tmp_path / "missing.parquet", allow_live_query=True)
        with (
            self._patched_response({"error": {"code": 500, "message": "boom"}}),
            pytest.raises(RuntimeError, match="service error"),
        ):
            src.classify(38.42, -121.60)


@pytest.mark.slow
class TestOfflineParquetReferencePoints:
    """Five known California reference points classify against the cached GeoParquet.

    The reference points are centroids of actual polygons in the v0.1
    California SFHA GeoParquet (sampled at acquisition time). The slow
    marker keeps the fast suite offline.

    Skipped if the parquet is not present on disk.
    """

    @pytest.fixture(autouse=True)
    def _require_parquet(self) -> None:
        if not DEFAULT_LAYER_PATH.exists():
            pytest.skip(f"FEMA NFHL parquet missing at {DEFAULT_LAYER_PATH}")

    @pytest.mark.parametrize(
        "name,lat,lon,expected",
        [
            ("VE polygon near Newport Beach", 33.59107, -117.87582, "VE"),
            ("VE polygon near Stinson Beach", 37.90042, -122.65119, "VE"),
            ("A polygon in Sacramento basin", 38.42565, -121.60973, "A"),
            ("A polygon near LA River corridor", 33.84468, -118.28224, "A"),
            ("Sacramento State Capitol (inland)", 38.5766, -121.4944, "X"),
        ],
    )
    def test_reference_point_classifies(
        self, name: str, lat: float, lon: float, expected: str
    ) -> None:
        src = FemaNfhlSource(allow_live_query=False)
        assert src.classify(lat, lon) == expected, name
