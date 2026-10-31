#!/usr/bin/env bash
# M1 Phase 1 (proposal 0010): PM-input prefetch, then the PM-vs-Hargreaves
# drought decision — run sequentially, each logged with provenance to run_logs/.
# Intended to run inside `screen` on EC2. Step 2 runs only if step 1 succeeds.
#
# Usage: scripts/run_pm_decision_ec2.sh [CUTOFF ...]
#   no argument  -> one decision run at the configured spei_cutoff
#   -2.0 -1.5 -1.0 -> one run per cutoff, each with its own log and CSV
#                     (the set behind docs/prototype_runs/016)
set -u -o pipefail

# repo root, regardless of where this is invoked from
cd "$(git rev-parse --show-toplevel)" || { echo "not in a git repo"; exit 1; }

# conda env (defensive — harmless if already active)
if ! command -v python >/dev/null 2>&1 || [ -z "${CONDA_DEFAULT_ENV:-}" ]; then
  source ~/miniforge3/etc/profile.d/conda.sh
  conda activate cal-resilience
fi

# live progress through `tee` (unbuffered stdout), so the terminal updates in
# real time while the log captures everything
export PYTHONUNBUFFERED=1

PORTFOLIO="data/interim/full_spi_statewide.parquet"
[ -f "$PORTFOLIO" ] || { echo "ERROR: $PORTFOLIO not found — SFTP it first"; exit 1; }

mkdir -p run_logs
grep -q '^run_logs/$' .git/info/exclude 2>/dev/null || echo 'run_logs/' >> .git/info/exclude
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
SHA=$(git rev-parse --short HEAD)
PRE="run_logs/pm_prefetch_${STAMP}_${SHA}.log"

echo "=== STEP 1/2: PM-input prefetch -> $PRE ==="
{ echo "run: PM-input prefetch (proposal 0010, M1 Phase 1)"
  echo "date_utc: $STAMP"; echo "git: $(git rev-parse HEAD)"; echo "host: $(hostname)"
  echo "cmd: prefetch_cal_adapt.py --portfolio $PORTFOLIO --variables rsds,hursmin,hursmax,wspeed --scope all --parallelism 4 --resume"
  echo "----"; } | tee "$PRE"
python scripts/prefetch_cal_adapt.py \
    --portfolio "$PORTFOLIO" \
    --variables rsds,hursmin,hursmax,wspeed \
    --scope all --parallelism 4 --resume 2>&1 | tee -a "$PRE"
pre_rc=${PIPESTATUS[0]}
if [ "$pre_rc" -ne 0 ]; then
  echo "PREFETCH FAILED (exit $pre_rc) — skipping the decision step. See $PRE" | tee -a "$PRE"
  exit "$pre_rc"
fi

CUTOFFS=("$@")
[ ${#CUTOFFS[@]} -gt 0 ] || CUTOFFS=("")
dec_rc=0
for C in "${CUTOFFS[@]}"; do
  if [ -n "$C" ]; then
    TAG="c${C}"; CUTARG=(--cutoff "$C"); OUT="reports/pm_vs_hargreaves_${TAG}.csv"
  else
    TAG="config"; CUTARG=(); OUT="reports/pm_vs_hargreaves_diagnostic.csv"
  fi
  DEC="run_logs/pm_vs_hargreaves_${TAG}_$(date -u +%Y%m%dT%H%M%SZ)_${SHA}.log"
  echo "=== STEP 2/2: PM-vs-Hargreaves decision (${TAG}) -> $DEC ==="
  { echo "run: PM-vs-Hargreaves drought decision (proposal 0010, M1 Phase 1)"
    echo "date_utc: $(date -u +%Y%m%dT%H%M%SZ)"; echo "git: $(git rev-parse HEAD)"
    echo "spei_cutoff(config): $(grep -m1 spei_cutoff config/hazards.yaml | tr -d ' ')"
    echo "cmd: diagnose_pm_vs_hargreaves.py --portfolio $PORTFOLIO --cells 200 ${CUTARG[*]+${CUTARG[*]}} --out $OUT"
    echo "----"; } | tee "$DEC"
  python scripts/diagnose_pm_vs_hargreaves.py \
      --portfolio "$PORTFOLIO" --cells 200 ${CUTARG[@]+"${CUTARG[@]}"} --out "$OUT" 2>&1 | tee -a "$DEC"
  rc=${PIPESTATUS[0]}
  [ "$rc" -eq 0 ] || dec_rc=$rc
  echo "decision log: $DEC  (python exit $rc)"
done

echo; echo "=== DONE ==="
echo "prefetch log: $PRE"
exit "$dec_rc"
