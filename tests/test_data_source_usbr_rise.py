"""Tests for the USBR RISE CVP-context adapter (v0.4, R9 #106)."""

from __future__ import annotations

import pytest

from cal_resilience.data_sources._usbr_rise import RISE_ACCEPT, UsbrRiseSource


class _StubRise(UsbrRiseSource):
    def __init__(self, responses: dict[str, dict]):
        super().__init__()
        self._responses = responses  # path-fragment -> payload

    def _get(self, path):  # type: ignore[override]
        for frag, resp in self._responses.items():
            if frag in path:
                return resp
        return None


def _catalog(*items):
    return {"data": [{"attributes": {"_id": i, "itemTitle": t}} for i, t in items]}


def _results(*pairs):
    return {"data": [{"attributes": {"dateTime": d, "result": v}} for d, v in pairs]}


@pytest.fixture()
def rise() -> _StubRise:
    return _StubRise(
        {
            "/catalog-item": _catalog((10787, "Shasta Lake Daily Storage-af"), (10788, "x")),
            "/result?itemId=10787": _results(("2026-07-25", "3200000"), ("2026-07-24", None)),
        }
    )


def test_search_items(rise: _StubRise) -> None:
    items = rise.search_items("Shasta storage")
    assert items[0].item_id == 10787 and "Shasta" in items[0].title


def test_results_parses(rise: _StubRise) -> None:
    res = rise.results(10787)
    assert res[0].date == "2026-07-25" and res[0].value == pytest.approx(3200000.0)
    assert res[1].value is None


def test_latest_result_skips_nulls(rise: _StubRise) -> None:
    r = rise.latest_result(10787)
    assert r is not None and r.value == pytest.approx(3200000.0)


def test_latest_result_none_when_empty() -> None:
    r = _StubRise({"/result?itemId=999": {"data": []}}).latest_result(999)
    assert r is None


def test_accept_header_documented() -> None:
    assert RISE_ACCEPT == "application/vnd.api+json"
    assert UsbrRiseSource().describe()["media_type"] == RISE_ACCEPT


def test_live_disabled_raises() -> None:
    with pytest.raises(RuntimeError, match="live query is disabled"):
        UsbrRiseSource(allow_live_query=False).results(10787)


def test_describe_serialisable(rise: _StubRise) -> None:
    import json

    json.dumps(rise.describe())
