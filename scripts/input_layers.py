#!/usr/bin/env python
"""Pin, fetch and refresh the live input layers a statewide run reads (#277).

    python scripts/input_layers.py status
    python scripts/input_layers.py fetch                 # make every cache match the lock
    python scripts/input_layers.py manifest --out input_layers_manifest.json
    python scripts/input_layers.py refresh swrcb_sabl    # take a new vintage (maintainer)
    python scripts/input_layers.py refresh --all --from-cache   # pin the caches already on disk

The lock is ``config/input_layers.lock.yaml``; see
:mod:`cal_resilience.data_sources._input_layers` for why it exists.

``fetch`` is what a run does. It never contacts the live services: a cache that
is missing or differs from its pin is replaced by the pinned snapshot, a GitHub
Release asset, verified by sha256. Any failure exits non-zero, and a published
run stops.

``refresh`` is the deliberate act of taking a new vintage. It rebuilds a layer
from its live service (or, with ``--from-cache``, takes the cache already on
disk), prints what changed against the pinned snapshot, uploads the new
snapshot to a dated release (``input-layers-YYYY-MM-DD``) and rewrites the
lock. The lock change is then reviewed and merged like any other change.
``--no-upload`` prints the diff and stops.

Snapshots live on GitHub Releases, so ``gh`` must be installed and
authenticated for this repository (``gh auth login``, or ``GH_TOKEN``).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from cal_resilience.data_sources import _input_layers as il
from cal_resilience.data_sources._acquisition import READONLY_CONFIG_ENV, sha256_of


# --------------------------------------------------------------------------- #
# gh (monkeypatched in tests)
# --------------------------------------------------------------------------- #
def _gh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], check=True, text=True, capture_output=True)


def _release_exists(tag: str) -> bool:
    try:
        _gh("release", "view", tag, "--json", "tagName")
    except subprocess.CalledProcessError:
        return False
    return True


def _download_asset(tag: str, asset: str, dest_dir: Path) -> Path:
    _gh("release", "download", tag, "--pattern", asset, "--dir", str(dest_dir), "--clobber")
    path = dest_dir / asset
    if not path.exists():
        raise RuntimeError(f"gh did not produce {asset} from release {tag}")
    return path


def _upload_asset(tag: str, path: Path, *, notes: str) -> None:
    if not _release_exists(tag):
        _gh(
            "release",
            "create",
            tag,
            "--target",
            "main",
            "--title",
            tag,
            "--notes",
            notes,
            "--latest=false",
        )
    # The asset name carries the sha256 prefix, so the same name is the same
    # bytes and --clobber can only ever replace a file with itself.
    _gh("release", "upload", tag, str(path), "--clobber")


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _feature_count(path: Path) -> int:
    import pyarrow.parquet as pq

    return int(pq.ParquetFile(path).metadata.num_rows)


def _install(src: Path, dest: Path) -> None:
    """Copy ``src`` over ``dest`` atomically (temp file in dest's directory, rename)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.copyfile(src, tmp)
    tmp.replace(dest)


def _asset_name(layer_id: str, sha: str) -> str:
    return f"{layer_id}-{sha[:12]}.geoparquet"


def _parse_layers(names: list[str], all_: bool) -> list[str]:
    if all_:
        return list(il.LAYERS)
    unknown = [n for n in names if n not in il.LAYERS]
    if unknown:
        raise SystemExit(f"unknown layer(s) {unknown}; known: {sorted(il.LAYERS)}")
    if not names:
        raise SystemExit("name at least one layer, or pass --all")
    return names


# --------------------------------------------------------------------------- #
# status / fetch / manifest
# --------------------------------------------------------------------------- #
def cmd_status(args: argparse.Namespace) -> int:
    lock = il.load_lock(args.lock)
    statuses = []
    for layer_id in il.LAYERS:
        st = il.layer_status(layer_id, lock)
        snap = st.get("snapshot", {}).get("tag", "-")
        cache = "cache present" if st["sha256"] else "NO CACHE"
        print(f"{layer_id:18s} {st['status']:9s} {snap:26s} {cache:14s} {st['cache_path']}")
        statuses.append(st["status"])
    # Exit 1 unless every layer is valid, so a script can test it. Say why, so
    # a non-zero exit (which `conda run` reports as an ERROR) is not mistaken
    # for a crash.
    if all(s == "valid" for s in statuses):
        print("all layers match the lock")
        return 0
    if "unpinned" in statuses:
        print(
            "not all layers are pinned (exit 1). To pin the caches on disk: "
            "scripts/input_layers.py refresh --all --from-cache"
        )
    if {"missing", "mismatch"} & set(statuses):
        print(
            "some caches differ from the lock (exit 1). To install the pinned snapshots: "
            "scripts/input_layers.py fetch"
        )
    return 1


def fetch(lock_path: Path, layers: list[str] | None = None) -> list[dict[str, Any]]:
    """Make each cache match its pin; raise on anything that cannot be made to."""
    lock = il.load_lock(lock_path)
    layers = layers or list(il.LAYERS)
    unpinned = [layer for layer in layers if layer not in lock]
    if unpinned:
        raise RuntimeError(
            f"no pin in {lock_path} for {unpinned}. Pin them with "
            "`scripts/input_layers.py refresh <layer>` (or --from-cache), "
            "or run with PIN_LAYERS=0 for an unpublished development run."
        )
    results = []
    for layer_id in layers:
        st = il.layer_status(layer_id, lock)
        if st["status"] != "valid":
            entry = lock[layer_id]
            tag, asset = entry["snapshot"]["tag"], entry["snapshot"]["asset"]
            print(f"{layer_id}: cache {st['status']}; fetching {asset} from {tag}", flush=True)
            cache = il.LAYERS[layer_id].cache_path
            cache.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=cache.parent) as tmp:
                got = _download_asset(tag, asset, Path(tmp))
                actual = sha256_of(got)
                if actual != entry["sha256"]:
                    raise RuntimeError(
                        f"{layer_id}: release asset {tag}/{asset} has sha256 {actual}, "
                        f"lock says {entry['sha256']}. Not installed."
                    )
                got.replace(cache)
            st = il.layer_status(layer_id, lock)
            if st["status"] != "valid":  # pragma: no cover - belt and braces
                raise RuntimeError(f"{layer_id}: cache still {st['status']} after fetch")
        print(f"{layer_id}: valid ({lock[layer_id]['snapshot']['tag']})", flush=True)
        results.append(st)
    return results


def cmd_fetch(args: argparse.Namespace) -> int:
    try:
        fetch(args.lock, args.layers or None)
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        detail = getattr(exc, "stderr", "") or ""
        print(f"ERROR: {exc}\n{detail}".rstrip(), file=sys.stderr)
        return 1
    return 0


def manifest(lock_path: Path) -> dict[str, Any]:
    lock = il.load_lock(lock_path)
    layers = []
    for layer_id in il.LAYERS:
        st = il.layer_status(layer_id, lock)
        layers.append({**lock.get(layer_id, {}), **st})
    return {"generated_utc": il.utc_now(), "lock": str(lock_path), "layers": layers}


def header_lines(doc: dict[str, Any]) -> list[str]:
    """One line per layer, for a run log's provenance header."""
    lines = []
    for layer in doc["layers"]:
        tag = (layer.get("snapshot") or {}).get("tag", "-")
        sha = (layer.get("sha256") or "-")[:12]
        lines.append(
            f"  {layer['layer']}: {layer['status']} {tag} sha256:{sha} "
            f"features:{layer.get('feature_count', '-')}"
        )
    return lines


def cmd_manifest(args: argparse.Namespace) -> int:
    doc = manifest(args.lock)
    text = json.dumps(doc, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(text)
    if args.header:
        print("\n".join(header_lines(doc)))
    elif not args.out:
        sys.stdout.write(text)
    return 0 if all(layer["status"] == "valid" for layer in doc["layers"]) else 1


# --------------------------------------------------------------------------- #
# refresh
# --------------------------------------------------------------------------- #
def _build_candidate(spec: il.LayerSpec, staging: Path, from_cache: bool) -> tuple[Path, dict]:
    """Produce the would-be snapshot in ``staging``; return it and its fetch metadata."""
    target = staging / spec.cache_path.name
    if from_cache:
        if not spec.cache_path.exists():
            raise RuntimeError(f"{spec.layer_id}: --from-cache but {spec.cache_path} is missing")
        shutil.copyfile(spec.cache_path, target)
        meta: dict[str, Any] = {}
        side = il.meta_path(spec.cache_path)
        if side.exists():
            meta = json.loads(side.read_text())
        mtime = os.stat(spec.cache_path).st_mtime
        import datetime as dt

        meta.setdefault(
            "fetched_utc",
            dt.datetime.fromtimestamp(mtime, dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        meta["note"] = "snapshot of an existing cache (--from-cache); fetched_utc is its mtime"
        return target, meta

    cmd = [part.replace("{out}", str(target)) for part in spec.fetch_command]
    cmd[0] = sys.executable if cmd[0] == "python" else cmd[0]
    env = {**os.environ, READONLY_CONFIG_ENV: "1"}
    print(f"{spec.layer_id}: rebuilding from the live service: {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, check=True, env=env)
    if "{out}" in " ".join(spec.fetch_command):
        side = il.meta_path(target)
        meta = json.loads(side.read_text()) if side.exists() else {"fetched_utc": il.utc_now()}
    else:
        # Rebuilt in place (acquire_data.py); the previous bytes are still the
        # pinned release asset, so nothing is lost.
        shutil.copyfile(spec.cache_path, target)
        meta = {"fetched_utc": il.utc_now()}
    return target, meta


def diff_layers(spec: il.LayerSpec, old: Path, new: Path) -> list[str]:
    """Human-readable change summary between two vintages of one layer."""
    import geopandas as gpd

    a, b = gpd.read_parquet(old), gpd.read_parquet(new)
    lines = [f"features: {len(a):,} -> {len(b):,} ({len(b) - len(a):+,})"]
    key = spec.key_column
    if key and key in a.columns and key in b.columns:
        ka, kb = set(a[key].dropna().astype(str)), set(b[key].dropna().astype(str))
        added, removed = sorted(kb - ka), sorted(ka - kb)
        lines.append(f"{key}: {len(added)} added, {len(removed)} removed")
        if added:
            lines.append(f"  added:   {', '.join(added[:20])}{' ...' if len(added) > 20 else ''}")
        if removed:
            lines.append(
                f"  removed: {', '.join(removed[:20])}{' ...' if len(removed) > 20 else ''}"
            )
        if a[key].is_unique and b[key].is_unique:
            common = sorted(ka & kb)
            ga = a.assign(_k=a[key].astype(str)).set_index("_k").geometry
            gb = b.assign(_k=b[key].astype(str)).set_index("_k").geometry
            moved = [k for k in common if not ga[k].equals(gb[k])]
            lines.append(f"  geometry changed for {len(moved)} of {len(common)} shared {key}s")
            if moved:
                lines.append(f"    {', '.join(moved[:20])}{' ...' if len(moved) > 20 else ''}")
        else:
            lines.append(f"  ({key} is not unique; geometry changes not compared per key)")
    return lines


def cmd_refresh(args: argparse.Namespace) -> int:
    layers = _parse_layers(args.layers, args.all)
    lock = il.load_lock(args.lock)
    tag = args.tag or f"input-layers-{il.utc_now()[:10]}"
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], check=True, text=True, capture_output=True
    ).stdout.strip()
    changed = False
    with tempfile.TemporaryDirectory() as tmp_root:
        for layer_id in layers:
            spec = il.LAYERS[layer_id]
            staging = Path(tmp_root) / layer_id
            staging.mkdir()
            pinned = lock.get(layer_id)
            # Keep the pinned bytes before a rebuild can overwrite the cache in
            # place (acquire_data.py does); fall back to the release asset.
            old: Path | None = None
            if pinned:
                old_dir = staging / "pinned"
                old_dir.mkdir()
                if il.layer_status(layer_id, lock)["status"] == "valid":
                    old = old_dir / spec.cache_path.name
                    shutil.copyfile(spec.cache_path, old)
            candidate, meta = _build_candidate(spec, staging, args.from_cache)
            sha = sha256_of(candidate)
            print(f"\n== {layer_id}: candidate sha256 {sha}")
            if pinned and pinned["sha256"] == sha:
                print("   identical to the pinned snapshot; nothing to do")
                continue
            if pinned:
                if old is None:
                    old = _download_asset(
                        pinned["snapshot"]["tag"], pinned["snapshot"]["asset"], staging / "pinned"
                    )
                for line in diff_layers(spec, old, candidate):
                    print(f"   {line}")
            else:
                print(f"   first pin: {_feature_count(candidate):,} features")
            if args.no_upload:
                continue
            asset = staging / _asset_name(layer_id, sha)
            candidate.replace(asset)
            notes = (
                "Pinned input-layer snapshots (#277). Each asset's sha256, feature "
                "count and fetch date are in config/input_layers.lock.yaml."
            )
            _upload_asset(tag, asset, notes=notes)
            _install(asset, spec.cache_path)
            entry: dict[str, Any] = {
                "cache_path": str(spec.cache_path),
                "snapshot": {"tag": tag, "asset": asset.name},
                "sha256": sha,
                "bytes": asset.stat().st_size,
                "feature_count": _feature_count(asset),
                "fetched_utc": meta.get("fetched_utc"),
                "source_url": spec.source_url,
                "pinned_by_commit": commit,
            }
            for k in ("server_count", "host", "note"):
                if meta.get(k) is not None:
                    entry[k] = meta[k]
            lock[layer_id] = entry
            changed = True
            print(f"   pinned as {tag}/{asset.name}")
    if changed:
        il.write_lock(lock, args.lock)
        print(f"\nwrote {args.lock}; review the diff above and commit it through a PR.")
    return 0


# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--lock", type=Path, default=il.DEFAULT_LOCK_PATH)
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="compare each cache with its pin").set_defaults(fn=cmd_status)

    f = sub.add_parser("fetch", help="make each cache match its pin (what a run does)")
    f.add_argument("layers", nargs="*")
    f.set_defaults(fn=cmd_fetch)

    m = sub.add_parser("manifest", help="lock + verified cache hashes, as JSON")
    m.add_argument("--out")
    m.add_argument(
        "--header", action="store_true", help="print one line per layer instead of the JSON"
    )
    m.set_defaults(fn=cmd_manifest)

    r = sub.add_parser("refresh", help="take a new vintage and pin it (maintainer)")
    r.add_argument("layers", nargs="*")
    r.add_argument("--all", action="store_true")
    r.add_argument("--from-cache", action="store_true", help="pin the cache already on disk")
    r.add_argument("--tag", help="release tag (default input-layers-<today UTC>)")
    r.add_argument("--no-upload", action="store_true", help="print the diff only")
    r.set_defaults(fn=cmd_refresh)

    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
