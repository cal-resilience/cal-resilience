#!/usr/bin/env python3
"""Bandwidth-aware Cal-Adapt prefetch supervisor.

Runs the chained no-drought + drought prefetch under a daily
bandwidth schedule (America/Los_Angeles). The schedule is a list
of (hour_start, hour_end_exclusive, parallelism) tuples. If the
schedule resolves to a constant parallelism for all 24 hours
(no boundary crossings), the supervisor launches one prefetch
and waits for natural exit — no periodic rotation.

Current schedule: constant parallelism 8 (user is on Ethernet;
S3 throttle is the only contention concern, not household Wi-Fi).

At each schedule boundary (when present) the running prefetch is
sent SIGTERM on its process group, given 60 seconds to clean up
(SIGKILL escalation otherwise), and re-launched with the new
parallelism. ``--resume`` preserves cache progress across the
restart.

Phase 2 (drought) only starts if Phase 1 (no-drought) exits 0
naturally. Mimics the status-file format that
``run_chained_prefetch.sh`` previously wrote so existing
monitoring tooling keeps working.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

PT = ZoneInfo("America/Los_Angeles")

# (hour_start, hour_end_exclusive, parallelism)
BANDWIDTH_SCHEDULE: list[tuple[int, int, int]] = [
    (0, 24, 8),
]

PHASES: list[tuple[str, str]] = [
    ("phase 1 of 2 - no-drought", "extreme_heat,extreme_cold,high_wind"),
    ("phase 2 of 2 - drought", "drought"),
]


def parallelism_for(now_pt: dt.datetime) -> int:
    h = now_pt.hour
    for start, end, par in BANDWIDTH_SCHEDULE:
        if start <= h < end:
            return par
    return 2


def next_boundary(now_pt: dt.datetime) -> dt.datetime | None:
    """First wall-clock minute (PT) at which parallelism changes,
    or ``None`` if the schedule is constant for the next 24 hours.
    Capped at +25 h to avoid an infinite loop on constant schedules.
    """
    cur = parallelism_for(now_pt)
    cursor = now_pt.replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
    end = cursor + dt.timedelta(hours=25)
    while cursor < end:
        if parallelism_for(cursor) != cur:
            return cursor
        cursor += dt.timedelta(minutes=1)
    return None


def cache_summary() -> tuple[str, int]:
    cache_dir = Path("data/interim/cal_adapt_cache")
    if not cache_dir.exists():
        return ("0B", 0)
    size = "?"
    try:
        out = subprocess.run(
            ["du", "-sh", str(cache_dir)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if out.stdout:
            size = out.stdout.split()[0]
    except Exception:
        pass
    nc_count = sum(1 for _ in cache_dir.rglob("*.nc"))
    return (size, nc_count)


def write_status(
    status_path: Path,
    *,
    timestamp: str,
    log_file: Path,
    phase: str,
    status: str,
) -> None:
    cache_size, nc_count = cache_summary()
    text = (
        "Cal Resilience chained prefetch status\n"
        "======================================\n"
        f"Last updated: {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"Started: {timestamp}\n"
        f"Log file: {log_file}\n"
        f"Phase: {phase}\n"
        f"Status: {status}\n"
        f"Cache size: {cache_size}\n"
        f"NetCDF files: {nc_count}\n"
        "\n"
        "Detach screen with: Ctrl-A D\n"
        "Reattach with:      screen -r cal-resilience-prefetch\n"
    )
    status_path.parent.mkdir(parents=True, exist_ok=True)
    status_path.write_text(text)


class Logger:
    def __init__(self, log_path: Path) -> None:
        self.path = log_path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, msg: str) -> None:
        line = f"[{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
        print(line, flush=True)
        with self.path.open("a") as f:
            f.write(line + "\n")


def stop_process_group(proc: subprocess.Popen, log: Logger) -> None:
    """SIGTERM the whole process group, escalate to SIGKILL after 60s."""
    pgid = proc.pid  # we launched with start_new_session=True
    log(f"  stopping prefetch process group pgid={pgid}")
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        return

    deadline = time.time() + 60
    while time.time() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(2)

    log("  SIGTERM did not exit within 60s; sending SIGKILL")
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        log("  WARNING: SIGKILL did not return within 10s; orphan possible")


def run_phase(
    phase_label: str,
    hazards: str,
    log_path: Path,
    status_path: Path,
    started_ts: str,
) -> int:
    log = Logger(log_path)
    log(f"==== {phase_label} starting (hazards={hazards}) ====")

    while True:
        now_pt = dt.datetime.now(PT)
        par = parallelism_for(now_pt)
        boundary = next_boundary(now_pt)
        if boundary is None:
            wait_sec = float("inf")
            boundary_str = "none (constant schedule)"
            log(
                f"[{phase_label}] starting prefetch parallelism={par}; "
                f"constant schedule — no scheduled rotation"
            )
        else:
            wait_sec = (boundary - now_pt).total_seconds()
            boundary_str = boundary.strftime("%H:%M %Z")
            log(
                f"[{phase_label}] starting prefetch parallelism={par}; "
                f"next transition at {boundary_str} (in {wait_sec / 60:.0f} min)"
            )
        write_status(
            status_path,
            timestamp=started_ts,
            log_file=log_path,
            phase=phase_label,
            status=f"parallelism={par}; next transition: {boundary_str}",
        )

        cmd = [
            sys.executable,
            "scripts/prefetch_cal_adapt.py",
            "--scope",
            "all",
            "--hazards",
            hazards,
            "--parallelism",
            str(par),
            "--resume",
        ]
        with log_path.open("a") as logf:
            logf.write(f"\n===> {dt.datetime.now().isoformat()}: {shlex.join(cmd)}\n")
            logf.flush()
            proc = subprocess.Popen(
                cmd,
                stdout=logf,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        log(f"  prefetch PID={proc.pid}")

        deadline = time.time() + wait_sec
        last_heartbeat = 0.0
        try:
            while True:
                rc = proc.poll()
                if rc is not None:
                    if rc == 0:
                        log(f"[{phase_label}] prefetch completed naturally")
                        return 0
                    log(f"[{phase_label}] prefetch exited rc={rc}")
                    return rc
                if time.time() >= deadline:
                    log(f"[{phase_label}] schedule boundary reached; rotating parallelism")
                    stop_process_group(proc, log)
                    time.sleep(3)
                    break
                # Heartbeat: refresh the status file every ~60s so the
                # "Last updated" timestamp reflects liveness, not just the
                # last parallelism rotation. Without this, a long-running
                # phase looks stale even with healthy workers.
                if time.time() - last_heartbeat >= 60:
                    write_status(
                        status_path,
                        timestamp=started_ts,
                        log_file=log_path,
                        phase=phase_label,
                        status=f"parallelism={par}; next transition: {boundary_str}; prefetch PID={proc.pid} alive",
                    )
                    last_heartbeat = time.time()
                time.sleep(15)
        except KeyboardInterrupt:
            log("[supervisor] KeyboardInterrupt; stopping prefetch")
            stop_process_group(proc, log)
            return 130


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()

    started_ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = Path("data/interim") / f"prefetch_chained_{started_ts}.log"
    status_path = Path("data/notes/prefetch_chained_status.txt")
    log = Logger(log_path)

    log(f"Chained prefetch supervisor starting; log: {log_path}")
    schedule_summary = ", ".join(
        f"{s:02d}:00-{e:02d}:00 PT = parallelism {p}" for s, e, p in BANDWIDTH_SCHEDULE
    )
    log(f"Bandwidth schedule: {schedule_summary}")
    write_status(
        status_path,
        timestamp=started_ts,
        log_file=log_path,
        phase="starting",
        status="initializing",
    )

    for label, hazards in PHASES:
        rc = run_phase(label, hazards, log_path, status_path, started_ts)
        if rc != 0:
            log(f"{label} FAILED rc={rc}; not proceeding to next phase")
            write_status(
                status_path,
                timestamp=started_ts,
                log_file=log_path,
                phase=label,
                status=f"FAILED rc={rc}",
            )
            return rc
        log(f"{label} completed successfully")

    log("All phases complete; full-portfolio prefetch done")
    cache_size, nc_count = cache_summary()
    log(f"Cache size: {cache_size}; NetCDF files: {nc_count}")
    write_status(
        status_path,
        timestamp=started_ts,
        log_file=log_path,
        phase="2 of 2",
        status="BOTH PHASES COMPLETE - ready for run 007b",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
