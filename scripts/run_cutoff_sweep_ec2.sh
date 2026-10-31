#!/usr/bin/env bash
# =============================================================================
# Drought cutoff sweep — statewide, one assessment per SPEI cutoff (#1)
#
# Run 012 showed that new threshold values cannot fix the saturated drought
# column, because the saturation happens before banding does. At the -1.0
# "moderate drought" bar a warmed California is in drought most months, so the
# fraction pins against its ceiling: 37.2% of facilities sit at exactly 1.000
# at end-century under Hargreaves, and p67 = 1.000. Above the 67th percentile
# every facility carries the identical value. No threshold separates that.
#
# So the question is which cutoff to band against, and that is answered by
# comparing real statewide distributions rather than by argument. This script
# produces them.
#
# WHAT IT DOES NOT DO: prefetch. The Cal-Adapt cache is already warm from run
# 012 and a cutoff changes nothing about which data is fetched -- it is applied
# to the SPEI series after computation. Each rung is assessment only, roughly
# 1h40m, against ~8h if this re-ran the full pipeline.
#
# WHAT IT DOES NOT TOUCH: config/hazards.yaml. Each rung gets a patched COPY of
# the config directory and points the run at it via CAL_RESILIENCE_CONFIG_DIR.
# Editing the tracked config in place would leave a dirty tree, conflict with a
# `git pull` mid-sweep, and -- worst -- attribute an output to a config that no
# longer exists on disk by the time anyone reads it.
#
# PREREQUISITES
#   * Run 012's cache in place (~305 GB). Nothing new is downloaded.
#   * The repo at a commit including the configurable cutoff (#268).
#
# USAGE (on the instance)
#   tmux new -s sweep
#   cd ~/cal-resilience
#   bash scripts/run_cutoff_sweep_ec2.sh 2>&1 | tee -a run_cutoff_sweep.log
#
#   # or a single rung / a different set:
#   CUTOFFS="-1.5" bash scripts/run_cutoff_sweep_ec2.sh
#   CUTOFFS="-1.25 -1.5 -1.75 -2.0" bash scripts/run_cutoff_sweep_ec2.sh
#
# Re-running is safe and cheap to resume: a rung whose tarball already exists is
# skipped, so an interrupted sweep picks up at the rung it died on rather than
# redoing hours of completed assessment.
#
# THE 2026-10 RE-SWEEP (#383). Every rung above measured an SPEI computed with
# precipitation in kg m-2 s-1, never converted to mm: a standardised -PET index.
# The cutoff and bands are re-chosen on corrected values, so the defaults are now:
#   * HAZARD=drought: a cutoff changes nothing else, so the other ten hazards
#     are not re-assessed (empty HAZARD runs them all, as before);
#   * CUTOFFS from -1.0 to -2.0 in 0.25 steps: corrected values sit far lower, so
#     the conventional -1.0 is back in play;
#   * SWEEP_LABEL=c383 in every file name. Without it the old
#     statewide_cutoff_1p5 / 2p0 tarballs on the box would make this script SKIP
#     those rungs as already done.
# It refuses to run on a checkout without the units fix. Analyse the rungs with
# scripts/analyze_drought_sweep.py.
# =============================================================================
set -euo pipefail

REPO_DIR="${REPO_DIR:-$HOME/cal-resilience}"
ENV_NAME="${ENV_NAME:-cal-resilience}"
SCENARIO="${SCENARIO:-ssp3-7.0}"
WORKERS="${WORKERS:-10}"
PORTFOLIO="${PORTFOLIO:-data/interim/full_spi_statewide.parquet}"
CUTOFFS="${CUTOFFS:--1.0 -1.25 -1.5 -1.75 -2.0}"
HAZARD="${HAZARD-drought}"
LABEL="${SWEEP_LABEL-c383}"

cd "$REPO_DIR"

# Miniforge's `-b` install deliberately does not touch the shell profile, so a
# fresh SSH session has $HOME/miniforge3 present and `conda` absent from PATH.
# Without this, reconnecting to the box is enough to make the whole script fail
# on its first command with a bare "conda: command not found" -- which reads
# like a broken environment rather than an unsourced profile.
if ! command -v conda >/dev/null 2>&1; then
  if [ -f "$HOME/miniforge3/etc/profile.d/conda.sh" ]; then
    # shellcheck disable=SC1091
    source "$HOME/miniforge3/etc/profile.d/conda.sh"
  else
    echo "ERROR: conda is not on PATH and $HOME/miniforge3 was not found."
    echo "       Run scripts/run_statewide_ec2.sh first -- it installs Miniforge"
    echo "       and builds the '$ENV_NAME' env. This script only assesses."
    exit 1
  fi
fi

conda env list | grep -qE "^${ENV_NAME}\s" || {
  echo "ERROR: conda env '$ENV_NAME' not found. Available:"
  conda env list | sed 's/^/       /'
  exit 1
}

RUN=(conda run -n "$ENV_NAME" --no-capture-output)
say() { echo; echo "=== [$(date '+%Y-%m-%d %H:%M:%S')] $* ==="; }

say "0. Preflight"
[ -f "$PORTFOLIO" ] || { echo "ERROR: $PORTFOLIO not found."; exit 1; }
echo "git: $(git rev-parse HEAD)  label: ${LABEL:-<none>}  hazard: ${HAZARD:-<all>}  cutoffs: $CUTOFFS"

# A sweep on the pre-#383 code would re-measure the unconverted index and look
# entirely normal. Refuse it.
grep -q "def precip_to_mm_per_day" cal_resilience/hazards/_drought_utils.py || {
  echo "ERROR: this checkout predates the drought precipitation-units fix (#383)."
  echo "       git pull, then re-run."
  exit 1
}
HAZ_ARGS=()
[ -n "$HAZARD" ] && HAZ_ARGS=(--hazard "$HAZARD")

# The sweep is assessment-only, so a cold cache would silently turn each rung
# into a multi-hour fetch instead of failing. Check for one variable that run
# 012 must have cached; its absence means this is the wrong box or the wrong
# state, and that is worth stopping for.
CACHE_DIR="data/interim/cal_adapt_cache"
# No `| head -N` here. Under `set -o pipefail`, head exits once it has its N
# lines, find takes SIGPIPE and returns 141, pipefail propagates it and set -e
# kills the script -- silently, right after the "0. Preflight" banner and with
# no error text at all. It fires only when the cache holds MORE than N files,
# i.e. only when the cache is warm, which is the case this check exists to
# confirm. A bounded probe that breaks exactly on success is worse than an
# unbounded one; counting ~9,000 filenames costs milliseconds.
CACHED=$(find "$CACHE_DIR/pr" -name '*.nc' 2>/dev/null | wc -l | tr -d ' ')
echo "cache probe: ${CACHED} pr specs on disk"
[ "${CACHED:-0}" -ge 100 ] || {
  echo "ERROR: Cal-Adapt cache looks cold (${CACHED} pr specs)."
  echo "       This script does NOT prefetch. Run run_statewide_ec2.sh first."
  exit 1
}

AVAIL_GB=$(df -BG --output=avail . | tail -1 | tr -dc '0-9')
echo "disk available: ${AVAIL_GB} GB"
# Each rung writes ~1.7 GB of indicators CSV plus the other artefacts.
NEED=$(( $(echo "$CUTOFFS" | wc -w) * 4 + 10 ))
[ "${AVAIL_GB:-0}" -ge "$NEED" ] || {
  echo "ERROR: ${AVAIL_GB} GB free, need ~${NEED} GB for $(echo "$CUTOFFS" | wc -w) rung(s)."
  exit 1
}

mkdir -p reports sweep_configs

for CUTOFF in $CUTOFFS; do
  # "-1.5" -> "1p5", for filenames that survive a shell and a scp.
  TAG=$(echo "$CUTOFF" | tr -d '-' | tr '.' 'p')
  [ -n "$LABEL" ] && TAG="${LABEL}_${TAG}"
  TARBALL="statewide_cutoff_${TAG}.tar.gz"

  if [ -f "$TARBALL" ]; then
    say "SKIP cutoff ${CUTOFF} — ${TARBALL} already present"
    continue
  fi

  say "Cutoff ${CUTOFF} — patching a config copy"
  CFG_DIR="sweep_configs/cutoff_${TAG}"
  rm -rf "$CFG_DIR"
  cp -r config "$CFG_DIR"

  # Patch via the YAML parser, not sed: hazards.yaml has several `params`
  # blocks' worth of keys and a regex would be guessing at indentation.
  "${RUN[@]}" python - "$CFG_DIR/hazards.yaml" "$CUTOFF" <<'PY'
import sys, yaml, pathlib
path, cutoff = pathlib.Path(sys.argv[1]), float(sys.argv[2])
doc = yaml.safe_load(path.read_text())
doc["hazards"]["drought"].setdefault("params", {})["spei_cutoff"] = cutoff
path.write_text(yaml.safe_dump(doc, sort_keys=False))
print(f"  patched drought.params.spei_cutoff = {cutoff}")
PY

  # Read it back rather than trusting the write. A sweep whose rungs all ran at
  # the same cutoff would look completely normal in the logs and be worthless.
  GOT=$("${RUN[@]}" python -c "
import yaml,sys
print(yaml.safe_load(open('$CFG_DIR/hazards.yaml'))['hazards']['drought']['params']['spei_cutoff'])")
  echo "  verified in $CFG_DIR/hazards.yaml: spei_cutoff = ${GOT}"
  [ "$(echo "$GOT == $CUTOFF" | bc -l 2>/dev/null || echo 1)" = "1" ] || {
    echo "ERROR: patched config reads ${GOT}, expected ${CUTOFF}"; exit 1; }

  say "Cutoff ${CUTOFF} — assessment (all hazards ~1h40m; drought only est. 20-40 min; warm cache)"
  CAL_RESILIENCE_CONFIG_DIR="$REPO_DIR/$CFG_DIR" "${RUN[@]}" \
    python -m cal_resilience.cli assess \
      --portfolio "$PORTFOLIO" \
      "${HAZ_ARGS[@]}" \
      --scenario "$SCENARIO" --no-geocode \
      --workers "$WORKERS" \
      -o "reports/statewide_cutoff_${TAG}.xlsx" \
      --summary-csv "reports/statewide_cutoff_${TAG}_summary.csv" \
      --water-supply-csv "reports/statewide_cutoff_${TAG}_water_supply.csv" \
      --geojson "reports/statewide_cutoff_${TAG}.geojson" \
      --indicators-csv "reports/statewide_cutoff_${TAG}_indicators.csv" \
      --log-level INFO

  say "Cutoff ${CUTOFF} — package"
  tar -czf "$TARBALL" -C reports \
    "statewide_cutoff_${TAG}.xlsx" \
    "statewide_cutoff_${TAG}_summary.csv" \
    "statewide_cutoff_${TAG}_water_supply.csv" \
    "statewide_cutoff_${TAG}.geojson" \
    "statewide_cutoff_${TAG}_indicators.csv"
  echo "  bundled: $REPO_DIR/$TARBALL"
done

say "DONE"
echo "Fetch to your laptop:"
for CUTOFF in $CUTOFFS; do
  TAG=$(echo "$CUTOFF" | tr -d '-' | tr '.' 'p')
  [ -n "$LABEL" ] && TAG="${LABEL}_${TAG}"
  echo "  scp ubuntu@<instance-ip>:$REPO_DIR/statewide_cutoff_${TAG}.tar.gz ."
done
echo
echo "STOP or TERMINATE the instance to stop billing."
