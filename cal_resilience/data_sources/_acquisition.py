"""External data-acquisition framework.

Cal Resilience pulls polygons, rasters, and tabular layers from a handful
of state and federal agencies (CAL FIRE, FEMA, USGS, OPC, CGS). None of
this data is committed to the repo — it lives under ``data/interim/`` and
is gitignored — but every dataset is *described* in
``config/sources.yaml`` so an analyst on a fresh checkout can reproduce
the cache with a single command.

This module is the framework that turns a ``sources.yaml`` entry into a
ready-to-use file on disk. It does not perform any downloads at import
time, never hits the network during normal pipeline runs, and never
falls back to a guessed URL — every URL is read straight out of
``sources.yaml`` so the audit trail is in one place.

Two acquisition paths are supported, picked per-source by the YAML:

* **Simple file downloads.** ``download.files`` is a list of
  ``{url, target, sha256, unpack_to?}`` entries. For each entry the
  framework GETs the URL, writes it to ``target``, optionally extracts
  it as a zip into ``unpack_to``, and verifies (or populates) the
  ``sha256``. This path covers most state agencies that publish a
  zipped shapefile or geodatabase.
* **Processor-driven acquisitions.** When a source needs paging through
  an ArcGIS REST endpoint, merging two layers, or any other multi-step
  fetch, ``download.processor`` names a function in
  :data:`PROCESSORS` that does the work end-to-end. CAL FIRE FHSZ is
  the canonical example — SRA and LRA come from two MapServer layers,
  each paged 1,000 features at a time, then merged into one
  GeoParquet for fast point-in-polygon lookup.

Both paths converge on a final ``download.processed.path`` artefact
that the corresponding :class:`DataSource` subclass actually loads.

The first successful download populates the ``sha256`` field (and the
processed-artefact ``sha256``) by re-writing ``config/sources.yaml``
in place. Subsequent runs verify the on-disk bytes against that
checksum and refuse to use a layer that has drifted. Pass ``force=True``
to ignore both ``sha256`` mismatches and pre-existing files and start
over from a clean slate.

A run never writes tracked config (#372). A processed artefact that was
rebuilt with different bytes keeps the recorded hash in ``sources.yaml``
and has the observed hash written to a run-local sidecar,
:data:`OBSERVED_HASHES_PATH`, instead. With
``CAL_RESILIENCE_READONLY_CONFIG=1`` set (the statewide runners set it),
*every* write — a first record and a ``force`` re-stamp included — goes
to the sidecar. Recording into ``sources.yaml`` is a maintainer action,
done locally and committed deliberately.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import logging
import os
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger(__name__)

DEFAULT_SOURCES_PATH = Path("config/sources.yaml")
# Run-local record of hashes observed but not written to sources.yaml (#372).
# Relative to the CWD, like every data/interim workspace; gitignored.
OBSERVED_HASHES_PATH = Path("data/interim/acquisition_hashes.json")
READONLY_CONFIG_ENV = "CAL_RESILIENCE_READONLY_CONFIG"
DEFAULT_USER_AGENT = "cal-resilience-acquisition/0.1 (+https://github.com/cal-resilience)"

# --------------------------------------------------------------------------- #
# Per-source processors
# --------------------------------------------------------------------------- #
# A processor takes (workspace_dir, processor_config, processed_target) and
# is responsible for putting the final artefact at ``processed_target``. It
# is also free to ignore ``download.files`` entirely (CAL FIRE does this:
# the ArcGIS REST endpoints are paged inside the processor itself).
ProcessorFn = Callable[[Path, dict[str, Any], Path], None]
PROCESSORS: dict[str, ProcessorFn] = {}


def register_processor(name: str) -> Callable[[ProcessorFn], ProcessorFn]:
    """Decorator that registers a processor under a stable string id."""

    def deco(fn: ProcessorFn) -> ProcessorFn:
        if name in PROCESSORS:
            raise ValueError(f"processor {name!r} already registered")
        PROCESSORS[name] = fn
        return fn

    return deco


# --------------------------------------------------------------------------- #
# YAML helpers
# --------------------------------------------------------------------------- #
def _load_sources_doc(sources_path: Path) -> dict[str, Any]:
    with sources_path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _get_source_record(sources_path: Path, source_id: str) -> dict[str, Any]:
    doc = _load_sources_doc(sources_path)
    sources = doc.get("sources") or {}
    if source_id not in sources:
        known = ", ".join(sorted(sources)) or "(none)"
        raise KeyError(f"source {source_id!r} not in {sources_path}. Known: {known}")
    record = sources[source_id]
    if not isinstance(record, dict):
        raise TypeError(f"source {source_id!r} must be a mapping, got {type(record).__name__}")
    return record


def _patch_sha256(sources_path: Path, dotted_path: list[str | int], new_sha256: str) -> None:
    """Replace ``sha256: null`` (or an old hash) at a given YAML path in place.

    Uses targeted line-based regex rather than a full PyYAML round-trip
    because PyYAML drops comments on dump, and ``sources.yaml`` carries a
    lot of human-written context. The replacement matches only the line
    immediately after the matching scope, which is the pattern we always
    write.
    """
    text = sources_path.read_text(encoding="utf-8")

    # Walk the doc to find the line range we need to scope the replacement.
    # We do this by re-parsing and computing line numbers via a tiny ad-hoc
    # tokeniser, which is good enough for the indentation style used here.
    doc = yaml.safe_load(text) or {}
    cursor: Any = doc
    for step in dotted_path[:-1]:
        cursor = cursor[step]
    leaf_key = dotted_path[-1]
    if leaf_key != "sha256":
        raise ValueError("only the sha256 leaf is patchable")

    # Use a regex pass keyed off the ``url:`` (or ``path:``) line preceding
    # the sha256, so we know which one to patch.
    target_url = cursor.get("url") or cursor.get("path")
    if not target_url:
        raise ValueError("cannot patch sha256: parent record has no url or path")

    # YAML allows the url/path line to be a plain mapping entry or a list
    # item (``- url: ...``). The optional ``- `` group eats the list marker
    # so the indent we capture is what the *value-level* keys (sha256, etc.)
    # share with this anchor line.
    pattern = re.compile(
        r"(?m)^(?P<indent>[ \t]+)(?:-[ \t]+)?(?:url|path):[ \t]*[\"']?"
        + re.escape(str(target_url))
        + r"[\"']?[ \t]*$"
    )
    m = pattern.search(text)
    if m is None:
        raise RuntimeError(
            f"could not locate the YAML line for url/path={target_url!r} in {sources_path}"
        )
    indent = m.group("indent")
    # If the anchor line was a list item, every sibling key (sha256 included)
    # is indented two spaces deeper than ``indent``.
    line_with_dash = text[m.start() : m.end()]
    sibling_indent = (
        indent + "  " if line_with_dash[len(indent) : len(indent) + 2] == "- " else indent
    )
    # Find the sha256 line within this record only: the tail up to the first
    # line indented less than its keys. Searching further would patch the next
    # record's hash when this one has no ``sha256:`` key.
    tail = text[m.end() :]
    lines = tail.split("\n")
    pos, end = len(lines[0]) + 1, len(tail)
    for line in lines[1:]:
        body = line.strip()
        if body and not body.startswith("#") and not line.startswith(sibling_indent):
            end = pos
            break
        pos += len(line) + 1
    tail = tail[:end]
    # Trailing whitespace and a YAML-style ``#`` comment after the value are
    # both tolerated; the comment is dropped from the rewritten line.
    sha_pattern = re.compile(
        r"(?m)^"
        + re.escape(sibling_indent)
        + r"sha256:[ \t]*(?:null|~|None|\"[^\"]*\"|'[^']*')[ \t]*(?:#[^\n]*)?$"
    )
    sha_m = sha_pattern.search(tail)
    if sha_m is None:
        raise RuntimeError(
            f"could not locate sha256 line near url/path={target_url!r} in {sources_path}; "
            "add `sha256: null` under it"
        )
    new_line = f'{sibling_indent}sha256: "{new_sha256}"'
    abs_start = m.end() + sha_m.start()
    abs_end = m.end() + sha_m.end()
    sources_path.write_text(text[:abs_start] + new_line + text[abs_end:], encoding="utf-8")


# --------------------------------------------------------------------------- #
# Checksums and downloads
# --------------------------------------------------------------------------- #
def sha256_of(path: Path, *, chunk_size: int = 1 << 20) -> str:
    """Streaming SHA-256 of a file's bytes."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()


def _http_download(url: str, target: Path, *, user_agent: str = DEFAULT_USER_AGENT) -> None:
    """Stream ``url`` to ``target`` using stdlib only.

    No ``requests`` dependency; we go through ``urllib.request`` so the
    framework stays lean enough for the Colab-deploy constraint
    documented in ``pyproject.toml``. Errors are wrapped with the
    URL for debuggability.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": user_agent})
    log.info("downloading %s → %s", url, target)
    try:
        with urllib.request.urlopen(req) as resp, target.open("wb") as out:
            shutil.copyfileobj(resp, out)
    except (urllib.error.URLError, TimeoutError) as exc:
        target.unlink(missing_ok=True)
        raise RuntimeError(f"download failed for {url}: {exc}") from exc


def _unpack_zip(zip_path: Path, target_dir: Path) -> None:
    """Extract ``zip_path`` into ``target_dir``."""
    target_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(target_dir)


def _config_is_readonly() -> bool:
    """True when ``$CAL_RESILIENCE_READONLY_CONFIG`` forbids writing sources.yaml."""
    return os.environ.get(READONLY_CONFIG_ENV, "").strip().lower() not in ("", "0", "false", "no")


def _dotted_key(dotted_path: list[str | int]) -> str:
    return ".".join(str(s) for s in dotted_path)


def _load_observed_hashes() -> dict[str, Any]:
    if not OBSERVED_HASHES_PATH.exists():
        return {}
    try:
        return json.loads(OBSERVED_HASHES_PATH.read_text())
    except (OSError, ValueError):
        log.warning("ignoring unreadable %s", OBSERVED_HASHES_PATH)
        return {}


def _record_observed_hash(
    dotted_path: list[str | int], expected: str | None, actual: str, *, reason: str
) -> None:
    """Record ``actual`` in the run-local sidecar instead of ``sources.yaml``.

    Written atomically (temp file + rename) so an interrupted run cannot
    leave a half-written JSON behind.
    """
    data = _load_observed_hashes()
    data[_dotted_key(dotted_path)] = {
        "source_id": str(dotted_path[1]) if len(dotted_path) > 1 else None,
        "recorded": expected,
        "observed": actual,
        "observed_utc": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "reason": reason,
    }
    OBSERVED_HASHES_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = OBSERVED_HASHES_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    tmp.replace(OBSERVED_HASHES_PATH)
    log.info(
        "recorded observed sha256 for %s in %s", _dotted_key(dotted_path), OBSERVED_HASHES_PATH
    )


def _write_hash(
    sources_path: Path,
    dotted_path: list[str | int],
    expected: str | None,
    actual: str,
    *,
    reason: str,
) -> None:
    """Write ``actual`` into sources.yaml, unless config is read-only for this run."""
    if _config_is_readonly():
        log.warning(
            "%s is set: not writing sha256 for %s into %s (%s); recorded in %s instead",
            READONLY_CONFIG_ENV,
            _dotted_key(dotted_path),
            sources_path,
            reason,
            OBSERVED_HASHES_PATH,
        )
        _record_observed_hash(dotted_path, expected, actual, reason=reason)
        return
    _patch_sha256(sources_path, dotted_path, actual)


def _verify_or_record_sha256(
    sources_path: Path,
    dotted_path: list[str | int],
    expected: str | None,
    actual: str,
    *,
    force: bool = False,
    reproducible: bool = True,
) -> str:
    """Verify a download against the YAML-recorded sha256, or record the new hash.

    Returns ``actual``, the hash of the bytes on disk.

    Behaviour by case:

    * No recorded hash → record ``actual`` (regardless of ``force``).
    * Recorded hash matches ``actual`` → keep it, nothing to do.
    * Recorded hash differs from ``actual``:

      - processed artefact (``reproducible=False``), ``force=False`` → warn
        and record ``actual`` in the run-local sidecar; ``sources.yaml`` is
        left untouched (#372).
      - downloaded file, ``force=False`` → raise :class:`RuntimeError`. This
        guard protects against silently accepting a corrupted or drifted
        artefact.
      - ``force=True`` → the caller has explicitly asked to re-acquire, so
        overwrite the recorded hash with ``actual`` and log the change.

    Every write to ``sources.yaml`` goes to the sidecar instead when
    ``$CAL_RESILIENCE_READONLY_CONFIG`` is set.
    """
    if expected and expected != actual:
        if not reproducible and not force:
            # A PROCESSED artefact is built here, not fetched. GeoParquet and
            # friends are not byte-reproducible across geopandas / pyarrow /
            # GDAL versions -- row order, compression metadata and dictionary
            # encoding all drift -- so a mismatch says "this box has different
            # library versions", not "the data is wrong". Failing on it made
            # fema_nfhl, calfire_fhsz and cgs_tsunami all exit non-zero on a
            # clean EC2 run while the layers themselves were perfectly usable.
            #
            # The change is still reported and the observed hash still kept: it
            # has diagnostic value. It is simply not an integrity guarantee
            # about anything external, so it must not be able to fail a run --
            # and a run must not rewrite tracked config either (#372), so the
            # observed hash goes to the run-local sidecar, not sources.yaml.
            log.warning(
                "sha256 changed for %s (recorded %s, now %s). This is a "
                "locally built artefact and is not byte-reproducible across "
                "library versions; keeping the recorded hash and noting the "
                "observed one in %s. Verify the CONTENT if this is "
                "unexpected -- the hash alone cannot tell you.",
                _dotted_key(dotted_path),
                expected,
                actual,
                OBSERVED_HASHES_PATH,
            )
            _record_observed_hash(dotted_path, expected, actual, reason="processed_rebuild")
            return actual
        if not force:
            raise RuntimeError(
                f"sha256 mismatch for {dotted_path}: "
                f"expected {expected!r}, got {actual!r}. "
                "Pass --force to overwrite, or restore the original file."
            )
        log.warning(
            "force: re-stamping sha256 for %s (was %s, now %s)",
            _dotted_key(dotted_path),
            expected,
            actual,
        )
        _write_hash(sources_path, dotted_path, expected, actual, reason="force")
        return actual
    if not expected:
        log.info("recording sha256=%s for %s", actual, _dotted_key(dotted_path))
        _write_hash(sources_path, dotted_path, expected, actual, reason="first_record")
    return actual


def _purge_processor_cache(workspace: Path) -> None:
    """Remove a source's stale processor intermediates for a clean re-page.

    Called only on a forced re-acquire. Clears the ArcGIS per-batch resume
    cache (``<workspace>/batches/``), the skipped-OBJECTID sidecar, and any
    intermediate GeoJSON a prior run left behind, so a new vintage cannot be
    stitched together from another vintage's cached batches. Downloaded
    source files (zips, unpacked shapefiles) are left alone — the
    file-download step re-fetches and re-unpacks those.
    """
    batches = workspace / "batches"
    if batches.exists():
        shutil.rmtree(batches)
        log.info("force: cleared batch cache %s", batches)
    stale_files = [workspace / "skipped_objectids.json", *sorted(workspace.glob("*.geojson"))]
    for stale in stale_files:
        if stale.exists():
            stale.unlink()
            log.info("force: removed stale intermediate %s", stale)


# --------------------------------------------------------------------------- #
# Public entry points
# --------------------------------------------------------------------------- #
def dataset_status(source_id: str, *, sources_path: Path = DEFAULT_SOURCES_PATH) -> dict[str, Any]:
    """Return the on-disk state of every artefact a source declares.

    Status values per artefact:

    * ``"missing"`` — the file is not present.
    * ``"present_no_checksum"`` — file present, no sha256 recorded yet.
    * ``"valid"`` — file present, sha256 matches. A processed artefact
      also counts as valid when it matches the hash this box observed and
      recorded in the run-local sidecar (#372); its entry then carries
      ``"verified_against": "observed"``.
    * ``"stale"`` — file present, sha256 differs from the recorded value.
    """
    record = _get_source_record(sources_path, source_id)
    download = record.get("download")
    out: dict[str, Any] = {
        "source_id": source_id,
        "name": record.get("name"),
        "vintage": record.get("vintage"),
        "files": [],
        "processed": None,
        "has_processor": False,
    }
    if download is None:
        out["overall"] = "no_download_block"
        return out

    for entry in download.get("files") or []:
        out["files"].append(_artefact_status(Path(entry["target"]), entry.get("sha256")))

    processed = (download.get("processed") or {}) if download else {}
    if processed:
        observed = _load_observed_hashes().get(
            _dotted_key(["sources", source_id, "download", "processed", "sha256"]), {}
        )
        out["processed"] = _artefact_status(
            Path(processed["path"]), processed.get("sha256"), observed.get("observed")
        )

    if download.get("processor"):
        out["has_processor"] = True

    statuses = [a["status"] for a in out["files"]]
    if out["processed"]:
        statuses.append(out["processed"]["status"])
    if not statuses:
        out["overall"] = "no_artefacts_declared"
    elif all(s == "valid" for s in statuses):
        out["overall"] = "valid"
    elif any(s == "stale" for s in statuses):
        out["overall"] = "stale"
    elif any(s == "missing" for s in statuses):
        out["overall"] = "missing"
    else:
        out["overall"] = "present_no_checksum"
    return out


def _artefact_status(
    path: Path, expected_sha: str | None, observed_sha: str | None = None
) -> dict[str, Any]:
    if not path.exists():
        return {"path": str(path), "status": "missing", "sha256": None}
    actual = sha256_of(path)
    if not expected_sha:
        if observed_sha and actual == observed_sha:
            return {
                "path": str(path),
                "status": "valid",
                "sha256": actual,
                "verified_against": "observed",
            }
        return {"path": str(path), "status": "present_no_checksum", "sha256": actual}
    if actual == expected_sha:
        return {"path": str(path), "status": "valid", "sha256": actual}
    if observed_sha and actual == observed_sha:
        return {
            "path": str(path),
            "status": "valid",
            "sha256": actual,
            "expected": expected_sha,
            "verified_against": "observed",
        }
    return {"path": str(path), "status": "stale", "sha256": actual, "expected": expected_sha}


def download_dataset(
    source_id: str,
    *,
    force: bool = False,
    sources_path: Path = DEFAULT_SOURCES_PATH,
) -> dict[str, Any]:
    """Acquire the dataset declared under ``sources.<source_id>`` in YAML.

    Parameters
    ----------
    source_id
        Key under ``sources:`` in ``config/sources.yaml``.
    force
        Re-acquire from scratch. Re-download every file (and re-run every
        processor) even if the artefact already exists, and **overwrite**
        the recorded sha256 in place when the freshly computed hash differs
        — so ``--force`` is the supported way to adopt a new vintage.
        Before re-running a processor, its stale cache for this source is
        purged (ArcGIS per-batch resume files, ``skipped_objectids.json``,
        and intermediate outputs) so the re-page cannot mix vintages.
        Without ``force``, present files with matching hashes are kept and a
        hash *mismatch* raises rather than silently overwriting.
    sources_path
        Override the default ``config/sources.yaml`` location (mostly used
        in tests).

    Returns
    -------
    dict
        Final :func:`dataset_status` for the source after the download.
    """
    record = _get_source_record(sources_path, source_id)
    download = record.get("download")
    if not download:
        raise ValueError(
            f"source {source_id!r} has no download: block in {sources_path}; "
            "add one or fetch the file manually."
        )

    workspace = Path("data/interim") / source_id
    workspace.mkdir(parents=True, exist_ok=True)

    # ----- Simple files -------------------------------------------------- #
    for idx, entry in enumerate(download.get("files") or []):
        target = Path(entry["target"])
        sha_path: list[str | int] = ["sources", source_id, "download", "files", idx, "sha256"]
        if target.exists() and not force and entry.get("sha256"):
            actual = sha256_of(target)
            _verify_or_record_sha256(sources_path, sha_path, entry.get("sha256"), actual)
            log.info("file present and verified: %s", target)
        elif not entry.get("url"):
            # obtained by request, not downloadable (e.g. HPI 3.0): never deleted
            # or fetched here; say how to get it, then verify it like any other
            if not target.exists():
                raise FileNotFoundError(
                    f"{source_id}: {target} cannot be downloaded. "
                    + " ".join(str(entry.get("obtain", "Obtain it manually.")).split())
                )
            _verify_or_record_sha256(sources_path, sha_path, entry.get("sha256"), sha256_of(target))
        else:
            if target.exists() and force:
                target.unlink()
            _http_download(entry["url"], target)
            actual = sha256_of(target)
            _verify_or_record_sha256(
                sources_path, sha_path, entry.get("sha256"), actual, force=force
            )
        if entry.get("unpack_to"):
            _unpack_zip(target, Path(entry["unpack_to"]))

    # ----- Processor ---------------------------------------------------- #
    processor_name = download.get("processor")
    processed = download.get("processed") or {}
    if processor_name:
        if processor_name not in PROCESSORS:
            raise KeyError(
                f"processor {processor_name!r} (declared by {source_id}) is not registered. "
                f"Known: {sorted(PROCESSORS)}"
            )
        processor_cfg = download.get("processor_config") or {}
        processed_path = Path(processed["path"]) if processed else workspace / "processed.bin"
        if processed_path.exists() and not force and processed.get("sha256"):
            actual = sha256_of(processed_path)
            _verify_or_record_sha256(
                sources_path,
                ["sources", source_id, "download", "processed", "sha256"],
                processed.get("sha256"),
                actual,
                reproducible=False,
            )
            log.info("processed artefact present and verified: %s", processed_path)
        else:
            if force:
                # A forced re-acquire must not reuse a prior vintage's
                # partial state: clear the resume cache + intermediates so
                # the processor re-pages from scratch. (The non-force path
                # deliberately keeps the cache to resume an interrupted run.)
                if processed_path.exists():
                    processed_path.unlink()
                _purge_processor_cache(workspace)
            log.info("running processor %s for %s", processor_name, source_id)
            PROCESSORS[processor_name](workspace, processor_cfg, processed_path)
            if not processed_path.exists():
                raise RuntimeError(
                    f"processor {processor_name!r} returned without writing {processed_path}"
                )
            actual = sha256_of(processed_path)
            _verify_or_record_sha256(
                sources_path,
                ["sources", source_id, "download", "processed", "sha256"],
                processed.get("sha256"),
                actual,
                force=force,
                reproducible=False,
            )

    return dataset_status(source_id, sources_path=sources_path)


# --------------------------------------------------------------------------- #
# Built-in processors
# --------------------------------------------------------------------------- #
def _arcgis_paged_download(layer_url: str, target_geojson: Path, *, page_size: int = 1000) -> int:
    """Page through an ArcGIS REST FeatureServer/MapServer layer as GeoJSON.

    Writes a single GeoJSON FeatureCollection to ``target_geojson`` and
    returns the feature count. The features are ordered by ``OBJECTID``
    so re-runs produce byte-identical output (which is what makes the
    sha256 verification meaningful for this acquisition path).
    """
    base_query = f"{layer_url.rstrip('/')}/query"
    common = {
        "where": "1=1",
        "outFields": "*",
        "outSR": "4326",
        "f": "geojson",
        "orderByFields": "OBJECTID",
        "resultRecordCount": str(page_size),
    }
    offset = 0
    all_features: list[dict[str, Any]] = []
    while True:
        params = {**common, "resultOffset": str(offset)}
        url = f"{base_query}?{urllib.parse.urlencode(params)}"
        log.info("ArcGIS page offset=%d → %s", offset, layer_url)
        req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_USER_AGENT})
        with urllib.request.urlopen(req) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if "error" in payload:
            raise RuntimeError(f"ArcGIS error at offset={offset}: {payload['error']}")
        features = payload.get("features") or []
        all_features.extend(features)
        if len(features) < page_size:
            break
        offset += page_size
    target_geojson.parent.mkdir(parents=True, exist_ok=True)
    with target_geojson.open("w", encoding="utf-8") as fh:
        # Stable serialisation so re-runs match byte-for-byte.
        json.dump(
            {"type": "FeatureCollection", "features": all_features},
            fh,
            indent=None,
            separators=(",", ":"),
            sort_keys=True,
            ensure_ascii=False,
        )
    return len(all_features)


@register_processor("calfire_fhsz")
def _process_calfire_fhsz(workspace: Path, cfg: dict[str, Any], processed_target: Path) -> None:
    """Fetch CAL FIRE SRA + LRA layers and merge into one GeoParquet.

    Reads two ArcGIS REST MapServer layer URLs out of ``cfg``, pages
    each as GeoJSON, normalises the class column to ``HAZ_CLASS``, and
    writes a unified ``(geometry, HAZ_CLASS, source_layer)`` GeoParquet
    to ``processed_target``.
    """
    import geopandas as gpd
    import pandas as pd

    sra_url = cfg["sra_layer_url"]
    lra_url = cfg["lra_layer_url"]
    page_size = int(cfg.get("page_size", 1000))

    sra_geojson = workspace / "sra.geojson"
    lra_geojson = workspace / "lra.geojson"
    n_sra = _arcgis_paged_download(sra_url, sra_geojson, page_size=page_size)
    n_lra = _arcgis_paged_download(lra_url, lra_geojson, page_size=page_size)
    log.info("CAL FIRE: SRA=%d features, LRA=%d features", n_sra, n_lra)

    sra = gpd.read_file(sra_geojson)
    lra = gpd.read_file(lra_geojson)
    # Make the class column name uniform across releases. CAL FIRE has
    # released the FHSZ class field under several names over the years:
    # 2024 SRA uses ``FHSZ_Descr`` (string: "Moderate" / "High" / "Very
    # High"), 2007/2011 layers use ``HAZ_CLASS``, some legacy releases
    # use ``HAZARD_CLASS`` or a column literally called ``FHSZ`` that
    # contains either a class string or an integer code. We prefer
    # explicit *_Descr / *_Description columns because they carry the
    # human-readable string; fall back through the older spellings.
    candidate_class_cols = (
        "HAZ_CLASS",
        "FHSZ_Descr",
        "FHSZ_Description",
        "HAZARD_CLASS",
        "haz_class",
        "FHSZ",
    )
    for gdf, layer in ((sra, "SRA"), (lra, "LRA")):
        if "HAZ_CLASS" not in gdf.columns:
            for cand in candidate_class_cols:
                if cand in gdf.columns and gdf[cand].dtype == object:
                    gdf.rename(columns={cand: "HAZ_CLASS"}, inplace=True)
                    break
        gdf["source_layer"] = layer
    keep = ["HAZ_CLASS", "source_layer", "geometry"]
    sra = sra[[c for c in keep if c in sra.columns]]
    lra = lra[[c for c in keep if c in lra.columns]]
    combined = gpd.GeoDataFrame(
        pd.concat([sra, lra], ignore_index=True), geometry="geometry", crs=sra.crs
    )
    if combined.crs is not None and combined.crs.to_epsg() != 4326:
        combined = combined.to_crs(epsg=4326)
    processed_target.parent.mkdir(parents=True, exist_ok=True)
    combined.to_parquet(processed_target, index=False)
    log.info("wrote %s (%d rows)", processed_target, len(combined))


def _single_shapefile(raw_dir: Path, pattern: str) -> Path:
    """The one shapefile matching ``pattern`` under an unpacked ``raw_dir``."""
    if not raw_dir.exists():
        raise FileNotFoundError(
            f"expected unpacked Census TIGER files at {raw_dir}; did the file download step run?"
        )
    found = sorted(raw_dir.glob(f"**/{pattern}"))
    if len(found) != 1:
        raise FileNotFoundError(f"expected one {pattern} under {raw_dir}, found {len(found)}")
    return found[0]


@register_processor("census_tracts_2020")
def _process_census_tracts_2020(
    workspace: Path, cfg: dict[str, Any], processed_target: Path
) -> None:
    """2020 California census tracts -> GeoParquet (native NAD83, EPSG:4269).

    The unit of analysis for the tract surface (``tract_surface.md`` section 1).
    Kept in the native lat/lon CRS because LOCA2 cells are lat/lon boxes; the
    weights code projects to EPSG:3310 only where it measures area.
    """
    import geopandas as gpd

    shp = _single_shapefile(workspace / "raw", "tl_2020_06_tract.shp")
    gdf = gpd.read_file(shp)
    gdf = gdf[gdf["STATEFP"] == "06"]
    keep = ["GEOID", "COUNTYFP", "TRACTCE", "NAMELSAD", "ALAND", "AWATER", "geometry"]
    gdf = gdf[keep].sort_values("GEOID").reset_index(drop=True)
    processed_target.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_parquet(processed_target, index=False)
    log.info("wrote %s (%d tracts)", processed_target, len(gdf))


@register_processor("census_blocks_2020")
def _process_census_blocks_2020(
    workspace: Path, cfg: dict[str, Any], processed_target: Path
) -> None:
    """2020 California census blocks with population -> GeoParquet (EPSG:4269).

    Keeps every block with land **or** residents (``ALAND20 > 0 or POP20 > 0``).
    Most water-only blocks are empty, but 71 statewide hold 979 residents
    (houseboats, marinas). They carry population weight and no land weight;
    dropping them would erase those people from the population-weighted
    surface. Each block's 2020 population
    (``POP20``) and land area (``ALAND20``) are what the tract weights split
    across LOCA2 cells (``tract_surface.md`` section 3). ``tract_geoid`` is the
    block GEOID's first 11 characters (state + county + tract).
    """
    import geopandas as gpd

    shp = _single_shapefile(workspace / "raw", "tl_2020_06_tabblock20.shp")
    gdf = gpd.read_file(shp)
    gdf = gdf[(gdf["STATEFP20"] == "06") & ((gdf["ALAND20"] > 0) | (gdf["POP20"] > 0))].copy()
    gdf["tract_geoid"] = gdf["GEOID20"].str[:11]
    keep = [
        "GEOID20",
        "tract_geoid",
        "COUNTYFP20",
        "UR20",
        "POP20",
        "HOUSING20",
        "ALAND20",
        "AWATER20",
        "geometry",
    ]
    gdf = gdf[keep].sort_values("GEOID20").reset_index(drop=True)
    processed_target.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_parquet(processed_target, index=False)
    log.info(
        "wrote %s (%d blocks with land or residents, population %d)",
        processed_target,
        len(gdf),
        # nan-ok: POP20 is a Census count with no missing values; log line only
        int(gdf["POP20"].sum()),
    )


@register_processor("ca_land_mask")
def _process_ca_land_mask(workspace: Path, cfg: dict[str, Any], processed_target: Path) -> None:
    """Filter the Census TIGER national states layer to California and reproject.

    Reads the unpacked national-states shapefile under
    ``data/interim/ca_land_mask/raw/``, keeps only the row whose
    ``STATEFP`` is ``"06"`` (California's FIPS code), reprojects to
    EPSG:3310 (California Albers, metres), and writes a single-feature
    GeoParquet at the configured ``processed.path``.

    California Albers is the same projection
    :func:`CalFireFhszSource.multi_ring_exposure` uses for distance and
    area work, so the wildfire ring-clipping operation can take this
    layer as-is without re-projection on every facility call.
    """
    import geopandas as gpd

    raw_dir = workspace / "raw"
    if not raw_dir.exists():
        raise FileNotFoundError(
            f"expected unpacked Census TIGER files at {raw_dir}; did the file download step run?"
        )
    shp_candidates = sorted(raw_dir.glob("**/cb_*_us_state*.shp"))
    if not shp_candidates:
        raise FileNotFoundError(
            f"no Census TIGER state shapefile under {raw_dir}; expected cb_*_us_state*.shp"
        )
    log.info("loading Census TIGER states layer from %s", shp_candidates[0])
    gdf = gpd.read_file(shp_candidates[0])
    if "STATEFP" not in gdf.columns:
        raise ValueError(f"states shapefile missing STATEFP column; got {list(gdf.columns)}")
    california = gdf[gdf["STATEFP"] == "06"]
    if len(california) != 1:
        raise ValueError(
            f"expected exactly one California row, got {len(california)} "
            f"(STATEFP filter against TIGER 2023)"
        )
    california = california.to_crs(epsg=3310)
    # Carry only the geometry + a couple of identifying columns.
    keep = [c for c in ("STATEFP", "STATE_NAME", "geometry") if c in california.columns]
    california = california[keep]
    processed_target.parent.mkdir(parents=True, exist_ok=True)
    california.to_parquet(processed_target, index=False)
    log.info(
        "wrote %s (1 polygon, EPSG:3310, area %.0f km²)",
        processed_target,
        float(california.geometry.iloc[0].area) / 1_000_000.0,
    )


def _arcgis_fetch_with_retry(url: str, *, attempts: int = 5, timeout: int = 180) -> dict:
    """GET an ArcGIS REST URL with exponential-backoff retry on transient 5xx.

    FEMA NFHL specifically returns intermittent HTTP 500 on perfectly
    valid queries; the request typically succeeds on retry. We wait
    2^n seconds (2, 4, 8, 16) between attempts.
    """
    import time as _time

    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if 500 <= exc.code < 600 and attempt < attempts - 1:
                wait = 2 ** (attempt + 1)
                log.warning(
                    "ArcGIS HTTP %d on attempt %d/%d; sleeping %ds",
                    exc.code,
                    attempt + 1,
                    attempts,
                    wait,
                )
                _time.sleep(wait)
                continue
            raise
        except (TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt < attempts - 1:
                wait = 2 ** (attempt + 1)
                log.warning(
                    "ArcGIS network error %r on attempt %d/%d; sleeping %ds",
                    exc,
                    attempt + 1,
                    attempts,
                    wait,
                )
                _time.sleep(wait)
                continue
            raise
    raise RuntimeError(f"ArcGIS fetch failed after {attempts} attempts; last={last_exc!r}")


def _arcgis_fetch_ids(
    base_query: str,
    object_ids: list[int],
    common: dict[str, str],
    *,
    attempts: int = 3,
    extra: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Query one OBJECTID batch and return the raw ArcGIS payload.

    Thin wrapper that builds the ``objectIds=...`` query from an id list
    and delegates to :func:`_arcgis_fetch_with_retry`. Kept as its own
    seam so the bisect logic (and tests) can drive fetches by *id list*
    rather than by pre-baked URL.
    """
    params = {**common, "objectIds": ",".join(str(x) for x in object_ids)}
    if extra:
        params.update(extra)
    url = f"{base_query}?{urllib.parse.urlencode(params)}"
    return _arcgis_fetch_with_retry(url, attempts=attempts)


def _fetch_batch_bisected(
    base_query: str,
    object_ids: list[int],
    common: dict[str, str],
    skipped: list[int],
    *,
    attempts: int = 3,
    geometry_precision_fallback: int | None = 4,
) -> list[dict[str, Any]]:
    """Fetch features for ``object_ids``, splitting the batch on persistent 5xx.

    FEMA NFHL (and ArcGIS services generally) return a deterministic HTTP
    500 when the *combined* GeoJSON response for a batch exceeds a
    server-side serialisation limit — a handful of California SFHA
    polygons carry hundreds of thousands of vertices (OBJECTID 902813 is
    ~591k vertices), so an unlucky batch of 250 ids can blow the limit
    even though every id serialises fine on its own. The old multi-pass
    retry loop could never clear such a batch: the *whole* 250-id request
    500s on every pass, so the run deferred it forever.

    The fix is to treat a persistent batch failure as "too big / too
    complex to serialise together" and **bisect**: split the id list in
    half and retry each half. Recursion bottoms out at a single OBJECTID,
    at which point we

    1. try a reduced-precision fallback (``geometryPrecision``) so a lone
       oversized geometry can still be salvaged (at slightly coarser
       coordinates), and
    2. if even that 500s, record the OBJECTID in ``skipped`` and drop it,
       so one genuinely un-serialisable feature can never wedge the run.

    Transient 5xx / timeouts are already absorbed by the exponential
    backoff inside :func:`_arcgis_fetch_with_retry`; we only bisect once a
    request has exhausted its retries. That means an occasional transient
    failure costs one unnecessary split, which is harmless.
    """
    try:
        payload = _arcgis_fetch_ids(base_query, object_ids, common, attempts=attempts)
        err: Any = payload.get("error") if isinstance(payload, dict) else "non-dict payload"
        if not err:
            return payload.get("features") or []
    except Exception as exc:  # HTTPError 5xx, timeout, JSON decode, ...
        # silent-ok: not swallowed -- the exception becomes `err`, which drives
        # the bisect below and is logged by whichever branch gives up.
        err = exc

    if len(object_ids) > 1:
        mid = len(object_ids) // 2
        log.warning(
            "ArcGIS batch of %d ids [%d-%d] failed (%r) — bisecting",
            len(object_ids),
            object_ids[0],
            object_ids[-1],
            err,
        )
        left = _fetch_batch_bisected(
            base_query,
            object_ids[:mid],
            common,
            skipped,
            attempts=attempts,
            geometry_precision_fallback=geometry_precision_fallback,
        )
        right = _fetch_batch_bisected(
            base_query,
            object_ids[mid:],
            common,
            skipped,
            attempts=attempts,
            geometry_precision_fallback=geometry_precision_fallback,
        )
        return left + right

    # Single OBJECTID that still fails on its own.
    oid = object_ids[0]
    if geometry_precision_fallback is not None:
        try:
            payload = _arcgis_fetch_ids(
                base_query,
                [oid],
                common,
                attempts=attempts,
                extra={"geometryPrecision": str(geometry_precision_fallback)},
            )
            if isinstance(payload, dict) and not payload.get("error"):
                features = payload.get("features") or []
                if features:
                    log.warning(
                        "OBJECTID %d served only at geometryPrecision=%d "
                        "(reduced coordinate precision) — keeping it",
                        oid,
                        geometry_precision_fallback,
                    )
                    return features
        except Exception:  # fall through to skip
            # silent-ok: the log.error immediately below reports the skip, and
            # it is the accurate message -- this fallback was the last resort.
            pass

    log.error(
        "OBJECTID %d permanently fails to serialise (%r) — SKIPPING this feature",
        oid,
        err,
    )
    skipped.append(oid)
    return []


def _arcgis_paged_filtered(
    layer_url: str,
    target_geojson: Path,
    *,
    where: str = "1=1",
    bbox: tuple[float, float, float, float] | None = None,
    out_fields: str = "*",
    page_size: int = 250,
    workspace: Path | None = None,
    geometry_precision_fallback: int | None = 4,
) -> int:
    """Page through an ArcGIS REST layer by OBJECTID with optional bbox + where.

    Variant of :func:`_arcgis_paged_download` that:

    * supports a server-side ``where`` clause (used by the FEMA NFHL
      acquisition where the national polygon set is far too large to
      fetch unfiltered);
    * pages by **explicit OBJECTID batches** rather than ``resultOffset``.
      The OBJECTID strategy is more robust on services like FEMA NFHL
      where ``resultOffset`` at high offsets returns intermittent HTTP
      500 errors with the standard 1000-record page size. Smaller
      ID-batched requests succeed reliably.
    * retries each request with exponential backoff on transient 5xx /
      timeout — FEMA NFHL has a non-trivial transient-failure rate.
    * **bisects a batch that still 500s after its retries** (see
      :func:`_fetch_batch_bisected`). Some FEMA SFHA polygons carry
      hundreds of thousands of vertices, so a batch whose combined
      GeoJSON exceeds the server's serialisation limit fails
      deterministically no matter how many times it is retried. Splitting
      the batch — down to a single OBJECTID, with a reduced-precision
      fallback and a last-resort skip — lets the run always complete
      instead of deferring the bad batch forever.
    * if ``workspace`` is provided, persists each batch to a numbered
      JSON file as it completes so the run is resumable from the last
      successful batch, and writes any skipped OBJECTIDs to
      ``skipped_objectids.json``.

    Produces the same stable-ordered GeoJSON output as the offset-based
    helper.
    """
    base_query = f"{layer_url.rstrip('/')}/query"

    # Step 1: fetch the full set of matching OBJECTIDs (no geometry).
    id_params = {
        "where": where,
        "returnIdsOnly": "true",
        "f": "json",
    }
    if bbox is not None:
        id_params["geometry"] = ",".join(str(x) for x in bbox)
        id_params["geometryType"] = "esriGeometryEnvelope"
        id_params["inSR"] = "4326"
        id_params["spatialRel"] = "esriSpatialRelIntersects"

    id_url = f"{base_query}?{urllib.parse.urlencode(id_params)}"
    log.info("ArcGIS ID enumeration: %s", layer_url)
    id_payload = _arcgis_fetch_with_retry(id_url)
    if "error" in id_payload:
        raise RuntimeError(f"ArcGIS ID enumeration error: {id_payload['error']}")
    object_ids = sorted(id_payload.get("objectIds") or [])
    n_batches = (len(object_ids) + page_size - 1) // page_size
    log.info(
        "ArcGIS: %d matching object ids; paging by OBJECTID batches of %d (=%d batches)",
        len(object_ids),
        page_size,
        n_batches,
    )

    # Step 2: fetch geometry batch-by-batch with resume support.
    common = {
        "outFields": out_fields,
        "outSR": "4326",
        "f": "geojson",
        "orderByFields": "OBJECTID",
    }
    batch_dir = workspace / "batches" if workspace is not None else None
    if batch_dir is not None:
        batch_dir.mkdir(parents=True, exist_ok=True)

    # Single-pass, self-healing strategy: fetch each OBJECTID batch and,
    # if it still fails after its per-request retries, bisect it (see
    # _fetch_batch_bisected). Transient 5xx are absorbed by the retry
    # inside _arcgis_fetch_with_retry; deterministic "response too big to
    # serialise" 500s are resolved by splitting the batch until each
    # piece is small enough (down to a reduced-precision or skipped
    # single feature). Cached batches make a resumed run cost zero for
    # work already done.
    skipped: list[int] = []
    for i in range(0, len(object_ids), page_size):
        batch_idx = i // page_size
        batch_ids = object_ids[i : i + page_size]
        batch_path = batch_dir / f"batch_{batch_idx:05d}.json" if batch_dir is not None else None
        if batch_path is not None and batch_path.exists():
            continue  # already cached from a prior run
        log.info(
            "ArcGIS batch %d/%d (ids %d-%d)",
            batch_idx + 1,
            n_batches,
            batch_ids[0],
            batch_ids[-1],
        )
        features = _fetch_batch_bisected(
            base_query,
            batch_ids,
            common,
            skipped,
            attempts=3,
            geometry_precision_fallback=geometry_precision_fallback,
        )
        if batch_path is not None:
            with batch_path.open("w", encoding="utf-8") as fh:
                json.dump(features, fh, separators=(",", ":"), ensure_ascii=False)

    if skipped:
        log.warning(
            "ArcGIS acquisition complete with %d skipped OBJECTID(s): %s",
            len(skipped),
            ", ".join(str(x) for x in sorted(skipped)),
        )
        if batch_dir is not None:
            skip_path = batch_dir.parent / "skipped_objectids.json"
            # Merge with any skips recorded by an earlier (resumed) run.
            prior: list[int] = []
            if skip_path.exists():
                try:
                    prior = json.loads(skip_path.read_text(encoding="utf-8"))
                except (ValueError, OSError):
                    prior = []
            merged = sorted(set(prior) | set(skipped))
            skip_path.write_text(json.dumps(merged), encoding="utf-8")

    # Final pass: load every cached batch from disk in OBJECTID order.
    all_features: list[dict[str, Any]] = []
    for i in range(0, len(object_ids), page_size):
        batch_idx = i // page_size
        batch_path = batch_dir / f"batch_{batch_idx:05d}.json" if batch_dir is not None else None
        if batch_path is None or not batch_path.exists():
            raise RuntimeError(f"missing cached batch {batch_idx} at {batch_path}")
        with batch_path.open("r", encoding="utf-8") as fh:
            features = json.load(fh)
        all_features.extend(features)

    target_geojson.parent.mkdir(parents=True, exist_ok=True)
    with target_geojson.open("w", encoding="utf-8") as fh:
        json.dump(
            {"type": "FeatureCollection", "features": all_features},
            fh,
            indent=None,
            separators=(",", ":"),
            sort_keys=True,
            ensure_ascii=False,
        )
    return len(all_features)


@register_processor("fema_nfhl")
def _process_fema_nfhl(workspace: Path, cfg: dict[str, Any], processed_target: Path) -> None:
    """Fetch FEMA NFHL Flood Hazard Zones for California; write GeoParquet.

    Pages the FEMA NFHL public ArcGIS REST service (layer 28, "Flood
    Hazard Zones") for California's bbox with the SFHA_TF='T' filter
    (Special Flood Hazard Areas only — the v0.1 flooding hazard does
    not need the X / D / OPEN WATER polygons that make up most of the
    layer's volume). California has roughly 45,000 SFHA polygons; the
    paged fetch is multi-minute but completes inside a single session.

    Output GeoParquet retains ``FLD_ZONE``, ``FLD_AR_ID``,
    ``STATIC_BFE``, and geometry. Other columns (DFIRM_ID, ZONE_SUBTY,
    BFE_REVERT, ...) are dropped so the runtime layer load stays
    cheap.

    The same processor serves the other NFHL layers the tract surface reads
    (zone D, FIRM panels; proposal 0012 PR 7b) through ``layer_url``,
    ``where`` and ``keep_fields`` in ``processor_config``.
    """
    import geopandas as gpd

    layer_url = cfg["layer_url"]
    bbox = tuple(cfg.get("bbox", [-124.5, 32.5, -114.0, 42.0]))
    where = cfg.get("where", "SFHA_TF='T'")
    # Default of 100 (belt-and-suspenders) keeps giant-polygon clusters from
    # co-occurring in one batch; the bisect safety net handles any that still
    # overflow FEMA's response limit. sources.yaml sets this explicitly.
    page_size = int(cfg.get("page_size", 100))
    out_fields = cfg.get("out_fields", "FLD_ZONE,FLD_AR_ID,STATIC_BFE")
    # A batch that still 500s after retries is bisected down to a single
    # OBJECTID; a lone feature that FEMA cannot serialise even at reduced
    # precision is skipped so the run completes. Set to null in
    # processor_config to disable the reduced-precision salvage step.
    precision_fallback = cfg.get("geometry_precision_fallback", 4)
    precision_fallback = int(precision_fallback) if precision_fallback is not None else None

    geojson_path = workspace / "ca_sfha.geojson"
    n = _arcgis_paged_filtered(
        layer_url,
        geojson_path,
        where=where,
        bbox=bbox,
        out_fields=out_fields,
        page_size=page_size,
        workspace=workspace,
        geometry_precision_fallback=precision_fallback,
    )
    log.info("FEMA NFHL: %d California SFHA polygons", n)

    gdf = gpd.read_file(geojson_path)
    if gdf.crs is not None and gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(epsg=4326)
    fields = cfg.get("keep_fields", ["FLD_ZONE", "FLD_AR_ID", "STATIC_BFE"])
    keep = [c for c in (*fields, "geometry") if c in gdf.columns]
    gdf = gdf[keep]
    processed_target.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_parquet(processed_target, index=False)

    if "FLD_ZONE" in gdf.columns:
        # nan-ok: counting string matches, not reducing a numeric array
        v_count = int(gdf["FLD_ZONE"].astype(str).str.startswith("V").sum())
        # nan-ok: as above
        a_count = int(gdf["FLD_ZONE"].astype(str).str.startswith("A").sum())
        log.info("wrote %s (%d rows; V=%d, A=%d)", processed_target, len(gdf), v_count, a_count)
    else:
        log.info("wrote %s (%d rows; FLD_ZONE column missing)", processed_target, len(gdf))


@register_processor("cgs_tsunami")
def _process_cgs_tsunami(workspace: Path, cfg: dict[str, Any], processed_target: Path) -> None:
    """Convert the unpacked CGS tsunami shapefile to a GeoParquet.

    Reads the statewide ``CA_Tsunami_Hazard_Area.shp`` from the unpacked
    bundle under ``data/interim/cgs_tsunami/raw/``, keeps the
    ``(County, Evacuate, Label, geometry)`` columns, reprojects to
    EPSG:4326, and writes ``processed_target``. ~20 polygons (one per
    coastal county / planning area) but the geometries are extremely
    detailed — the source zip is ~125 MB.
    """
    import geopandas as gpd

    raw_dir = workspace / "raw"
    if not raw_dir.exists():
        raise FileNotFoundError(
            f"expected unpacked CGS tsunami shapefile at {raw_dir}; did the file download step run?"
        )
    candidates = sorted(raw_dir.glob("**/CA_Tsunami_Hazard_Area.shp"))
    if not candidates:
        raise FileNotFoundError(
            f"no CA_Tsunami_Hazard_Area.shp under {raw_dir}; expected it inside the unpacked zip"
        )
    log.info("loading CGS tsunami shapefile from %s", candidates[0])
    gdf = gpd.read_file(candidates[0])
    keep = [c for c in ("County", "Evacuate", "Label", "geometry") if c in gdf.columns]
    gdf = gdf[keep]
    if gdf.crs is not None and gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(epsg=4326)
    processed_target.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_parquet(processed_target, index=False)
    log.info("wrote %s (%d rows)", processed_target, len(gdf))


# --------------------------------------------------------------------------- #
# Bulk helpers (used by the CLI)
# --------------------------------------------------------------------------- #
def all_source_ids(sources_path: Path = DEFAULT_SOURCES_PATH) -> list[str]:
    doc = _load_sources_doc(sources_path)
    return sorted((doc.get("sources") or {}).keys())


def acquirable_source_ids(sources_path: Path = DEFAULT_SOURCES_PATH) -> list[str]:
    """Return source ids that have a download: block declared."""
    doc = _load_sources_doc(sources_path)
    out: list[str] = []
    for sid, rec in (doc.get("sources") or {}).items():
        if isinstance(rec, dict) and rec.get("download"):
            out.append(sid)
    return sorted(out)


def status_summary(sources_path: Path = DEFAULT_SOURCES_PATH) -> Iterable[dict[str, Any]]:
    """Iterate dataset_status() for every source with a download block."""
    for sid in acquirable_source_ids(sources_path=sources_path):
        yield dataset_status(sid, sources_path=sources_path)
