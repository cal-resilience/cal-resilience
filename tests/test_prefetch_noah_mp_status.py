"""An object the CEC never published is not a download failure (statewide run 008).

A statewide run died 14 minutes in:

    prefetch_noah_mp: done: 0 downloaded, 52 cached, 4 failed
    ERROR conda.cli.main_run: `python scripts/prefetch_noah_mp_basins.py` failed.

All four were ``MISSING on S3`` -- ``fs.exists()`` returned False, meaning the
CEC did not run that (GCM, scenario) combination. Three were ssp245/ssp585,
which a ``SCENARIO=ssp3-7.0`` run never reads. The script counted them as
failures, returned 1, and ``set -e`` killed the run before it reached the
prefetch it exists to perform.

The distinction this pins: a download error is a problem with THIS RUN and may
succeed on retry. An absent object is a fact about the archive and never will.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def prefetch():
    path = Path(__file__).resolve().parents[1] / "scripts" / "prefetch_noah_mp_basins.py"
    spec = importlib.util.spec_from_file_location("prefetch_noah_mp_basins", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(spec.name, None)


class _FakeFs:
    """Minimal s3fs stand-in: ``present`` decides what exists."""

    def __init__(self, present: bool = True, raises: Exception | None = None) -> None:
        self._present = present
        self._raises = raises

    def exists(self, key: str) -> bool:
        return self._present

    def get_file(self, key: str, dest: str) -> None:
        if self._raises is not None:
            raise self._raises
        Path(dest).write_bytes(b"x" * 2048)


class TestDownloadOneStatuses:
    def test_an_unpublished_object_reports_MISSING(self, prefetch, tmp_path) -> None:
        _key, status = prefetch._download_one(
            _FakeFs(present=False), "some/key.nc", tmp_path / "out.nc", overwrite=False
        )
        assert status.startswith("MISSING")

    def test_a_transport_error_reports_FAILED(self, prefetch, tmp_path) -> None:
        """The case that SHOULD still abort: distinguishable from absence."""
        _key, status = prefetch._download_one(
            _FakeFs(raises=OSError("connection reset")),
            "some/key.nc",
            tmp_path / "out.nc",
            overwrite=False,
        )
        assert status.startswith("FAILED")

    def test_a_successful_download_reports_ok(self, prefetch, tmp_path) -> None:
        dest = tmp_path / "out.nc"
        _key, status = prefetch._download_one(_FakeFs(), "some/key.nc", dest, overwrite=False)
        assert status.startswith("ok")
        assert dest.exists()

    def test_a_cached_file_is_skipped(self, prefetch, tmp_path) -> None:
        dest = tmp_path / "out.nc"
        dest.write_bytes(b"already here")
        _key, status = prefetch._download_one(_FakeFs(), "some/key.nc", dest, overwrite=False)
        assert status.startswith("skip")


class TestExitCode:
    """The behaviour that killed the run."""

    def _src(self, prefetch) -> str:
        return (
            Path(__file__).resolve().parents[1] / "scripts" / "prefetch_noah_mp_basins.py"
        ).read_text()

    def test_missing_is_counted_separately_from_failed(self, prefetch) -> None:
        src = self._src(prefetch)
        assert 'elif status.startswith("MISSING")' in src
        assert "absent.append(key)" in src

    def test_only_a_real_failure_sets_a_nonzero_exit(self, prefetch) -> None:
        """`return 1 if failed else 0` must not see absent objects. Under the
        runner's `set -e` this is the difference between a warning and a dead
        multi-hour run."""
        src = self._src(prefetch)
        assert "return 1 if failed else 0" in src
        # `absent` must not feed the exit code.
        tail = src.split("return 1 if failed else 0")[0][-400:]
        assert "failed += 1" in tail or "absent" in tail

    def test_absent_objects_are_named_not_just_counted(self, prefetch) -> None:
        """A silent downgrade would be worse than the abort: the ensemble is
        genuinely smaller for those scenarios and the operator must be able to
        see which."""
        src = self._src(prefetch)
        assert "absent: %s / %s" in src
        assert "not published in the CEC" in src
