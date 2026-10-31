#!/usr/bin/env bash
# Chained full-portfolio Cal-Adapt prefetch under a daily bandwidth schedule.
#
# Phase 1: global no-drought (extreme_heat, extreme_cold, high_wind), --resume
# Phase 2: drought backfill (drought hazard only), --resume
# Phase 2 only runs if Phase 1 exits 0 naturally.
#
# Bandwidth schedule (America/Los_Angeles):
#   constant parallelism=8 (user is on Ethernet; household Wi-Fi
#   not affected by S3 traffic). Schedule defined in
#   scripts/prefetch_supervisor.py BANDWIDTH_SCHEDULE.
#
# Implementation lives in scripts/prefetch_supervisor.py — this
# wrapper exists so the screen launcher contract
#
#   screen -dmS cal-resilience-prefetch bash -c '... ./scripts/run_chained_prefetch.sh; ...; read'
#
# stays unchanged. The supervisor handles SIGTERM/SIGKILL of the
# prefetch process group at each schedule boundary so multiprocessing
# workers do not orphan.
#
# Logs to data/interim/prefetch_chained_<TIMESTAMP>.log and writes
# data/notes/prefetch_chained_status.txt with current phase and
# bandwidth-window state.

set -e
cd "$(dirname "$0")/.."

exec python scripts/prefetch_supervisor.py
