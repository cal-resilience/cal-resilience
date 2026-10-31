"""Tests for the USGS NLDI adapter (proposal 0008 A3, #110)."""

from __future__ import annotations

import pytest

from cal_resilience.data_sources._usgs_nldi import UsgsNldiSource


class _StubNldi(UsgsNldiSource):
    """Serve canned NLDI responses keyed by URL fragment."""

    def __init__(self, responses: dict[str, dict | None]):
        super().__init__()
        self._responses = responses

    def _get(self, url: str) -> dict | None:  # type: ignore[override]
        for frag, resp in self._responses.items():
            if frag in url:
                return resp
        return None


def _comid_resp(comid: int) -> dict:
    return {"features": [{"properties": {"comid": comid}}]}


def _sites_resp(*idents: str) -> dict:
    return {"features": [{"properties": {"identifier": i}} for i in idents]}


@pytest.fixture()
def nldi() -> _StubNldi:
    return _StubNldi(
        {
            "comid/position": _comid_resp(948021150),
            "navigation/UM/nwissite": _sites_resp(
                "USGS-384420121091101", "USGS-11446500", "USGS-11446400"
            ),
            "/basin": {"features": [{"geometry": {"type": "Polygon", "coordinates": []}}]},
        }
    )


def test_comid_at(nldi: _StubNldi) -> None:
    assert nldi.comid_at(38.63, -121.23) == 948021150


def test_upstream_sites_strip_prefix(nldi: _StubNldi) -> None:
    sites = nldi.upstream_usgs_sites(948021150)
    assert "11446500" in sites and "USGS-11446500" not in sites


def test_nearest_noah_gage_matches_gage_set(nldi: _StubNldi) -> None:
    # 11446500 is in the (stubbed) Noah-MP GageID set -> resolved.
    gage = nldi.nearest_noah_gage(38.63, -121.23, {"11446500", "FOL", "TLG"})
    assert gage == "11446500"


def test_nearest_noah_gage_none_when_no_match(nldi: _StubNldi) -> None:
    # A distant-aqueduct utility: upstream local sites don't include the source
    # basin -> None (caller must NOT read this as "no surface supply").
    assert nldi.nearest_noah_gage(38.63, -121.23, {"OwensRiver", "MtnBishop"}) is None


def test_upstream_basin_geometry(nldi: _StubNldi) -> None:
    geom = nldi.upstream_basin(948021150)
    assert geom is not None and geom["type"] == "Polygon"


def test_comid_none_when_no_flowline() -> None:
    src = _StubNldi({"comid/position": {"features": []}})
    assert src.comid_at(0.0, 0.0) is None
    assert src.nearest_noah_gage(0.0, 0.0, {"FOL"}) is None


def test_memoization_avoids_refetch(nldi: _StubNldi) -> None:
    nldi.comid_at(38.63, -121.23)
    assert (round(38.63, 6), round(-121.23, 6)) in nldi._comid_memo


def test_live_disabled_raises() -> None:
    with pytest.raises(RuntimeError, match="live query is disabled"):
        UsgsNldiSource(allow_live_query=False).comid_at(38.0, -121.0)


def test_describe_serialisable(nldi: _StubNldi) -> None:
    import json

    json.dumps(nldi.describe())
