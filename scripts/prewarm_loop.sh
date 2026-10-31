#!/usr/bin/env bash
# Long-haul, resumable statewide cal_adapt pre-warm.
#
# Warms the ~1,326 cold LOCA2 cells for the full SPI portfolio. This is a
# multi-DAY unattended job: each cold cell reads ~62-70 per-GCM Zarr stores of
# multi-decade daily data (~a few minutes per fetch even with the concurrent
# per-GCM read), and there are ~21 fetches per cell.
#
# Design (learned the hard way):
#  * A single fetch is SLOW-BUT-COMPLETES (~400 s for a cold 70-sim decade), not
#    a hang — so DO NOT stall-kill it. Earlier attempts warmed 0 cells because a
#    short timeout aborted every legit fetch mid-read.
#  * The in-process cal_adapt fetch watchdog (CAL_ADAPT_FETCH_TIMEOUT) catches a
#    TRUE hang and lets the prefetch skip that fetch, so the job self-heals
#    without a process-level stall detector. We set it HIGH (1200 s) so it only
#    fires on a genuine wedge, never on a slow-but-working read.
#  * prefetch_cal_adapt is resumable (--resume + on-disk cache), so this is just
#    a relaunch-on-nonzero-exit loop: run to completion (exit 0 = done), and if a
#    worker dies / the process exits non-zero, wait and resume. No fetch is ever
#    killed by this wrapper.
#
#   nohup bash scripts/prewarm_loop.sh > reports/prewarm_loop_nohup.log 2>&1 &
set -u
cd "$(dirname "$0")/.."

STATUS="data/interim/prefetch_status_statewide.json"
PORTFOLIO="data/interim/full_spi_statewide.parquet"
LOG="reports/prewarm_loop.log"

export CAL_ADAPT_FETCH_TIMEOUT="${CAL_ADAPT_FETCH_TIMEOUT:-1200}"  # per-fetch hang guard (s)
export CAL_ADAPT_ZARR_CONCURRENCY="${CAL_ADAPT_ZARR_CONCURRENCY:-8}"  # per-GCM threads / fetch
PARALLELISM="${PARALLELISM:-6}"   # facility worker processes (separate GILs)

mkdir -p reports
echo "[$(date '+%F %T')] prewarm loop start (fetch_timeout=${CAL_ADAPT_FETCH_TIMEOUT}s, zarr_conc=${CAL_ADAPT_ZARR_CONCURRENCY}, workers=${PARALLELISM})" | tee -a "$LOG"

attempt=0
while true; do
  attempt=$((attempt+1))
  done=$(python3 -c "import json;print(len(json.load(open('$STATUS'))['facilities']))" 2>/dev/null || echo 0)
  echo "[$(date '+%F %T')] attempt #$attempt — $done facilities complete so far" | tee -a "$LOG"

  conda run -n cal-resilience python scripts/prefetch_cal_adapt.py \
    --portfolio "$PORTFOLIO" --scope all --hazards all \
    --parallelism "$PARALLELISM" \
    --status-path "$STATUS" --resume >> "$LOG" 2>&1
  rc=$?

  if [ "$rc" -eq 0 ]; then
    fin=$(python3 -c "import json;print(len(json.load(open('$STATUS'))['facilities']))" 2>/dev/null || echo '?')
    echo "[$(date '+%F %T')] prefetch exited 0 — PRE-WARM COMPLETE ($fin facilities)" | tee -a "$LOG"
    exit 0
  fi
  echo "[$(date '+%F %T')] prefetch exited rc=$rc — resuming in 30s" | tee -a "$LOG"
  sleep 30
done
