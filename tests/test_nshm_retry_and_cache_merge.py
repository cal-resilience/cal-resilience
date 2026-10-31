"""The NSHM adapter retries transient failures and never loses cache entries.

Two defects surfaced in statewide-run-018's rerun:

* A single HTTP 502 from the designmaps service cost a facility its
  earthquake assessment; nothing retried it.
* The assessment runs in several worker processes, each with its own source
  instance. Each wrote its in-memory cache over the file, erasing the
  entries other workers had fetched, so the cache never filled and every
  run went back to the service for some facilities.
"""

from __future__ import annotations

import io
import json
import multiprocessing
import urllib.error
from pathlib import Path

import pytest

from cal_resilience.data_sources import usgs_nshm
from cal_resilience.data_sources.usgs_nshm import UsgsNshmSource


def _payload(pgam: float) -> bytes:
    return json.dumps(
        {
            "request": {"status": "success"},
            "response": {
                "data": {"pgam": pgam, "underlyingData": {"pgauh": pgam, "pga84th": None}}
            },
        }
    ).encode("utf-8")


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://example", code, "err", {}, None)


@pytest.fixture
def no_sleep(monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr(usgs_nshm.time, "sleep", waits.append)
    return waits


def _scripted_urlopen(monkeypatch, outcomes: list):
    """urlopen that returns or raises each of ``outcomes`` in turn."""
    calls = {"n": 0}

    def fake(req, timeout=None):
        outcome = outcomes[calls["n"]]
        calls["n"] += 1
        if isinstance(outcome, BaseException):
            raise outcome
        return _Resp(outcome)

    monkeypatch.setattr(usgs_nshm.urllib.request, "urlopen", fake)
    return calls


class TestRetry:
    def test_a_502_then_success_returns_the_record(self, tmp_path, monkeypatch, no_sleep):
        calls = _scripted_urlopen(monkeypatch, [_http_error(502), _payload(0.82)])
        src = UsgsNshmSource(cache_path=tmp_path / "c.json")
        assert src.get_pga_2pct_50yr(38.1098, -122.2561) == pytest.approx(0.82)
        assert calls["n"] == 2
        assert no_sleep == [usgs_nshm.RETRY_DELAYS_S[0]]

    def test_a_timeout_is_retried(self, tmp_path, monkeypatch, no_sleep):
        calls = _scripted_urlopen(monkeypatch, [TimeoutError("slow"), _payload(0.3)])
        src = UsgsNshmSource(cache_path=tmp_path / "c.json")
        assert src.get_pga_2pct_50yr(36.0, -121.0) == pytest.approx(0.3)
        assert calls["n"] == 2

    def test_persistent_failure_raises_after_every_attempt(self, tmp_path, monkeypatch, no_sleep):
        attempts = len(usgs_nshm.RETRY_DELAYS_S) + 1
        calls = _scripted_urlopen(monkeypatch, [_http_error(503)] * attempts)
        src = UsgsNshmSource(cache_path=tmp_path / "c.json")
        with pytest.raises(RuntimeError, match="designmaps query failed"):
            src.get_pga_2pct_50yr(36.0, -121.0)
        assert calls["n"] == attempts
        assert no_sleep == list(usgs_nshm.RETRY_DELAYS_S)

    def test_a_client_error_is_not_retried(self, tmp_path, monkeypatch, no_sleep):
        calls = _scripted_urlopen(monkeypatch, [_http_error(400)])
        src = UsgsNshmSource(cache_path=tmp_path / "c.json")
        with pytest.raises(RuntimeError, match="HTTP Error 400"):
            src.get_pga_2pct_50yr(36.0, -121.0)
        assert calls["n"] == 1
        assert no_sleep == []


def _worker(cache_path: str, lat: float, pgam: float, start) -> None:
    """One assessment worker: load the cache, then fetch one new point."""
    usgs_nshm.urllib.request.urlopen = lambda req, timeout=None: _Resp(_payload(pgam))
    src = UsgsNshmSource(cache_path=cache_path)
    src._cache_load()  # every worker loads the file before any has written
    start.wait()
    src.get_pga_2pct_50yr(lat, -121.0)


class TestCacheMerge:
    def test_two_instances_keep_each_others_entries(self, tmp_path, monkeypatch):
        path = tmp_path / "c.json"
        a, b = UsgsNshmSource(cache_path=path), UsgsNshmSource(cache_path=path)
        a._cache_load(), b._cache_load()
        _scripted_urlopen(monkeypatch, [_payload(0.1), _payload(0.2)])
        a.get_pga_2pct_50yr(36.0, -121.0)
        b.get_pga_2pct_50yr(37.0, -121.0)
        assert len(json.loads(path.read_text())) == 2

    def test_concurrent_worker_processes_lose_no_entry(self, tmp_path):
        path = tmp_path / "c.json"
        path.write_text("{}")
        ctx = multiprocessing.get_context("fork")
        start = ctx.Barrier(8)
        procs = [
            ctx.Process(target=_worker, args=(str(path), 30.0 + i, 0.1 * (i + 1), start))
            for i in range(8)
        ]
        for p in procs:
            p.start()
        for p in procs:
            p.join(30)
            assert p.exitcode == 0
        cache = json.loads(path.read_text())
        assert len(cache) == 8

    def test_an_unreadable_file_is_rewritten_not_fatal(self, tmp_path, monkeypatch):
        path = tmp_path / "c.json"
        src = UsgsNshmSource(cache_path=path)
        src._cache_load()
        path.write_text('{"half": ')  # a torn write left by an older version
        _scripted_urlopen(monkeypatch, [_payload(0.4)])
        src.get_pga_2pct_50yr(36.0, -121.0)
        assert len(json.loads(Path(path).read_text())) == 1
