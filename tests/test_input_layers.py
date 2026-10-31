"""Pinned input layers (#277): the lock, fetch, refresh and the prefetch guards.

A live layer re-fetched on every run moved results with no change to code,
config or methodology (SABL reassigned the same 136 Tehachapi facilities in
statewide-run-016 and back in run-017). A run now reads a pinned snapshot,
verified by sha256, and stops if it cannot.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import pathlib
import subprocess
import urllib.parse

import geopandas as gpd
import pytest
from shapely.geometry import box

from cal_resilience.data_sources import _input_layers as il

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture()
def cli():
    return _load("input_layers")


def _sha(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _layer(path: pathlib.Path, keys: list[str], *, key: str = "SABL_PWSID") -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    gdf = gpd.GeoDataFrame(
        {key: keys}, geometry=[box(i, 0, i + 1, 1) for i in range(len(keys))], crs="EPSG:4326"
    )
    gdf.to_parquet(path)
    return path


@pytest.fixture()
def one_layer(tmp_path, monkeypatch):
    """A single pinnable layer whose cache lives under tmp_path."""
    cache = tmp_path / "cache" / "sabl.geoparquet"
    spec = il.LayerSpec("swrcb_sabl", cache, "SABL_PWSID", ("true",), "https://example.invalid")
    monkeypatch.setattr(il, "LAYERS", {"swrcb_sabl": spec})
    return spec


class FakeGh:
    """Stands in for `gh release ...`; assets are files in a dict of dirs."""

    def __init__(self) -> None:
        self.releases: dict[str, dict[str, bytes]] = {}
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args: str) -> subprocess.CompletedProcess:
        self.calls.append(args)
        verb, tag = args[1], args[2]
        if verb == "view":
            if tag not in self.releases:
                raise subprocess.CalledProcessError(1, ["gh", *args], stderr="release not found")
        elif verb == "create":
            self.releases[tag] = {}
        elif verb == "upload":
            p = pathlib.Path(args[3])
            self.releases[tag][p.name] = p.read_bytes()
        elif verb == "download":
            asset = args[args.index("--pattern") + 1]
            dest = pathlib.Path(args[args.index("--dir") + 1])
            dest.mkdir(parents=True, exist_ok=True)
            (dest / asset).write_bytes(self.releases[tag][asset])
        return subprocess.CompletedProcess(args, 0, "", "")


@pytest.fixture()
def gh(cli, monkeypatch):
    fake = FakeGh()
    monkeypatch.setattr(cli, "_gh", fake)
    return fake


def _pin(
    tmp_path, spec, gh, payload: pathlib.Path, tag: str = "input-layers-2026-10-16"
) -> pathlib.Path:
    """Publish ``payload`` as a snapshot and write a lock pointing at it."""
    sha = _sha(payload)
    asset = f"{spec.layer_id}-{sha[:12]}.geoparquet"
    gh.releases.setdefault(tag, {})[asset] = payload.read_bytes()
    lock = tmp_path / "lock.yaml"
    il.write_lock(
        {
            spec.layer_id: {
                "snapshot": {"tag": tag, "asset": asset},
                "sha256": sha,
                "feature_count": 2,
            }
        },
        lock,
    )
    return lock


# --------------------------------------------------------------------------- #
# lock + status
# --------------------------------------------------------------------------- #
def test_the_lock_round_trips_with_its_header(tmp_path) -> None:
    lock = tmp_path / "lock.yaml"
    il.write_lock({"b": {"sha256": "2"}, "a": {"sha256": "1"}}, lock)
    text = lock.read_text()
    assert text.startswith("# Pinned input layers (#277)")
    assert text.index("a:") < text.index("b:")  # stable order
    assert il.load_lock(lock) == {"a": {"sha256": "1"}, "b": {"sha256": "2"}}
    assert not lock.with_suffix(".yaml.tmp").exists()


def test_a_missing_lock_pins_nothing(tmp_path) -> None:
    assert il.load_lock(tmp_path / "nope.yaml") == {}


def test_status_tells_valid_missing_mismatch_and_unpinned(tmp_path, one_layer, gh) -> None:
    payload = _layer(tmp_path / "v1.geoparquet", ["A", "B"])
    lock = il.load_lock(_pin(tmp_path, one_layer, gh, payload))
    assert il.layer_status("swrcb_sabl", {})["status"] == "unpinned"
    assert il.layer_status("swrcb_sabl", lock)["status"] == "missing"
    _layer(one_layer.cache_path, ["A", "C"])
    assert il.layer_status("swrcb_sabl", lock)["status"] == "mismatch"
    one_layer.cache_path.write_bytes(payload.read_bytes())
    assert il.layer_status("swrcb_sabl", lock)["status"] == "valid"


# --------------------------------------------------------------------------- #
# fetch: what a run does
# --------------------------------------------------------------------------- #
def test_fetch_installs_the_pinned_snapshot_over_a_drifted_cache(
    tmp_path, cli, one_layer, gh
) -> None:
    payload = _layer(tmp_path / "v1.geoparquet", ["A", "B"])
    lock = _pin(tmp_path, one_layer, gh, payload)
    _layer(one_layer.cache_path, ["A", "B", "C"])  # the live layer moved
    cli.fetch(lock)
    assert _sha(one_layer.cache_path) == _sha(payload)
    assert not list(one_layer.cache_path.parent.glob("*.tmp"))


def test_fetch_leaves_a_valid_cache_alone(tmp_path, cli, one_layer, gh) -> None:
    payload = _layer(tmp_path / "v1.geoparquet", ["A", "B"])
    lock = _pin(tmp_path, one_layer, gh, payload)
    one_layer.cache_path.parent.mkdir(parents=True)
    one_layer.cache_path.write_bytes(payload.read_bytes())
    cli.fetch(lock)
    assert not [c for c in gh.calls if c[1] == "download"]


def test_fetch_refuses_an_asset_whose_hash_is_not_the_pin(tmp_path, cli, one_layer, gh) -> None:
    payload = _layer(tmp_path / "v1.geoparquet", ["A", "B"])
    lock = _pin(tmp_path, one_layer, gh, payload)
    (asset,) = gh.releases["input-layers-2026-10-16"]
    gh.releases["input-layers-2026-10-16"][asset] = b"tampered"
    _layer(one_layer.cache_path, ["X"])
    before = one_layer.cache_path.read_bytes()
    with pytest.raises(RuntimeError, match="Not installed"):
        cli.fetch(lock)
    assert one_layer.cache_path.read_bytes() == before  # the cache was not replaced


def test_fetch_fails_hard_on_an_unpinned_layer(tmp_path, cli, one_layer, gh) -> None:
    with pytest.raises(RuntimeError, match="PIN_LAYERS=0"):
        cli.fetch(tmp_path / "empty.yaml")
    assert cli.main(["--lock", str(tmp_path / "empty.yaml"), "fetch"]) == 1


def test_fetch_exits_non_zero_when_gh_fails(tmp_path, cli, one_layer, gh, monkeypatch) -> None:
    payload = _layer(tmp_path / "v1.geoparquet", ["A", "B"])
    lock = _pin(tmp_path, one_layer, gh, payload)

    def boom(*args):
        raise subprocess.CalledProcessError(1, ["gh", *args], stderr="HTTP 401")

    monkeypatch.setattr(cli, "_gh", boom)
    assert cli.main(["--lock", str(lock), "fetch"]) == 1


# --------------------------------------------------------------------------- #
# manifest: the run's provenance
# --------------------------------------------------------------------------- #
def test_manifest_records_the_snapshot_and_the_verified_hash(tmp_path, cli, one_layer, gh) -> None:
    payload = _layer(tmp_path / "v1.geoparquet", ["A", "B"])
    lock = _pin(tmp_path, one_layer, gh, payload)
    cli.fetch(lock)
    out = tmp_path / "m.json"
    assert cli.main(["--lock", str(lock), "manifest", "--out", str(out)]) == 0
    (layer,) = json.loads(out.read_text())["layers"]
    assert layer["status"] == "valid"
    assert layer["snapshot"]["tag"] == "input-layers-2026-10-16"
    assert layer["sha256"] == layer["pinned_sha256"] == _sha(payload)


def test_pin_provenance_names_the_snapshot_or_says_unpinned(tmp_path, cli, one_layer, gh) -> None:
    payload = _layer(tmp_path / "v1.geoparquet", ["A", "B"])
    lock = _pin(tmp_path, one_layer, gh, payload)
    assert il.pin_provenance("swrcb_sabl", lock) == {"snapshot": "no cache"}
    cli.fetch(lock)
    assert il.pin_provenance("swrcb_sabl", lock)["snapshot"] == "input-layers-2026-10-16"


# --------------------------------------------------------------------------- #
# refresh: the deliberate act
# --------------------------------------------------------------------------- #
def _git_head(monkeypatch, cli) -> None:
    real_run = cli.subprocess.run

    def run(cmd, *a, **kw):
        if cmd[:2] == ["git", "rev-parse"]:
            return subprocess.CompletedProcess(cmd, 0, "abc123\n", "")
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(cli.subprocess, "run", run)


def test_refresh_from_cache_pins_a_first_snapshot(
    tmp_path, cli, one_layer, gh, monkeypatch
) -> None:
    _git_head(monkeypatch, cli)
    _layer(one_layer.cache_path, ["A", "B"])
    lock = tmp_path / "lock.yaml"
    args = ["--lock", str(lock), "refresh", "swrcb_sabl", "--from-cache", "--tag", "input-layers-x"]
    assert cli.main(args) == 0
    entry = il.load_lock(lock)["swrcb_sabl"]
    assert entry["sha256"] == _sha(one_layer.cache_path)
    assert entry["feature_count"] == 2
    assert entry["pinned_by_commit"] == "abc123"
    assert entry["snapshot"] == {
        "tag": "input-layers-x",
        "asset": f"swrcb_sabl-{entry['sha256'][:12]}.geoparquet",
    }
    assert gh.calls[1][:2] == ("release", "create")
    assert "--latest=false" in gh.calls[1]
    assert il.layer_status("swrcb_sabl", il.load_lock(lock))["status"] == "valid"


def test_refresh_prints_what_changed_against_the_pin(
    tmp_path, cli, one_layer, gh, monkeypatch, capsys
) -> None:
    _git_head(monkeypatch, cli)
    payload = _layer(tmp_path / "v1.geoparquet", ["A", "B", "C"])
    lock = _pin(tmp_path, one_layer, gh, payload)
    # The new vintage: B removed, D added, C's polygon redrawn.
    new = gpd.GeoDataFrame(
        {"SABL_PWSID": ["A", "C", "D"]},
        geometry=[box(0, 0, 1, 1), box(2, 0, 3.5, 1), box(9, 0, 10, 1)],
        crs="EPSG:4326",
    )
    one_layer.cache_path.parent.mkdir(parents=True, exist_ok=True)
    new.to_parquet(one_layer.cache_path)
    assert (
        cli.main(["--lock", str(lock), "refresh", "swrcb_sabl", "--from-cache", "--no-upload"]) == 0
    )
    out = capsys.readouterr().out
    assert "features: 3 -> 3 (+0)" in out
    assert "SABL_PWSID: 1 added, 1 removed" in out
    assert "added:   D" in out and "removed: B" in out
    assert "geometry changed for 1 of 2 shared SABL_PWSIDs" in out
    assert il.load_lock(lock)["swrcb_sabl"]["sha256"] == _sha(payload)  # --no-upload: unchanged


def test_refresh_of_an_identical_layer_changes_nothing(
    tmp_path, cli, one_layer, gh, monkeypatch, capsys
) -> None:
    _git_head(monkeypatch, cli)
    payload = _layer(tmp_path / "v1.geoparquet", ["A"])
    lock = _pin(tmp_path, one_layer, gh, payload)
    before = lock.read_text()
    one_layer.cache_path.parent.mkdir(parents=True)
    one_layer.cache_path.write_bytes(payload.read_bytes())
    assert cli.main(["--lock", str(lock), "refresh", "swrcb_sabl", "--from-cache"]) == 0
    assert "identical to the pinned snapshot" in capsys.readouterr().out
    assert lock.read_text() == before
    assert not [c for c in gh.calls if c[1] == "upload"]


def test_refresh_keeps_the_pinned_bytes_before_an_in_place_rebuild(
    tmp_path, cli, gh, monkeypatch, capsys
) -> None:
    """acquire_data.py rebuilds NFHL / FHSZ in place; the diff must still see the old vintage."""
    _git_head(monkeypatch, cli)
    cache = tmp_path / "cache" / "fhsz.geoparquet"
    rebuild = tmp_path / "rebuild.py"
    rebuild.write_text(
        "import geopandas as gpd, sys\n"
        "from shapely.geometry import box\n"
        f"gpd.GeoDataFrame({{'k': ['A', 'B', 'C', 'D']}}, geometry=[box(i,0,i+1,1) for i in range(4)],"
        f" crs='EPSG:4326').to_parquet({str(cache)!r})\n"
    )
    spec = il.LayerSpec(
        "calfire_fhsz", cache, "k", ("python", str(rebuild)), "https://example.invalid"
    )
    monkeypatch.setattr(il, "LAYERS", {"calfire_fhsz": spec})
    payload = _layer(tmp_path / "v1.geoparquet", ["A", "B"], key="k")
    lock = _pin(tmp_path, spec, gh, payload)
    cache.parent.mkdir(parents=True)
    cache.write_bytes(payload.read_bytes())
    assert cli.main(["--lock", str(lock), "refresh", "calfire_fhsz", "--no-upload"]) == 0
    out = capsys.readouterr().out
    assert "features: 2 -> 4 (+2)" in out
    # The pinned bytes came from the cache, not a download.
    assert not [c for c in gh.calls if c[1] == "download"]


# --------------------------------------------------------------------------- #
# prefetchers: atomic writes and the completeness check
# --------------------------------------------------------------------------- #
def test_atomic_write_leaves_the_old_cache_on_failure(tmp_path) -> None:
    out = _layer(tmp_path / "c.geoparquet", ["A"])
    before = out.read_bytes()

    class Broken:
        def to_parquet(self, path):
            pathlib.Path(path).write_bytes(b"half")
            raise OSError("disk full")

    with pytest.raises(OSError):
        il.write_geoparquet_atomic(Broken(), out, {})
    assert out.read_bytes() == before


def test_atomic_write_records_fetch_metadata(tmp_path) -> None:
    gdf = gpd.GeoDataFrame({"k": ["A"]}, geometry=[box(0, 0, 1, 1)], crs="EPSG:4326")
    out = tmp_path / "c.geoparquet"
    il.write_geoparquet_atomic(gdf, out, {"server_count": 3, "kept_count": 1})
    meta = json.loads(il.meta_path(out).read_text())
    assert meta["server_count"] == 3 and meta["kept_count"] == 1 and meta["fetched_utc"]


def _fake_urlopen(n_server: int, n_served: int, *, geojson: bool):
    def urlopen(req, timeout):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(req.full_url).query)
        if q.get("returnCountOnly") == ["true"]:
            body = {"count": n_server}
        else:
            offset = int(q["resultOffset"][0])
            size = int(q["resultRecordCount"][0])
            ids = range(offset, min(offset + size, n_served))
            key = "properties" if geojson else "attributes"
            body = {"features": [{key: {"i": i}} for i in ids]}
        return io.BytesIO(json.dumps(body).encode())

    return urlopen


@pytest.mark.parametrize("name", ["prefetch_dwr_sgma", "prefetch_dwr_small_systems"])
def test_a_short_download_is_refused(name, monkeypatch) -> None:
    mod = _load(name)
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(mod, "PAGE", 2)
    monkeypatch.setattr(
        mod.urllib.request, "urlopen", _fake_urlopen(5, 3, geojson=name.endswith("sgma"))
    )
    with pytest.raises(RuntimeError, match="counts 5"):
        mod._fetch_all(timeout=1, retries=1)


@pytest.mark.parametrize("name", ["prefetch_dwr_sgma", "prefetch_dwr_small_systems"])
def test_a_whole_download_is_accepted(name, monkeypatch) -> None:
    mod = _load(name)
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(mod, "PAGE", 2)
    monkeypatch.setattr(
        mod.urllib.request, "urlopen", _fake_urlopen(5, 5, geojson=name.endswith("sgma"))
    )
    assert len(mod._fetch_all(timeout=1, retries=1)) == 5
