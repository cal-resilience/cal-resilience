"""Pinned input layers: the lock that fixes which vintage a run reads (#277).

Five layers come from live services that republish without notice: the SWRCB
SABL service areas, DWR's SGMA/B118 basins (i08), DWR's i07 small water
systems, FEMA NFHL flood zones and CAL FIRE FHSZ. Re-fetching them on every
run let a layer change move results with no change to code, config or
methodology -- the SABL layer reassigned the same 136 Tehachapi facilities in
statewide-run-016 and back in run-017.

``config/input_layers.lock.yaml`` pins each one to a snapshot: a release asset
whose sha256, feature count and fetch date are recorded. A run makes its local
cache match the lock (``scripts/input_layers.py fetch``) and fails if it can't.
Taking a new vintage is a deliberate act (``scripts/input_layers.py refresh``)
that produces a reviewable diff and a lock change committed through a PR.

Layers fetched from static files with a recorded download sha256 (CGS tsunami,
the Census land mask, NOAA SLR) are already pinned by ``config/sources.yaml``
and are not listed here.
"""

from __future__ import annotations

import datetime as _dt
import os
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import yaml

from cal_resilience.data_sources import _dwr_sgma, _dwr_small_systems, _swrcb_sabl
from cal_resilience.data_sources import calfire_fhsz as _calfire_fhsz
from cal_resilience.data_sources import fema_nfhl as _fema_nfhl
from cal_resilience.data_sources._acquisition import sha256_of

DEFAULT_LOCK_PATH = Path("config/input_layers.lock.yaml")

LOCK_HEADER = """\
# Pinned input layers (#277). Written by `scripts/input_layers.py refresh`;
# do not edit by hand. A statewide run makes each cache below match its
# sha256 (`scripts/input_layers.py fetch`) and stops if it cannot.
# Taking a new vintage: `scripts/input_layers.py refresh <layer>`, review the
# printed diff, commit this file through a PR.
"""


@dataclass(frozen=True)
class LayerSpec:
    """One pinnable layer: where the scoring code reads it, and how to rebuild it."""

    layer_id: str
    cache_path: Path
    #: Column that identifies a feature across vintages, for the refresh diff.
    #: None when the layer has no stable key (FHSZ polygons are unkeyed).
    key_column: str | None
    #: Command that rebuilds ``cache_path`` from the live service. ``{out}``
    #: is replaced with the target path; a command without it rebuilds in place.
    fetch_command: tuple[str, ...]
    source_url: str


LAYERS: dict[str, LayerSpec] = {
    spec.layer_id: spec
    for spec in (
        LayerSpec(
            "swrcb_sabl",
            _swrcb_sabl.DEFAULT_LAYER_PATH,
            "SABL_PWSID",
            ("python", "scripts/prefetch_swrcb_sabl.py", "--out", "{out}"),
            _swrcb_sabl.SABL_FEATURE_LAYER_URL,
        ),
        LayerSpec(
            "dwr_sgma",
            _dwr_sgma.DEFAULT_LAYER_PATH,
            "Basin_Subbasin_Number",
            ("python", "scripts/prefetch_dwr_sgma.py", "--out", "{out}"),
            _dwr_sgma.SGMA_PRIORITIZATION_URL,
        ),
        LayerSpec(
            "dwr_small_systems",
            _dwr_small_systems.DEFAULT_LAYER_PATH,
            "PWSID",
            ("python", "scripts/prefetch_dwr_small_systems.py", "--out", "{out}"),
            _dwr_small_systems.I07_LAYER_URL,
        ),
        LayerSpec(
            "fema_nfhl",
            _fema_nfhl.DEFAULT_LAYER_PATH,
            "FLD_AR_ID",
            ("python", "scripts/acquire_data.py", "fema_nfhl", "--force"),
            _fema_nfhl.FEMA_FLOOD_ZONE_LAYER_URL,
        ),
        LayerSpec(
            "calfire_fhsz",
            _calfire_fhsz.DEFAULT_LAYER_PATH,
            None,
            ("python", "scripts/acquire_data.py", "calfire_fhsz", "--force"),
            "CAL FIRE FHSZ: SRA 2024 + LRA 2011 (config/sources.yaml calfire_fhsz)",
        ),
    )
}


def load_lock(path: Path = DEFAULT_LOCK_PATH) -> dict[str, dict[str, Any]]:
    """The pinned entries by layer id; empty when nothing is pinned yet."""
    if not path.exists():
        return {}
    doc = yaml.safe_load(path.read_text()) or {}
    return dict(doc.get("layers") or {})


def write_lock(layers: dict[str, dict[str, Any]], path: Path = DEFAULT_LOCK_PATH) -> None:
    """Rewrite the lock atomically, layers in a stable order."""
    ordered = {k: layers[k] for k in sorted(layers)}
    body = yaml.safe_dump({"layers": ordered}, sort_keys=False, default_flow_style=False)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(LOCK_HEADER + body)
    tmp.replace(path)


def layer_status(layer_id: str, lock: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Compare one layer's local cache with its pin.

    ``status`` is ``valid`` (cache matches the pin), ``missing`` (no cache),
    ``mismatch`` (cache differs from the pin) or ``unpinned`` (no lock entry).
    """
    spec = LAYERS[layer_id]
    entry = lock.get(layer_id)
    out: dict[str, Any] = {"layer": layer_id, "cache_path": str(spec.cache_path)}
    actual = sha256_of(spec.cache_path) if spec.cache_path.exists() else None
    out["sha256"] = actual
    if entry is None:
        out["status"] = "unpinned"
        return out
    out["pinned_sha256"] = entry["sha256"]
    out["snapshot"] = entry["snapshot"]
    if actual is None:
        out["status"] = "missing"
    elif actual == entry["sha256"]:
        out["status"] = "valid"
    else:
        out["status"] = "mismatch"
    return out


@cache
def _pin_for(layer_id: str, lock_path: str, cache_path: str, mtime_ns: int) -> dict[str, Any]:
    # Keyed on the cache's mtime so a re-fetch in the same process is noticed,
    # while the per-facility provenance path hashes each layer once.
    entry = load_lock(Path(lock_path)).get(layer_id)
    if entry is None:
        return {"snapshot": "unpinned"}
    if sha256_of(Path(cache_path)) != entry["sha256"]:
        return {"snapshot": "unpinned (cache differs from lock)"}
    return {"snapshot": entry["snapshot"]["tag"], "sha256": entry["sha256"]}


def pin_provenance(layer_id: str, lock_path: Path = DEFAULT_LOCK_PATH) -> dict[str, Any]:
    """The snapshot a layer's local cache corresponds to, for output provenance."""
    cache = LAYERS[layer_id].cache_path
    if not cache.exists():
        return {"snapshot": "no cache"}
    return _pin_for(layer_id, str(lock_path), str(cache), os.stat(cache).st_mtime_ns)


def utc_now() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def meta_path(out: Path) -> Path:
    """The fetch-metadata sidecar a prefetcher writes beside its cache."""
    return out.with_name(out.name + ".meta.json")


def write_geoparquet_atomic(gdf: Any, out: Path, meta: dict[str, Any]) -> None:
    """Write a prefetched layer and its fetch metadata without a torn file.

    The GeoParquet goes to a temp file in the same directory and is renamed
    over ``out``, so an interrupted prefetch leaves the previous cache intact
    rather than a half-written one. ``meta`` (server count, kept count, host,
    fetch time) lands beside it as ``<out>.meta.json`` for the lock.
    """
    import json

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    gdf.to_parquet(tmp)
    tmp.replace(out)
    mtmp = meta_path(out).with_suffix(".tmp")
    mtmp.write_text(json.dumps({"fetched_utc": utc_now(), **meta}, indent=2) + "\n")
    mtmp.replace(meta_path(out))
