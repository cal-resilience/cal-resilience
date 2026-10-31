#!/usr/bin/env bash
# Stall-detecting supervisor for the statewide cal_adapt pre-warm.
#
# Live cal_adapt S3 reads intermittently HANG on this host (workers sit at 0%
# CPU with dangling ESTABLISHED connections, never completing). prefetch_cal_adapt
# has no socket watchdog of its own, but it IS resumable (--resume + the on-disk
# cache skip re-downloads), so this wrapper: runs the prefetch, watches the status
# file's completion count AND the cache mtime, and when NEITHER advances for
# STALL_SECS it kills the process group and relaunches. Each restart retries the
# hung cell on a fresh connection and moves forward, so the full set is warmed
# unattended across however many restarts it takes.
#
#   bash scripts/prewarm_watchdog.sh
#
set -u
cd "$(dirname "$0")/.."

STATUS="data/interim/prefetch_status_statewide.json"
CACHE="data/interim/cal_adapt_cache"
PORTFOLIO="data/interim/full_spi_statewide.parquet"
LOG="reports/prewarm_watchdog.log"
STALL_SECS=180          # no progress this long -> treat as hung, restart
POLL_SECS=30
PARALLELISM=6
MAX_RESTARTS=400        # backstop; each restart makes forward progress

mkdir -p reports
echo "[$(date '+%F %T')] watchdog start" | tee -a "$LOG"

progress_marker() {
  # completions + newest cache-file mtime -> a single monotonic-ish signature
  local done newest
  done=$(python3 -c "import json;print(len(json.load(open('$STATUS'))['facilities']))" 2>/dev/null || echo 0)
  newest=$(find "$CACHE" -type f -printf '%T@\n' 2>/dev/null | sort -n | tail -1 | cut -d. -f1)
  echo "${done}:${newest:-0}"
}

launch() {
  conda run -n cal-resilience python scripts/prefetch_cal_adapt.py \
    --portfolio "$PORTFOLIO" --scope all --hazards all \
    --parallelism "$PARALLELISM" \
    --status-path "$STATUS" --resume >> "$LOG" 2>&1 &
  echo $!
}

# Kill the prefetch (conda wrapper + python workers) BY NAME on a stall. Matching
# on 'prefetch_cal_adapt' never hits this watchdog (its argv is the .sh path), so
# — unlike a process-group kill — it cannot take the supervisor down with it.
kill_prefetch() {
  pkill -TERM -f "prefetch_cal_adapt.py" 2>/dev/null
  sleep 5
  pkill -KILL -f "prefetch_cal_adapt.py" 2>/dev/null
}

restarts=0
while [ "$restarts" -lt "$MAX_RESTARTS" ]; do
  pid=$(launch)
  echo "[$(date '+%F %T')] launched prefetch pid=$pid (restart #$restarts)" | tee -a "$LOG"
  last_sig=$(progress_marker); last_change=$(date +%s)

  while kill -0 "$pid" 2>/dev/null; do
    sleep "$POLL_SECS"
    sig=$(progress_marker)
    if [ "$sig" != "$last_sig" ]; then
      last_sig="$sig"; last_change=$(date +%s)
    elif [ $(( $(date +%s) - last_change )) -ge "$STALL_SECS" ]; then
      done="${sig%%:*}"
      echo "[$(date '+%F %T')] STALL ${STALL_SECS}s at ${done} done -> kill prefetch, resume" | tee -a "$LOG"
      kill_prefetch
      break
    fi
  done

  # natural exit 0 = fully done
  if ! kill -0 "$pid" 2>/dev/null; then
    wait "$pid" 2>/dev/null; rc=$?
    if [ "$rc" -eq 0 ]; then
      echo "[$(date '+%F %T')] prefetch exited 0 — pre-warm COMPLETE ($(progress_marker | cut -d: -f1) facilities)" | tee -a "$LOG"
      exit 0
    fi
    echo "[$(date '+%F %T')] prefetch exited rc=$rc — resuming" | tee -a "$LOG"
  fi
  restarts=$((restarts+1))
  sleep 5
done
echo "[$(date '+%F %T')] hit MAX_RESTARTS=$MAX_RESTARTS; stopping (resume later with --resume)" | tee -a "$LOG"
exit 1
