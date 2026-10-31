"""Unit tests for scripts/prefetch_supervisor.py.

Covers the pure helpers (``parallelism_for``, ``next_boundary``,
``cache_summary``, ``write_status``, ``Logger``). The subprocess-
oriented machinery (``run_phase``, ``stop_process_group``, ``main``)
is harder to unit-test without heavy mocking and is excluded.

The module is loaded via ``importlib`` because ``scripts/`` is not on
the package path; the import path mirrors how the project's tooling
imports siblings of ``scripts/``.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

PT = ZoneInfo("America/Los_Angeles")


# ---------------------------------------------------------------------------
# Module loader -- scripts/ isn't a package, so use importlib.
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def supervisor():
    repo_root = Path(__file__).resolve().parent.parent
    path = repo_root / "scripts" / "prefetch_supervisor.py"
    spec = importlib.util.spec_from_file_location("prefetch_supervisor", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# parallelism_for
# ---------------------------------------------------------------------------


class TestParallelismFor:
    """The active BANDWIDTH_SCHEDULE is constant 8 across all 24 hours."""

    def test_returns_8_at_any_hour_of_day(self, supervisor) -> None:
        for hour in (0, 6, 12, 18, 23):
            now = dt.datetime(2026, 6, 8, hour, 30, tzinfo=PT)
            assert supervisor.parallelism_for(now) == 8

    def test_returns_default_fallback_when_schedule_empty(self, supervisor, monkeypatch) -> None:
        """When no schedule slot matches, fall back to parallelism=2 --
        the conservative-bandwidth default the function returns."""
        monkeypatch.setattr(supervisor, "BANDWIDTH_SCHEDULE", [])
        now = dt.datetime(2026, 6, 8, 12, 0, tzinfo=PT)
        assert supervisor.parallelism_for(now) == 2

    def test_returns_correct_value_for_multi_slot_schedule(self, supervisor, monkeypatch) -> None:
        """A two-slot schedule (e.g. 6 daytime, 2 nighttime) resolves
        the hour correctly."""
        monkeypatch.setattr(supervisor, "BANDWIDTH_SCHEDULE", [(8, 22, 6), (22, 24, 2), (0, 8, 2)])
        assert supervisor.parallelism_for(dt.datetime(2026, 6, 8, 12, 0, tzinfo=PT)) == 6
        assert supervisor.parallelism_for(dt.datetime(2026, 6, 8, 2, 0, tzinfo=PT)) == 2
        assert supervisor.parallelism_for(dt.datetime(2026, 6, 8, 23, 0, tzinfo=PT)) == 2

    def test_hour_at_slot_boundary_resolves_to_starting_slot(self, supervisor, monkeypatch) -> None:
        """``start <= h < end`` means h==end belongs to the *next* slot,
        not the slot that ends at it."""
        monkeypatch.setattr(supervisor, "BANDWIDTH_SCHEDULE", [(0, 12, 4), (12, 24, 8)])
        # Exactly hour 12 -> belongs to second slot
        assert supervisor.parallelism_for(dt.datetime(2026, 6, 8, 12, 0, tzinfo=PT)) == 8


# ---------------------------------------------------------------------------
# next_boundary
# ---------------------------------------------------------------------------


class TestNextBoundary:
    def test_constant_schedule_returns_none(self, supervisor) -> None:
        """A 24-hour constant schedule has no boundary to rotate at."""
        now = dt.datetime(2026, 6, 8, 12, 0, tzinfo=PT)
        assert supervisor.next_boundary(now) is None

    def test_two_slot_schedule_returns_next_transition(self, supervisor, monkeypatch) -> None:
        monkeypatch.setattr(supervisor, "BANDWIDTH_SCHEDULE", [(0, 12, 4), (12, 24, 8)])
        # At 10 PT, next transition is 12:00 PT same day.
        now = dt.datetime(2026, 6, 8, 10, 0, tzinfo=PT)
        boundary = supervisor.next_boundary(now)
        assert boundary is not None
        assert boundary.hour == 12
        assert boundary.minute == 0
        assert boundary.date() == now.date()

    def test_boundary_finds_next_day_transition_when_late_in_current_slot(
        self, supervisor, monkeypatch
    ) -> None:
        """If called at 23:30 PT and the schedule rotates at midnight,
        the boundary is just after midnight the next day."""
        monkeypatch.setattr(supervisor, "BANDWIDTH_SCHEDULE", [(0, 12, 4), (12, 24, 8)])
        now = dt.datetime(2026, 6, 8, 23, 30, tzinfo=PT)
        boundary = supervisor.next_boundary(now)
        assert boundary is not None
        # midnight wraps -> next day at 00:00
        assert boundary.hour == 0
        assert boundary.date() == (now.date() + dt.timedelta(days=1))


# ---------------------------------------------------------------------------
# cache_summary
# ---------------------------------------------------------------------------


class TestCacheSummary:
    def test_returns_zero_when_cache_dir_does_not_exist(
        self, supervisor, tmp_path, monkeypatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        # cache dir under cwd does not exist
        size, count = supervisor.cache_summary()
        assert size == "0B"
        assert count == 0

    def test_counts_nc_files_in_cache_dir(self, supervisor, tmp_path, monkeypatch) -> None:
        monkeypatch.chdir(tmp_path)
        cache_dir = tmp_path / "data" / "interim" / "cal_adapt_cache"
        cache_dir.mkdir(parents=True)
        # 3 NetCDFs + 1 non-NetCDF that should be ignored
        (cache_dir / "a.nc").write_bytes(b"x" * 100)
        (cache_dir / "subdir").mkdir()
        (cache_dir / "subdir" / "b.nc").write_bytes(b"y" * 100)
        (cache_dir / "subdir" / "c.nc").write_bytes(b"z" * 100)
        (cache_dir / "ignore.txt").write_text("not a netcdf")
        size, count = supervisor.cache_summary()
        assert count == 3
        # ``du -sh`` should produce some non-empty size string
        assert size and size not in {"?", "0B"}


# ---------------------------------------------------------------------------
# write_status
# ---------------------------------------------------------------------------


class TestWriteStatus:
    def test_creates_parent_directory_and_writes_expected_fields(
        self, supervisor, tmp_path
    ) -> None:
        status_path = tmp_path / "notes" / "status.txt"  # parent does not exist
        log_path = tmp_path / "logs" / "x.log"
        supervisor.write_status(
            status_path,
            timestamp="20260608_093622",
            log_file=log_path,
            phase="phase 2 of 2 - drought",
            status="parallelism=8; next transition: none (constant schedule)",
        )
        assert status_path.exists()
        text = status_path.read_text()
        assert "Cal Resilience chained prefetch status" in text
        assert "Started: 20260608_093622" in text
        assert f"Log file: {log_path}" in text
        assert "Phase: phase 2 of 2 - drought" in text
        assert "Status: parallelism=8" in text
        assert "Last updated:" in text

    def test_heartbeat_refresh_updates_last_updated_timestamp(self, supervisor, tmp_path) -> None:
        """The heartbeat fix (commit f011a9c) refreshes write_status from
        the polling loop. Calling write_status twice should yield a
        different Last-updated timestamp on the second call when at
        least a second has elapsed between calls."""
        import time as _time

        status_path = tmp_path / "status.txt"
        supervisor.write_status(
            status_path,
            timestamp="20260608_093622",
            log_file=tmp_path / "x.log",
            phase="phase 1 of 2 - no-drought",
            status="parallelism=8; next transition: none",
        )
        first = status_path.read_text()
        first_ts_line = next(ln for ln in first.splitlines() if ln.startswith("Last updated:"))

        _time.sleep(1.1)  # ensure at-least-one-second difference for HH:MM:SS

        supervisor.write_status(
            status_path,
            timestamp="20260608_093622",
            log_file=tmp_path / "x.log",
            phase="phase 1 of 2 - no-drought",
            status="parallelism=8; next transition: none; prefetch PID=12345 alive",
        )
        second = status_path.read_text()
        second_ts_line = next(ln for ln in second.splitlines() if ln.startswith("Last updated:"))

        # The timestamp progresses across the heartbeat.
        assert first_ts_line != second_ts_line
        # The second call's status field includes the new PID-alive token
        # (heartbeat path appends ``; prefetch PID=N alive``).
        assert "PID=12345 alive" in second


# ---------------------------------------------------------------------------
# Logger
# ---------------------------------------------------------------------------


class TestLogger:
    def test_writes_to_file_and_creates_parent(self, supervisor, tmp_path, capsys) -> None:
        log_path = tmp_path / "interim" / "log.txt"  # parent does not exist
        logger = supervisor.Logger(log_path)
        logger("hello world")
        logger("second message")
        assert log_path.exists()
        text = log_path.read_text()
        assert "hello world" in text
        assert "second message" in text
        # Stdout mirror
        captured = capsys.readouterr()
        assert "hello world" in captured.out
        assert "second message" in captured.out
