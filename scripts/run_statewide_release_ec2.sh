#!/usr/bin/env bash
# =============================================================================
# A published statewide run (statewide-run-NNN) on EC2.
#
# A thin wrapper around scripts/run_statewide_ec2.sh. That script does the work
# (caches, SPI portfolio, prefetch, assessment, packaging). This one makes the
# run safe to publish:
#
#   1. refuses to start unless the checkout carries the methodology a published
#      run must have, and refuses uncommitted code/config changes:
#        #354  out-of-California coordinates rejected, SPI sign flips corrected
#        #356  M1 decision recorded (Hargreaves at -2.0 stays primary)
#        #357  one vote per GCM; reduced-ensemble disclosure (ensemble_gcms)
#        #359  GeoJSON ensemble_gcms_<hazard> / reduced_ensemble_<hazard> keys
#        #365  days_above_threshold bands recalibrated to 15/30
#              governing metric + bands beside every category (scoring/metric.py)
#   2. preserves what the run would overwrite: the current SPI portfolio (named
#      by its date) and any previous reports/statewide_* outputs.
#   3. logs the whole run, with a provenance header, to run_logs/ while still
#      printing live progress to the terminal (tee).
#   4. prints a post-run sanity summary.
#
# USAGE (on the EC2 box, inside screen or tmux):
#   cd ~/cal-resilience && git pull --ff-only
#   screen -S run016
#   REUSE_PORTFOLIO=1 bash scripts/run_statewide_release_ec2.sh 016
#
# The label is required: it names the log, the archive folder and the header.
# REUSE_PORTFOLIO=1 keeps the existing SPI portfolio instead of re-pulling DGS --
# use it when a run changes only methodology, so its delta is that change alone.
# Without it the portfolio is pulled live, as statewide-run-015 did.
#
# Re-running after an interruption is safe: archives are taken once, and the
# underlying runner resumes its prefetch and skips cached work.
#
# Knobs (env): PARALLELISM (prefetch, default 4 -- see #266), WORKERS
# (assessment processes, default 10), REUSE_PORTFOLIO (0/1, default 0).
#
# History: statewide-run-015 ran this script as run_statewide_015_ec2.sh,
# before it took a label.
# =============================================================================
set -u -o pipefail

LABEL="${1:-}"
[[ "$LABEL" =~ ^[0-9]{3}$ ]] || { echo "usage: $0 NNN   (e.g. 016)"; exit 2; }

cd "$(git rev-parse --show-toplevel)" || { echo "not in a git repo"; exit 1; }
export PYTHONUNBUFFERED=1
export PARALLELISM="${PARALLELISM:-4}"
export WORKERS="${WORKERS:-10}"
export REUSE_PORTFOLIO="${REUSE_PORTFOLIO:-0}"
export CAL_RESILIENCE_READONLY_CONFIG=1   # a run never writes tracked config (#372)
# A published run reads pinned input layers (#277); live layers are for
# development runs only.
if [ "${PIN_LAYERS:-1}" != "1" ]; then
  echo "ERROR: PIN_LAYERS=${PIN_LAYERS} -- a published run must read the pinned input layers."
  exit 2
fi
export PIN_LAYERS=1

# ---- 1. the checkout must carry the published methodology -------------------
missing=()
[ -f cal_resilience/portfolio/coordinate_bounds.py ] || missing+=("#354 coordinate check")
[ -f docs/prototype_runs/016_pm_vs_hargreaves_decision.md ] || missing+=("#356 M1 decision")
[ -f cal_resilience/hazards/_ensemble.py ] || missing+=("#357 one vote per GCM")
grep -q '"ensemble_gcms"' cal_resilience/scoring/leed_v5.py 2>/dev/null \
  || missing+=("#357 reduced-ensemble disclosure")
grep -q 'reduced_ensemble_{' cal_resilience/pipeline.py 2>/dev/null \
  || missing+=("#359 GeoJSON model-count keys")
[ -f docs/methods/extreme_heat_thresholds.md ] || missing+=("#365 heat recalibration")
[ -f cal_resilience/scoring/metric.py ] || missing+=("metric + bands beside every category")
grep -q "hazard-metrics-csv" scripts/run_statewide_ec2.sh || missing+=("per-indicator hazard-metrics CSV")
grep -q 'refresh=True' scripts/run_statewide_ec2.sh \
  || missing+=("runner: live SPI pull")
[ -s config/input_layers.lock.yaml ] && grep -q '^  swrcb_sabl:' config/input_layers.lock.yaml \
  || missing+=("#277 pinned input layers (config/input_layers.lock.yaml)")
if [ ${#missing[@]} -gt 0 ]; then
  echo "ERROR: this checkout is missing prerequisites for a published run:"
  printf '  - %s\n' "${missing[@]}"
  echo "Merge them to main, then: git pull --ff-only"
  exit 1
fi
if [ -n "$(git status --porcelain -- cal_resilience config)" ]; then
  echo "ERROR: uncommitted changes under cal_resilience/ or config/ -- a published"
  echo "run must come from a clean commit. Stash or commit them first."
  git status --short -- cal_resilience config
  exit 1
fi

STAMP=$(date -u +%Y%m%dT%H%M%SZ)
SHA=$(git rev-parse --short HEAD)
mkdir -p run_logs
grep -q '^run_logs/$' .git/info/exclude 2>/dev/null || echo 'run_logs/' >> .git/info/exclude
LOG="run_logs/statewide_run${LABEL}_${STAMP}_${SHA}.log"

# ---- 2. preserve what the run overwrites ------------------------------------
PORTFOLIO=data/interim/full_spi_statewide.parquet
if [ -f "$PORTFOLIO" ]; then
  # Name the snapshot by the portfolio file's own date, so each SPI pull a
  # published run used is kept once.
  PDATE=$(date -u -r "$PORTFOLIO" +%Y%m%d 2>/dev/null || stat -c %y "$PORTFOLIO" | cut -c1-10 | tr -d -)
  SNAP="data/interim/full_spi_statewide_${PDATE}.parquet"
  if [ ! -f "$SNAP" ]; then
    cp -p "$PORTFOLIO" "$SNAP"
    echo "preserved the current portfolio -> $SNAP"
  fi
fi
if ls reports/statewide_summary.csv >/dev/null 2>&1; then
  PRIOR="reports/pre_run${LABEL}_${STAMP}"
  mkdir -p "$PRIOR"
  mv reports/statewide_default_assessment.xlsx reports/statewide_summary.csv \
     reports/statewide_water_supply.csv reports/statewide.geojson \
     reports/statewide_indicators.csv reports/statewide_hazard_metrics.csv "$PRIOR"/ 2>/dev/null
  echo "moved previous statewide outputs -> $PRIOR"
fi

# ---- 3. the run, logged -----------------------------------------------------
{ echo "run: statewide-run-${LABEL}"
  echo "date_utc: $STAMP"
  echo "git: $(git rev-parse HEAD)"
  echo "host: $(hostname)"
  echo "knobs: PARALLELISM=$PARALLELISM WORKERS=$WORKERS REUSE_PORTFOLIO=$REUSE_PORTFOLIO"
  echo "spei_cutoff(config): $(grep -m1 spei_cutoff config/hazards.yaml | tr -d ' ')"
  echo "ensemble_weighting(config): $(grep -m1 '^ensemble_weighting' config/ensemble.yaml | tr -d ' ')"
  # Per-layer tags and hashes are logged by step 5a after they are verified.
  echo "input_layers(lock): sha256:$(sha256sum config/input_layers.lock.yaml 2>/dev/null | cut -c1-12)"
  echo "----"; } | tee "$LOG"

bash scripts/run_statewide_ec2.sh 2>&1 | tee -a "$LOG"
rc=${PIPESTATUS[0]}
echo "run_statewide_ec2.sh exit: $rc" | tee -a "$LOG"
[ "$rc" -eq 0 ] || { echo "RUN FAILED -- see $LOG. Re-running this script resumes."; exit "$rc"; }
# The run must leave tracked code and config as it found them, or the next
# published run's guard above refuses to start (#372).
if [ -n "$(git status --porcelain -- cal_resilience config)" ]; then
  { echo "ERROR: the run modified tracked files under cal_resilience/ or config/:"
    git status --short -- cal_resilience config
    echo "This is a bug (#372): a run must not write tracked config. The outputs"
    echo "are usable, but restore the files before the next run and report it."; } | tee -a "$LOG"
  exit 1
fi

# ---- 4. sanity summary ------------------------------------------------------
# A file, not a stdin heredoc: `conda run` does not forward stdin.
source "$HOME/miniforge3/etc/profile.d/conda.sh"
CHECK_PY="$(mktemp -t run_check.XXXXXX.py)"
cat > "$CHECK_PY" <<'PY'
import pandas as pd

kw = dict(low_memory=False, keep_default_na=False)  # keep the string "NA"
s = pd.read_csv("reports/statewide_summary.csv", **kw)
p = pd.read_parquet("data/interim/full_spi_statewide.parquet")
print(f"portfolio facilities: {len(p):,}   summary rows: {len(s):,}   "
      f"facilities scored: {s.bldg_id.nunique():,}")
for h in ("drought", "extreme_heat", "high_wind", "wildfire", "water_supply_drought"):
    x = s[s.hazard_id == h]
    print(f"{h:22s} risk {x.risk.value_counts().to_dict()}")
    print(f"{'':22s} ensemble_gcms {x.ensemble_gcms.value_counts().head(4).to_dict()}")
PY
conda run --no-capture-output -n cal-resilience python "$CHECK_PY" 2>&1 | tee -a "$LOG"
rm -f "$CHECK_PY"
# Skipped facilities never reach the summary CSV; the pipeline's RUN SUMMARY
# names them, so read the coordinate outcomes from the log.
SIGN=$(grep -h "corrected a dropped longitude sign" "$LOG" | tail -1)
OUTSIDE=$(grep -h "coordinate outside California" "$LOG" | tail -1)
{ echo "SPI sign corrections: ${SIGN:-none logged}"
  echo "skipped outside California: ${OUTSIDE:-none logged}"; } | tee -a "$LOG"

echo
echo "=== statewide-run-${LABEL} DONE ==="
echo "log:      $LOG"
echo "tarball:  $(ls -t statewide_results_*.tar.gz 2>/dev/null | head -1)"
echo "Send back the log and the tarball. Then STOP the instance."
