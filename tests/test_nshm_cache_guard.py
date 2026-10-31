"""A malformed NSHM cache entry must be a miss, not data (statewide run 008).

One facility of 26,206 lost its earthquake assessment to::

    SPI-637-59678  Siskiyou
    AttributeError("'str' object has no attribute 'get'")

``_fetch`` returned ``cache[key]`` unconditionally, so a cached str travelled
until something called ``.get()`` on it.

The count is not why this matters. Nothing re-fetches a cached key, so that
coordinate would have returned the same broken value on every future run --
a permanent, silent hole in one facility's record. Treating a malformed entry
as a miss makes it self-heal.
"""

from __future__ import annotations

import json
import logging

import pytest

from cal_resilience.data_sources.usgs_nshm import REQUIRED_RECORD_KEYS, UsgsNshmSource

GOOD = {"pgam": 0.51, "pgauh": 0.62, "pga84th": 0.55}


@pytest.fixture
def source(tmp_path):
    return UsgsNshmSource(cache_path=tmp_path / "designmaps_cache.json")


def _seed(source, value) -> str:
    key = source._cache_key(37.8, -122.3)
    source._cache = {key: value}
    return key


class TestAWellFormedEntryIsUsed:
    def test_it_is_returned_without_a_fetch(self, source, monkeypatch) -> None:
        import urllib.request

        def _boom(*a, **k):  # pragma: no cover - must not be reached
            raise AssertionError("network hit despite a valid cache entry")

        monkeypatch.setattr(urllib.request, "urlopen", _boom)
        _seed(source, dict(GOOD))
        assert source.get_full_record(37.8, -122.3)["pgam"] == pytest.approx(0.51)

    def test_a_null_pga84th_is_still_valid(self, source, monkeypatch) -> None:
        """pga84th is legitimately None in low-hazard areas -- the key must be
        present, not truthy. Requiring a value would invalidate a large share
        of California and re-fetch it on every run."""
        import urllib.request

        monkeypatch.setattr(
            urllib.request, "urlopen", lambda *a, **k: pytest.fail("unexpected fetch")
        )
        _seed(source, {"pgam": 0.1, "pgauh": 0.1, "pga84th": None})
        assert source.get_full_record(37.8, -122.3)["pga84th"] is None


class TestAMalformedEntryIsAMiss:
    @pytest.mark.parametrize(
        "bad",
        [
            "0.51",  # the observed failure: a bare string
            0.51,  # a bare float, an older cache format
            [0.51],
            None,
            {},  # empty dict
            {"pgam": 0.51},  # partial write: missing pgauh / pga84th
        ],
    )
    def test_it_falls_through_to_the_fetch(self, source, monkeypatch, bad) -> None:
        calls = {"n": 0}

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                calls["n"] += 1
                return json.dumps(
                    {
                        "response": {
                            "status": "success",
                            "data": {
                                "pgam": 0.42,
                                "underlyingData": {"pgauh": 0.44, "pga84th": 0.46},
                            },
                        }
                    }
                ).encode()

        import urllib.request

        monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: _Resp())
        _seed(source, bad)
        record = source.get_full_record(37.8, -122.3)
        assert calls["n"] == 1, "a malformed entry must trigger a re-fetch"
        assert record["pgam"] == pytest.approx(0.42)

    def test_the_re_fetch_overwrites_the_bad_entry(self, source, monkeypatch) -> None:
        """Self-healing is the point: the next run must not repeat the fetch."""

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(
                    {
                        "response": {
                            "status": "success",
                            "data": {
                                "pgam": 0.42,
                                "underlyingData": {"pgauh": 0.44, "pga84th": 0.46},
                            },
                        }
                    }
                ).encode()

        import urllib.request

        monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: _Resp())
        key = _seed(source, "corrupt")
        source.get_full_record(37.8, -122.3)
        assert isinstance(source._cache[key], dict)
        assert source._cache[key].keys() >= REQUIRED_RECORD_KEYS

    def test_it_warns_rather_than_healing_silently(self, source, monkeypatch, caplog) -> None:
        """A cache entry that changes shape without a word is how the original
        defect stayed invisible. The key must appear in the log."""

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(
                    {
                        "response": {
                            "status": "success",
                            "data": {
                                "pgam": 0.42,
                                "underlyingData": {"pgauh": 0.44, "pga84th": 0.46},
                            },
                        }
                    }
                ).encode()

        import urllib.request

        monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: _Resp())
        key = _seed(source, "corrupt")
        with caplog.at_level(logging.WARNING):
            source.get_full_record(37.8, -122.3)
        assert any(key in r.getMessage() for r in caplog.records)


class TestTheAssessorPathThatBroke:
    def test_get_full_record_always_returns_a_dict(self, source, monkeypatch) -> None:
        """The exact contract the earthquake assessor relies on: it calls
        record.get('pgauh'). Anything without .get() reproduces the bug."""

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(
                    {
                        "response": {
                            "status": "success",
                            "data": {
                                "pgam": 0.42,
                                "underlyingData": {"pgauh": None, "pga84th": None},
                            },
                        }
                    }
                ).encode()

        import urllib.request

        monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: _Resp())
        _seed(source, "corrupt")
        record = source.get_full_record(37.8, -122.3)
        assert hasattr(record, "get")
        assert record.get("pgauh") is None


class TestOutOfCoverageResponse:
    """The defect that actually cost statewide run 008 a facility.

    #242 guessed the cause was a malformed cache entry. It was not. The USGS
    service answers an out-of-coverage point with ``response`` as a STRING::

        {"request": {"status": "error"},
         "response": "Location [122.6412, 41.7022] out of bounds"}

    and the validation did ``payload.get("response", {}).get("status")``. A
    ``{}`` default guards a MISSING key, never a present one of the wrong type,
    so ``.get()`` was called on a str and the whole hazard failed for that
    facility.

    The trigger was a real data error: SPI-637-59678 carries longitude
    +122.6412, which is in China. California longitudes are negative.
    """

    def _payload_response(self, source, monkeypatch, payload: dict) -> None:
        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(payload).encode()

        import urllib.request

        monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: _Resp())

    def test_a_string_response_raises_a_clear_error_not_AttributeError(
        self, source, monkeypatch
    ) -> None:
        self._payload_response(
            source,
            monkeypatch,
            {
                "request": {"status": "error"},
                "response": "Location [122.6412, 41.7022] out of bounds",
            },
        )
        with pytest.raises(RuntimeError, match="no coverage"):
            source.get_full_record(41.7022, 122.6412)

    def test_the_error_names_the_likely_cause(self, source, monkeypatch) -> None:
        """An operator seeing this needs to know to check the longitude sign,
        not to retry or to file a service ticket."""
        self._payload_response(
            source,
            monkeypatch,
            {"request": {"status": "error"}, "response": "out of bounds"},
        )
        with pytest.raises(RuntimeError, match="negative in"):
            source.get_full_record(41.7022, 122.6412)

    @pytest.mark.parametrize("bad", ["out of bounds", None, 42, ["a"]])
    def test_any_non_dict_response_is_handled(self, source, monkeypatch, bad) -> None:
        self._payload_response(source, monkeypatch, {"response": bad})
        with pytest.raises(RuntimeError, match="no coverage"):
            source.get_full_record(41.7022, 122.6412)

    def test_a_non_dict_request_does_not_break_the_status_check(self, source, monkeypatch) -> None:
        """The same shape hazard on the other key. `request` is only read to
        decide success, so a str there must not raise on the way to a proper
        error."""
        self._payload_response(
            source,
            monkeypatch,
            {"request": "error", "response": {"status": "error", "message": "nope"}},
        )
        with pytest.raises(RuntimeError, match="non-success"):
            source.get_full_record(41.7022, 122.6412)

    def test_a_valid_response_still_works(self, source, monkeypatch) -> None:
        """The negative control: the guard must not reject good payloads."""
        self._payload_response(
            source,
            monkeypatch,
            {
                "response": {
                    "status": "success",
                    "data": {
                        "pgam": 0.34,
                        "underlyingData": {"pgauh": 0.36, "pga84th": 0.40},
                    },
                }
            },
        )
        assert source.get_full_record(41.7022, -122.6412)["pgam"] == pytest.approx(0.34)
