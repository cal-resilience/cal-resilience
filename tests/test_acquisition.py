"""Tests for the external-data acquisition framework.

Covers checksum, sha256 patching, dataset_status, and a mocked
download_dataset path. The integration test that actually hits the
network is marked ``slow`` so the default CI run stays offline.
"""

from __future__ import annotations

import hashlib
import json
import logging
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

from cal_resilience.data_sources import _acquisition as acq


@pytest.fixture(autouse=True)
def _isolated_observed_hashes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep the run-local hash sidecar (#372) out of the real checkout, and
    start every test with config writable unless it says otherwise."""
    sidecar = tmp_path / "observed" / "acquisition_hashes.json"
    monkeypatch.setattr(acq, "OBSERVED_HASHES_PATH", sidecar)
    monkeypatch.delenv(acq.READONLY_CONFIG_ENV, raising=False)
    return sidecar


# --------------------------------------------------------------------------- #
# Pure helpers
# --------------------------------------------------------------------------- #
class TestSha256Of:
    def test_known_payload(self, tmp_path: Path) -> None:
        p = tmp_path / "a.bin"
        p.write_bytes(b"hello world")
        expected = hashlib.sha256(b"hello world").hexdigest()
        assert acq.sha256_of(p) == expected


class TestPatchSha256:
    def test_patches_null_in_place(self, tmp_path: Path) -> None:
        sources = tmp_path / "sources.yaml"
        sources.write_text("""sources:
  demo:
    name: "Demo"
    download:
      files:
        - url: "https://example.com/a.zip"
          target: "data/interim/demo/a.zip"
          sha256: null
      processed:
        path: "data/interim/demo/processed.parquet"
        sha256: null
""")
        acq._patch_sha256(
            sources,
            ["sources", "demo", "download", "files", 0, "sha256"],
            "abc123",
        )
        text = sources.read_text()
        assert 'sha256: "abc123"' in text
        # Other sha256: null line is untouched.
        assert "data/interim/demo/processed.parquet" in text
        assert text.count("sha256: null") == 1

    def test_patches_through_inline_comment(self, tmp_path: Path) -> None:
        """sha256 lines often have a trailing ``# populated on first ...`` note."""
        sources = tmp_path / "sources.yaml"
        sources.write_text("""sources:
  demo:
    download:
      processed:
        path: "data/interim/demo/processed.parquet"
        sha256: null  # populated on first acquisition
""")
        acq._patch_sha256(
            sources,
            ["sources", "demo", "download", "processed", "sha256"],
            "feedface",
        )
        text = sources.read_text()
        assert 'sha256: "feedface"' in text
        assert "sha256: null" not in text

    def test_patches_processed_sha(self, tmp_path: Path) -> None:
        sources = tmp_path / "sources.yaml"
        sources.write_text("""sources:
  demo:
    download:
      processed:
        path: "data/interim/demo/processed.parquet"
        sha256: null
""")
        acq._patch_sha256(
            sources,
            ["sources", "demo", "download", "processed", "sha256"],
            "deadbeef",
        )
        assert 'sha256: "deadbeef"' in sources.read_text()

    def test_a_record_without_a_sha256_key_never_patches_the_next_record(
        self, tmp_path: Path
    ) -> None:
        """Regression: a new source with no ``sha256:`` line had its hash
        written into the next source's ``sha256:`` line further down."""
        text = """sources:
  new_layer:
    download:
      processed:
        path: "data/interim/new/layer.parquet"
        # no sha256 key yet

  older_layer:
    download:
      processed:
        path: "data/interim/old/layer.parquet"
        sha256: "1111"
"""
        sources = tmp_path / "sources.yaml"
        sources.write_text(text)
        with pytest.raises(RuntimeError, match="add `sha256: null`"):
            acq._patch_sha256(
                sources, ["sources", "new_layer", "download", "processed", "sha256"], "2222"
            )
        assert sources.read_text() == text


# --------------------------------------------------------------------------- #
# Status
# --------------------------------------------------------------------------- #
class TestDatasetStatus:
    def test_missing_when_files_absent(self, tmp_path: Path) -> None:
        sources = tmp_path / "sources.yaml"
        sources.write_text(f"""sources:
  demo:
    name: "Demo"
    vintage: 2025
    download:
      files:
        - url: "https://example.com/a.bin"
          target: "{tmp_path / "a.bin"}"
          sha256: null
""")
        s = acq.dataset_status("demo", sources_path=sources)
        assert s["overall"] == "missing"
        assert s["files"][0]["status"] == "missing"

    def test_valid_when_sha_matches(self, tmp_path: Path) -> None:
        target = tmp_path / "a.bin"
        target.write_bytes(b"payload")
        sha = hashlib.sha256(b"payload").hexdigest()
        sources = tmp_path / "sources.yaml"
        sources.write_text(f"""sources:
  demo:
    download:
      files:
        - url: "https://example.com/a.bin"
          target: "{target}"
          sha256: "{sha}"
""")
        s = acq.dataset_status("demo", sources_path=sources)
        assert s["overall"] == "valid"
        assert s["files"][0]["status"] == "valid"

    def test_stale_when_sha_differs(self, tmp_path: Path) -> None:
        target = tmp_path / "a.bin"
        target.write_bytes(b"payload")
        sources = tmp_path / "sources.yaml"
        sources.write_text(f"""sources:
  demo:
    download:
      files:
        - url: "https://example.com/a.bin"
          target: "{target}"
          sha256: "0000"
""")
        s = acq.dataset_status("demo", sources_path=sources)
        assert s["overall"] == "stale"

    def test_unknown_source_raises(self, tmp_path: Path) -> None:
        sources = tmp_path / "sources.yaml"
        sources.write_text("sources: {}\n")
        with pytest.raises(KeyError):
            acq.dataset_status("nope", sources_path=sources)


# --------------------------------------------------------------------------- #
# download_dataset (mocked HTTP)
# --------------------------------------------------------------------------- #
class TestDownloadDataset:
    def test_simple_download_records_sha(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        target = tmp_path / "demo.bin"
        sources = tmp_path / "sources.yaml"
        sources.write_text(f"""sources:
  demo:
    download:
      files:
        - url: "https://example.com/demo.bin"
          target: "{target}"
          sha256: null
""")

        def fake_download(url: str, target_path: Path, *, user_agent: str = "") -> None:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(b"fake-payload")

        monkeypatch.setattr(acq, "_http_download", fake_download)
        final = acq.download_dataset("demo", sources_path=sources)
        assert final["overall"] == "valid"
        recorded = sources.read_text()
        expected = hashlib.sha256(b"fake-payload").hexdigest()
        assert f'sha256: "{expected}"' in recorded

    def test_sha_mismatch_raises(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        target = tmp_path / "demo.bin"
        sources = tmp_path / "sources.yaml"
        sources.write_text(f"""sources:
  demo:
    download:
      files:
        - url: "https://example.com/demo.bin"
          target: "{target}"
          sha256: "0000000000000000000000000000000000000000000000000000000000000000"
""")

        def fake_download(url: str, target_path: Path, *, user_agent: str = "") -> None:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(b"fake-payload")

        monkeypatch.setattr(acq, "_http_download", fake_download)
        with pytest.raises(RuntimeError, match="sha256 mismatch"):
            acq.download_dataset("demo", sources_path=sources)

    def test_processor_path_runs_and_records_sha(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        processed = tmp_path / "out.bin"
        sources = tmp_path / "sources.yaml"
        sources.write_text(f"""sources:
  demo:
    download:
      files: []
      processor: _testproc
      processed:
        path: "{processed}"
        sha256: null
""")

        @acq.register_processor("_testproc")
        def _proc(workspace, cfg, target):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"processed-payload")

        try:
            final = acq.download_dataset("demo", sources_path=sources)
        finally:
            del acq.PROCESSORS["_testproc"]
        assert final["overall"] == "valid"
        expected = hashlib.sha256(b"processed-payload").hexdigest()
        assert f'sha256: "{expected}"' in sources.read_text()


# --------------------------------------------------------------------------- #
# ArcGIS OBJECTID paging + bisect-on-500 (mocked HTTP)
# --------------------------------------------------------------------------- #
def _ids_from_url(url: str) -> tuple[dict, list[int]]:
    """Return (query-dict, objectIds-list) parsed out of an ArcGIS query URL."""
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    ids_raw = qs.get("objectIds", [""])[0]
    ids = [int(x) for x in ids_raw.split(",")] if ids_raw else []
    return qs, ids


def _make_arcgis_stub(all_ids, fails):
    """Build a fake ``_arcgis_fetch_with_retry``.

    ``fails(ids, qs)`` returns True when the mock should raise HTTP 500 for
    that request. The ID-enumeration call (``returnIdsOnly``) always
    succeeds and returns ``all_ids``; every other call returns one trivial
    feature per requested OBJECTID.
    """

    def stub(url: str, *, attempts: int = 3, timeout: int = 180) -> dict:
        qs, ids = _ids_from_url(url)
        if qs.get("returnIdsOnly") == ["true"]:
            return {"objectIds": list(all_ids)}
        if fails(ids, qs):
            raise urllib.error.HTTPError(url, 500, "Server Error", hdrs=None, fp=None)  # type: ignore[arg-type]
        return {
            "features": [
                {"type": "Feature", "properties": {"OBJECTID": i}, "geometry": None} for i in ids
            ]
        }

    return stub


class TestArcgisBisectOn500:
    def test_bisect_skips_single_bad_feature_and_completes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A lone OBJECTID that 500s (even at reduced precision) is skipped+logged,
        every other feature is still retrieved, and the run completes."""
        all_ids = list(range(1, 21))  # 20 ids
        bad_id = 13

        # This id fails on every request it appears in — including the
        # single-id reduced-precision salvage attempt — so it must be skipped.
        stub = _make_arcgis_stub(all_ids, fails=lambda ids, qs: bad_id in ids)
        monkeypatch.setattr(acq, "_arcgis_fetch_with_retry", stub)

        out = tmp_path / "out.geojson"
        with caplog.at_level(logging.WARNING):
            n = acq._arcgis_paged_filtered(
                "https://example.com/MapServer/28",
                out,
                page_size=8,  # 3 batches; batch 2 (ids 9-16) holds the bad id
                workspace=tmp_path,
            )

        assert n == len(all_ids) - 1  # 19 features, bad id dropped
        fc = json.loads(out.read_text())
        got = sorted(f["properties"]["OBJECTID"] for f in fc["features"])
        assert got == [i for i in all_ids if i != bad_id]

        # Skipped id is recorded to the sidecar and surfaced in the log.
        skip_file = tmp_path / "skipped_objectids.json"
        assert json.loads(skip_file.read_text()) == [bad_id]
        assert any(str(bad_id) in r.message and "SKIP" in r.message.upper() for r in caplog.records)

    def test_bisect_resolves_oversize_batch_without_skipping(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Mirrors the real FEMA bug: no single feature is un-serialisable, but a
        batch holding 2+ 'heavy' features 500s. Bisecting must retrieve
        *everything* with zero skips."""
        all_ids = list(range(1, 26))  # 25 ids
        heavy = {5, 6, 20, 21}  # each fine alone; any pair together 500s

        def fails(ids, qs):
            return sum(1 for i in ids if i in heavy) >= 2

        monkeypatch.setattr(acq, "_arcgis_fetch_with_retry", _make_arcgis_stub(all_ids, fails))

        out = tmp_path / "out.geojson"
        n = acq._arcgis_paged_filtered(
            "https://example.com/MapServer/28",
            out,
            page_size=10,
            workspace=tmp_path,
        )

        assert n == len(all_ids)  # nothing skipped
        fc = json.loads(out.read_text())
        got = sorted(f["properties"]["OBJECTID"] for f in fc["features"])
        assert got == all_ids
        assert not (tmp_path / "skipped_objectids.json").exists()

    def test_precision_fallback_salvages_single_feature(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A lone giant that 500s at full precision but serialises with
        geometryPrecision is kept (not skipped)."""
        all_ids = [1, 2, 3, 4]
        giant = 3

        def fails(ids, qs):
            # giant fails unless the request carries a geometryPrecision override
            return giant in ids and "geometryPrecision" not in qs

        monkeypatch.setattr(acq, "_arcgis_fetch_with_retry", _make_arcgis_stub(all_ids, fails))

        out = tmp_path / "out.geojson"
        n = acq._arcgis_paged_filtered(
            "https://example.com/MapServer/28",
            out,
            page_size=4,
            workspace=tmp_path,
        )
        assert n == len(all_ids)  # giant salvaged, nothing skipped
        assert not (tmp_path / "skipped_objectids.json").exists()

    def test_resumes_from_cached_batches(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A batch already on disk is not re-fetched; a crash mid-run is resumable."""
        all_ids = [1, 2, 3, 4]
        # Pre-seed batch 0 (ids 1-2) as if a prior run had cached it.
        batches = tmp_path / "batches"
        batches.mkdir()
        (batches / "batch_00000.json").write_text(
            json.dumps([{"type": "Feature", "properties": {"OBJECTID": 99}, "geometry": None}])
        )

        calls: list[list[int]] = []

        def stub(url: str, *, attempts: int = 3, timeout: int = 180) -> dict:
            qs, ids = _ids_from_url(url)
            if qs.get("returnIdsOnly") == ["true"]:
                return {"objectIds": list(all_ids)}
            calls.append(ids)
            return {
                "features": [
                    {"type": "Feature", "properties": {"OBJECTID": i}, "geometry": None}
                    for i in ids
                ]
            }

        monkeypatch.setattr(acq, "_arcgis_fetch_with_retry", stub)
        out = tmp_path / "out.geojson"
        acq._arcgis_paged_filtered(
            "https://example.com/MapServer/28", out, page_size=2, workspace=tmp_path
        )
        # Only batch 1 (ids 3-4) was fetched; the cached batch 0 was reused.
        assert calls == [[3, 4]]
        got = sorted(f["properties"]["OBJECTID"] for f in json.loads(out.read_text())["features"])
        assert got == [3, 4, 99]  # cached feature 99 preserved in output order


# --------------------------------------------------------------------------- #
# --force semantics: re-stamp on change + clean re-page
# --------------------------------------------------------------------------- #
class TestForceSemantics:
    def _write_sources(self, tmp_path: Path, sha: str | None) -> Path:
        """A processor-backed source whose output writes a fixed payload."""
        sha_line = f'sha256: "{sha}"' if sha is not None else "sha256: null"
        sources = tmp_path / "sources.yaml"
        sources.write_text(f"""sources:
  demo:
    download:
      files: []
      processor: _force_demo
      processed:
        path: "data/interim/demo/out.bin"
        {sha_line}
""")
        return sources

    def test_force_restamps_changed_sha_without_raising(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.chdir(tmp_path)
        wrong = "0" * 64
        sources = self._write_sources(tmp_path, wrong)

        @acq.register_processor("_force_demo")
        def _proc(workspace, cfg, target):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"new-vintage-bytes")

        try:
            with caplog.at_level(logging.WARNING):
                final = acq.download_dataset("demo", force=True, sources_path=sources)
        finally:
            del acq.PROCESSORS["_force_demo"]

        assert final["overall"] == "valid"
        real = hashlib.sha256(b"new-vintage-bytes").hexdigest()
        text = sources.read_text()
        assert f'sha256: "{real}"' in text  # re-stamped
        assert wrong not in text
        # An explicit --force re-acquire is a maintainer action, so it is the
        # one processed-artefact path that still writes sources.yaml (#372).
        assert any("re-stamping sha256" in r.message for r in caplog.records)

    def test_no_force_keeps_config_and_records_the_observed_sha(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        _isolated_observed_hashes: Path,
    ) -> None:
        """This used to raise, and then it used to re-stamp; both were bugs.

        A fresh EC2 run rebuilt fema_nfhl, calfire_fhsz and cgs_tsunami, got
        three GeoParquets that differed from the recorded hashes only because
        the box had different geopandas/pyarrow versions, and failed all three
        acquisitions. The layers were fine and the run used them; the only
        casualty was three real-looking errors in a log where a genuine failure
        then has to compete for attention.

        Re-stamping fixed that but wrote tracked config from inside a run, so
        the next published run's clean-checkout guard refused to start (#372).
        Now the recorded hash stays, the observed one goes to the run-local
        sidecar, and the artefact still counts as valid.

        The processor still must not run when a valid artefact is present --
        that part of the old behaviour is preserved below.
        """
        monkeypatch.chdir(tmp_path)
        wrong = "0" * 64
        sources = self._write_sources(tmp_path, wrong)
        out = tmp_path / "data" / "interim" / "demo" / "out.bin"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"already-here")

        @acq.register_processor("_force_demo")
        def _proc(workspace, cfg, target):  # must not be reached
            raise AssertionError("processor should not run when verifying a present artefact")

        before = sources.read_text()
        try:
            final = acq.download_dataset("demo", force=False, sources_path=sources)
        finally:
            del acq.PROCESSORS["_force_demo"]

        assert final["overall"] == "valid"
        assert final["processed"]["verified_against"] == "observed"
        assert sources.read_text() == before  # config untouched
        real = hashlib.sha256(b"already-here").hexdigest()
        entry = json.loads(_isolated_observed_hashes.read_text())[
            "sources.demo.download.processed.sha256"
        ]
        assert entry["observed"] == real
        assert entry["recorded"] == wrong
        assert entry["source_id"] == "demo"
        # A later status check on the same box stays valid without a rebuild.
        assert acq.dataset_status("demo", sources_path=sources)["overall"] == "valid"

    def test_no_recorded_sha_is_recorded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        sources = self._write_sources(tmp_path, None)

        @acq.register_processor("_force_demo")
        def _proc(workspace, cfg, target):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"first-run-bytes")

        try:
            final = acq.download_dataset("demo", sources_path=sources)  # no force
        finally:
            del acq.PROCESSORS["_force_demo"]
        assert final["overall"] == "valid"
        real = hashlib.sha256(b"first-run-bytes").hexdigest()
        assert f'sha256: "{real}"' in sources.read_text()

    def _seed_cache(self, tmp_path: Path) -> dict[str, Path]:
        ws = tmp_path / "data" / "interim" / "demo"
        (ws / "batches").mkdir(parents=True, exist_ok=True)
        batch = ws / "batches" / "batch_00000.json"
        batch.write_text("[]")
        skipped = ws / "skipped_objectids.json"
        skipped.write_text("[12345]")
        geojson = ws / "ca_sfha.geojson"
        geojson.write_text('{"type":"FeatureCollection","features":[]}')
        return {"batches": ws / "batches", "skipped": skipped, "geojson": geojson}

    def test_force_purges_stale_processor_cache_before_rerun(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        sources = self._write_sources(tmp_path, None)
        seeded = self._seed_cache(tmp_path)
        seen: dict[str, bool] = {}

        @acq.register_processor("_force_demo")
        def _proc(workspace, cfg, target):
            # Snapshot cache state at the moment the processor runs.
            seen["batches"] = (workspace / "batches").exists()
            seen["skipped"] = (workspace / "skipped_objectids.json").exists()
            seen["geojson"] = (workspace / "ca_sfha.geojson").exists()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"repaged")

        try:
            acq.download_dataset("demo", force=True, sources_path=sources)
        finally:
            del acq.PROCESSORS["_force_demo"]

        # Cache was cleared *before* the processor ran, so it re-pages clean.
        assert seen == {"batches": False, "skipped": False, "geojson": False}
        assert not seeded["batches"].exists()
        assert not seeded["skipped"].exists()
        assert not seeded["geojson"].exists()

    def test_non_force_preserves_processor_cache(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        sources = self._write_sources(tmp_path, None)  # sha null → processor runs
        seeded = self._seed_cache(tmp_path)
        seen: dict[str, bool] = {}

        @acq.register_processor("_force_demo")
        def _proc(workspace, cfg, target):
            seen["batches"] = (workspace / "batches").exists()
            seen["skipped"] = (workspace / "skipped_objectids.json").exists()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"resumed")

        try:
            acq.download_dataset("demo", force=False, sources_path=sources)
        finally:
            del acq.PROCESSORS["_force_demo"]

        # Without --force the resume cache is left intact for the processor.
        assert seen == {"batches": True, "skipped": True}
        assert seeded["batches"].exists()
        assert seeded["skipped"].exists()


# --------------------------------------------------------------------------- #
# Integration (slow, network) — opt-in
# --------------------------------------------------------------------------- #
@pytest.mark.slow
def test_acquire_calfire_fhsz_real_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Smallest real-data smoke-test: acquire CAL FIRE FHSZ and classify a
    known point.

    Uses the production ``config/sources.yaml`` so the test is also a
    canary for the real layer URLs. Skipped from default ``pytest -m
    "not slow"`` runs because it makes real HTTP calls.
    """
    monkeypatch.chdir(Path(__file__).resolve().parents[1])
    # Never let a test write the real, tracked config (#372).
    monkeypatch.setenv(acq.READONLY_CONFIG_ENV, "1")
    final = acq.download_dataset("calfire_fhsz")
    assert final["overall"] == "valid"
    from cal_resilience.data_sources.calfire_fhsz import CalFireFhszSource

    src = CalFireFhszSource()
    # A Sacramento point — should resolve to one of the four classes.
    cls = src.classify(38.55, -121.34)
    assert cls in {"non_classified", "moderate", "high", "very_high"}


# --------------------------------------------------------------------------- #
# Smoke test for the bulk helpers
# --------------------------------------------------------------------------- #
class TestBulkHelpers:
    def test_acquirable_source_ids_finds_download_blocks(self, tmp_path: Path) -> None:
        sources = tmp_path / "sources.yaml"
        sources.write_text("""sources:
  has_download:
    download:
      files: []
  no_download:
    name: "Just metadata"
""")
        assert acq.acquirable_source_ids(sources_path=sources) == ["has_download"]


class TestProcessedArtefactHashesAreNotIntegrityChecks:
    """A downloaded file's hash is an integrity check on something remote. A
    PROCESSED artefact's hash is a fingerprint of a local build.

    GeoParquet is not byte-reproducible across geopandas / pyarrow / GDAL
    versions, so treating the two the same made fema_nfhl, calfire_fhsz and
    cgs_tsunami each exit non-zero on a clean EC2 run while the layers they
    produced were perfectly usable. Three failures that meant nothing, in a log
    where a real failure has to be noticed.
    """

    def test_a_download_mismatch_still_raises(self, tmp_path) -> None:
        """The guard that matters must keep working: a remote file whose bytes
        changed is either corruption or an unannounced upstream revision, and
        both need a human."""
        from cal_resilience.data_sources._acquisition import _verify_or_record_sha256

        src = tmp_path / "sources.yaml"
        src.write_text(
            "sources:\n  x:\n    download:\n      files:\n"
            "        - url: https://example.invalid/a.zip\n"
            '          target: "data/interim/x/a.zip"\n          sha256: "aaa"\n'
        )
        with pytest.raises(RuntimeError, match="sha256 mismatch"):
            _verify_or_record_sha256(
                src, ["sources", "x", "download", "files", 0, "sha256"], "aaa", "bbb"
            )

    def test_a_processed_mismatch_is_recorded_beside_config_not_in_it(
        self, tmp_path, _isolated_observed_hashes
    ) -> None:
        """#372: a run must not write tracked config. The observed hash goes to
        the run-local sidecar; sources.yaml stays byte-identical."""
        from cal_resilience.data_sources._acquisition import _verify_or_record_sha256

        src = tmp_path / "sources.yaml"
        src.write_text(
            "sources:\n  x:\n    download:\n      processed:\n"
            '        path: "data/interim/x/out.bin"\n        sha256: "aaa"\n'
        )
        before = src.read_text()
        got = _verify_or_record_sha256(
            src,
            ["sources", "x", "download", "processed", "sha256"],
            "aaa",
            "bbb",
            reproducible=False,
        )
        assert got == "bbb"
        assert src.read_text() == before
        entry = json.loads(_isolated_observed_hashes.read_text())[
            "sources.x.download.processed.sha256"
        ]
        assert (entry["recorded"], entry["observed"]) == ("aaa", "bbb")
        assert entry["reason"] == "processed_rebuild"

    def test_it_warns_loudly_enough_to_notice(self, tmp_path, caplog) -> None:
        """Re-stamping silently would be worse than failing. The hash still has
        diagnostic value; it just cannot fail a run."""
        import logging

        from cal_resilience.data_sources._acquisition import _verify_or_record_sha256

        src = tmp_path / "sources.yaml"
        src.write_text(
            "sources:\n  x:\n    download:\n      processed:\n"
            '        path: "data/interim/x/out.bin"\n        sha256: "aaa"\n'
        )
        with caplog.at_level(logging.WARNING):
            _verify_or_record_sha256(
                src,
                ["sources", "x", "download", "processed", "sha256"],
                "aaa",
                "bbb",
                reproducible=False,
            )
        assert any("not byte-reproducible" in r.getMessage() for r in caplog.records)

    def test_a_matching_processed_hash_is_untouched(self, tmp_path) -> None:
        from cal_resilience.data_sources._acquisition import _verify_or_record_sha256

        src = tmp_path / "sources.yaml"
        src.write_text(
            "sources:\n  x:\n    download:\n      processed:\n"
            '        path: "data/interim/x/out.bin"\n        sha256: "aaa"\n'
        )
        assert (
            _verify_or_record_sha256(
                src,
                ["sources", "x", "download", "processed", "sha256"],
                "aaa",
                "aaa",
                reproducible=False,
            )
            == "aaa"
        )


class TestReadonlyConfig:
    """``$CAL_RESILIENCE_READONLY_CONFIG`` (set by the statewide runners) turns
    every would-be write to sources.yaml into a sidecar record (#372)."""

    @staticmethod
    def _sources(tmp_path: Path, sha: str) -> Path:
        src = tmp_path / "sources.yaml"
        src.write_text(
            "sources:\n  x:\n    download:\n      files:\n"
            "        - url: https://example.invalid/a.zip\n"
            f'          target: "data/interim/x/a.zip"\n          sha256: {sha}\n'
        )
        return src

    def test_first_record_goes_to_the_sidecar(
        self, tmp_path, monkeypatch, _isolated_observed_hashes
    ) -> None:
        monkeypatch.setenv(acq.READONLY_CONFIG_ENV, "1")
        src = self._sources(tmp_path, "null")
        before = src.read_text()
        dotted = ["sources", "x", "download", "files", 0, "sha256"]
        acq._verify_or_record_sha256(src, dotted, None, "bbb")
        assert src.read_text() == before
        entry = json.loads(_isolated_observed_hashes.read_text())[
            "sources.x.download.files.0.sha256"
        ]
        assert (entry["recorded"], entry["observed"], entry["reason"]) == (
            None,
            "bbb",
            "first_record",
        )

    def test_force_goes_to_the_sidecar(
        self, tmp_path, monkeypatch, _isolated_observed_hashes
    ) -> None:
        monkeypatch.setenv(acq.READONLY_CONFIG_ENV, "1")
        src = self._sources(tmp_path, '"aaa"')
        before = src.read_text()
        dotted = ["sources", "x", "download", "files", 0, "sha256"]
        assert acq._verify_or_record_sha256(src, dotted, "aaa", "bbb", force=True) == "bbb"
        assert src.read_text() == before
        entry = json.loads(_isolated_observed_hashes.read_text())[
            "sources.x.download.files.0.sha256"
        ]
        assert entry["reason"] == "force"

    def test_a_download_mismatch_still_raises(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setenv(acq.READONLY_CONFIG_ENV, "1")
        src = self._sources(tmp_path, '"aaa"')
        with pytest.raises(RuntimeError, match="sha256 mismatch"):
            acq._verify_or_record_sha256(
                src, ["sources", "x", "download", "files", 0, "sha256"], "aaa", "bbb"
            )

    @pytest.mark.parametrize("value", ["", "0", "false"])
    def test_falsey_values_leave_config_writable(self, tmp_path, monkeypatch, value) -> None:
        monkeypatch.setenv(acq.READONLY_CONFIG_ENV, value)
        src = self._sources(tmp_path, "null")
        acq._verify_or_record_sha256(
            src, ["sources", "x", "download", "files", 0, "sha256"], None, "b" * 64
        )
        assert 'sha256: "' + "b" * 64 + '"' in src.read_text()

    def test_the_sidecar_accumulates_entries(
        self, tmp_path, monkeypatch, _isolated_observed_hashes
    ) -> None:
        monkeypatch.setenv(acq.READONLY_CONFIG_ENV, "1")
        src = self._sources(tmp_path, "null")
        acq._verify_or_record_sha256(
            src, ["sources", "x", "download", "files", 0, "sha256"], None, "b1"
        )
        acq._verify_or_record_sha256(
            src, ["sources", "y", "download", "processed", "sha256"], "a2", "b2", reproducible=False
        )
        data = json.loads(_isolated_observed_hashes.read_text())
        assert set(data) == {
            "sources.x.download.files.0.sha256",
            "sources.y.download.processed.sha256",
        }
        assert not _isolated_observed_hashes.with_suffix(".json.tmp").exists()


class TestRequestOnlyFile:
    """A file with no ``url`` (obtained by request, e.g. HPI 3.0)."""

    @staticmethod
    def _sources(tmp_path: Path, sha: str) -> Path:
        sources = tmp_path / "sources.yaml"
        sources.write_text(f"""sources:
  byrequest:
    name: "By request"
    download:
      files:
        - target: "held/file.xlsx"
          sha256: "{sha}"
          obtain: >
            Request it from the publisher's form
            and save it at the target path.
""")
        return sources

    def test_missing_file_says_how_to_obtain_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        sources = self._sources(tmp_path, "0" * 64)
        with pytest.raises(
            FileNotFoundError, match="Request it from the publisher's form and save"
        ):
            acq.download_dataset("byrequest", sources_path=sources)

    def test_present_file_is_verified_and_never_deleted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        (tmp_path / "held").mkdir()
        f = tmp_path / "held" / "file.xlsx"
        f.write_bytes(b"publisher bytes")
        sources = self._sources(tmp_path, hashlib.sha256(b"publisher bytes").hexdigest())
        status = acq.download_dataset("byrequest", sources_path=sources, force=True)
        assert f.read_bytes() == b"publisher bytes"
        assert status["files"][0]["status"] == "valid"

    def test_a_changed_file_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        (tmp_path / "held").mkdir()
        (tmp_path / "held" / "file.xlsx").write_bytes(b"other bytes")
        sources = self._sources(tmp_path, hashlib.sha256(b"publisher bytes").hexdigest())
        with pytest.raises(RuntimeError):
            acq.download_dataset("byrequest", sources_path=sources)
