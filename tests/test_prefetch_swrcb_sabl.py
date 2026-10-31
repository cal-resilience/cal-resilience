"""scripts/prefetch_swrcb_sabl.py: one endpoint per layer, full count, no silent mirror.

statewide-run-016's re-export built its SABL cache from the Sonoma County mirror
(an older copy, 4,781 service areas against the State Water Board's 4,982) while
the State server was failing, and about 860 facilities matched other utilities.
"""

from __future__ import annotations

import importlib.util
import pathlib

import pytest

SCRIPT_PATH = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "prefetch_swrcb_sabl.py"


@pytest.fixture()
def mod(monkeypatch):
    spec = importlib.util.spec_from_file_location("prefetch_swrcb_sabl", SCRIPT_PATH)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m.time, "sleep", lambda _s: None)
    monkeypatch.setattr(m, "PAGE", 2)
    return m


def _server(mod, monkeypatch, layers: dict[str, int | None], *, short_by: int = 0):
    """Fake endpoints: base -> feature count, or None for an endpoint that errors."""
    calls: list[str] = []

    def get(url: str, *, timeout: int) -> dict:
        base = url.split("?")[0]
        calls.append(base)
        n = layers[base]
        if n is None:
            raise RuntimeError("service error: {'code': 400}")
        if "returnCountOnly" in url:
            return {"count": n}
        offset = int(url.split("resultOffset=")[1].split("&")[0])
        have = n - short_by
        return {
            "features": [
                {"attributes": {"i": i}} for i in range(offset, min(offset + mod.PAGE, have))
            ]
        }

    monkeypatch.setattr(mod, "_get", get)
    return calls


def test_the_state_layer_is_fetched_whole(mod, monkeypatch) -> None:
    _server(mod, monkeypatch, {mod.SABL_FEATURE_LAYER_URL: 5, mod.SABL_FAILOVER_LAYER_URL: 3})
    base, feats = mod._fetch_all(timeout=1, retries=2)
    assert base == mod.SABL_FEATURE_LAYER_URL and len(feats) == 5


def test_a_failing_state_server_does_not_fall_back_to_the_mirror(mod, monkeypatch) -> None:
    calls = _server(
        mod, monkeypatch, {mod.SABL_FEATURE_LAYER_URL: None, mod.SABL_FAILOVER_LAYER_URL: 3}
    )
    with pytest.raises(RuntimeError, match=r"no cache written.*allow-mirror"):
        mod._fetch_all(timeout=1, retries=2)
    assert mod.SABL_FAILOVER_LAYER_URL not in calls


def test_the_mirror_is_used_only_when_allowed(mod, monkeypatch) -> None:
    _server(mod, monkeypatch, {mod.SABL_FEATURE_LAYER_URL: None, mod.SABL_FAILOVER_LAYER_URL: 3})
    base, feats = mod._fetch_all(timeout=1, retries=2, allow_mirror=True)
    assert base == mod.SABL_FAILOVER_LAYER_URL and len(feats) == 3


def test_a_short_download_is_refused(mod, monkeypatch) -> None:
    _server(mod, monkeypatch, {mod.SABL_FEATURE_LAYER_URL: 6}, short_by=1)
    with pytest.raises(RuntimeError, match="returned 5 features but counts 6"):
        mod._fetch_all(timeout=1, retries=2)


def test_endpoints_are_never_mixed_within_a_layer(mod, monkeypatch) -> None:
    # The State server answers the count and page 0, then fails: the mirror's
    # copy must be fetched from its own page 0, not stitched on at page 1.
    state, mirror = mod.SABL_FEATURE_LAYER_URL, mod.SABL_FAILOVER_LAYER_URL
    seen: list[tuple[str, str]] = []

    def get(url: str, *, timeout: int) -> dict:
        base, q = url.split("?")
        seen.append((base, q))
        if "returnCountOnly" in q:
            return {"count": 4 if base == state else 3}
        offset = int(q.split("resultOffset=")[1].split("&")[0])
        if base == state and offset > 0:
            raise RuntimeError("service error")
        n = 4 if base == state else 3
        return {
            "features": [{"attributes": {"src": base}} for _ in range(offset, min(offset + 2, n))]
        }

    monkeypatch.setattr(mod, "_get", get)
    base, feats = mod._fetch_all(timeout=1, retries=1, allow_mirror=True)
    assert base == mirror and len(feats) == 3
    assert {f["attributes"]["src"] for f in feats} == {mirror}
