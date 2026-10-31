#!/usr/bin/env bash
# =============================================================================
# Projected-ETo library — prefetch the two missing SSPs, then build (#257)
#
# The library samples ~261 CIMIS station cells, not 26,206 facilities, so this
# is a small job by this repo's standards. What makes it need a runner at all is
# that it spans three scenarios and the cache only holds one of them.
#
# WHAT IS ALREADY ON DISK. Run 015 prefetched the station cells, but the
# prefetch had no --scenario flag at the time (it landed in #297), so everything
# it wrote is ssp3-7.0 plus the scenario-independent historical baseline.
# ssp2-4.5 and ssp5-8.5 have never been fetched for these cells.
#
# WHY --variables AND NOT --hazards drought. `--hazards drought` resolves to the
# six PM variables PLUS `pr`, and sets include_drought, which adds the extended
# continuous SPEI ranges (1961-2014, 2015-2060, 2015-2099). The ETo library
# reads three 30-year windows and never touches `pr`. Naming the variables
# explicitly fetches 18 specs per scenario instead of 42, and none of the
# difference would be read.
#
# WHY THE PROBE. The disk estimate for a prefetch has been wrong by 10x in this
# project before, by counting specs per variable instead of per (variable,
# horizon). So step 3 fetches ONE station, measures what actually landed, and
# extrapolates from bytes on disk rather than from arithmetic. It costs a couple
# of minutes and it is the step that makes the estimate trustworthy.
#
# CREDENTIALS. The station list comes from DWR's SFTP and the scripts read it
# from the environment only. Export before running; never write these to a file
# in the repo:
#
#   export CIMIS_SFTP_HOST=<cimis-sftp-host>      # from your DWR CIMIS SFTP access
#   export CIMIS_SFTP_USER=<cimis-sftp-username>
#   export CIMIS_SFTP_PASS=...
#
# USAGE (on the instance)
#   tmux new -s eto
#   cd ~/cal-resilience
#   bash scripts/run_eto_library_ec2.sh 2>&1 | tee -a run_eto_library.log
#
#   # just the probe, to size the job before committing to it:
#   PROBE_ONLY=1 bash scripts/run_eto_library_ec2.sh
#
#   # a scenario at a time:
#   NEW_SCENARIOS="ssp2-4.5" bash scripts/run_eto_library_ec2.sh
#
# Re-running is safe: the prefetch is --resume, and the build is cache-only.
# =============================================================================
set -euo pipefail

REPO_DIR="${REPO_DIR:-$HOME/cal-resilience}"
ENV_NAME="${ENV_NAME:-cal-resilience}"
PORTFOLIO="${PORTFOLIO:-data/interim/cimis_stations.parquet}"
CACHE_DIR="${CACHE_DIR:-data/interim/cal_adapt_cache}"
OUT_DIR="${OUT_DIR:-dist/eto_library}"
PARALLELISM="${PARALLELISM:-4}"

# The six ASCE-EWRI Penman-Monteith inputs. No `pr` -- see the header.
PM_VARIABLES="${PM_VARIABLES:-tasmin,tasmax,rsds,hursmin,hursmax,wspeed}"

# Scenarios to FETCH. ssp3-7.0 is already on disk from run 015; listing it here
# would be harmless (--resume skips what exists) but slow to verify, so it is
# excluded by default and still built in step 4.
NEW_SCENARIOS="${NEW_SCENARIOS:-ssp2-4.5 ssp5-8.5}"
# Scenarios to BUILD. All three, which is the point of the artefact.
BUILD_SCENARIOS="${BUILD_SCENARIOS:-ssp2-4.5,ssp3-7.0,ssp5-8.5}"

PROBE_ONLY="${PROBE_ONLY:-0}"
DAILY="${DAILY:-0}"

cd "$REPO_DIR"

# Miniforge's `-b` install deliberately does not touch the shell profile, so a
# fresh SSH session has $HOME/miniforge3 present and `conda` absent from PATH.
if ! command -v conda >/dev/null 2>&1; then
  if [ -f "$HOME/miniforge3/etc/profile.d/conda.sh" ]; then
    # shellcheck disable=SC1091
    source "$HOME/miniforge3/etc/profile.d/conda.sh"
  else
    echo "ERROR: conda is not on PATH and $HOME/miniforge3 was not found."
    echo "       Run scripts/run_statewide_ec2.sh first -- it installs Miniforge."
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
cache_bytes() { du -sb "$CACHE_DIR" 2>/dev/null | cut -f1; }

# --------------------------------------------------------------------------- #
say "0. Preflight"

for v in CIMIS_SFTP_HOST CIMIS_SFTP_USER CIMIS_SFTP_PASS; do
  [ -n "${!v:-}" ] || { echo "ERROR: \$$v is not set (see the header)."; exit 1; }
done
echo "  CIMIS SFTP credentials present in the environment"

# The ssp3-7.0 half must already be there. If it is not, this is the wrong box
# or the wrong state, and the build would silently skip every station.
WARM=$(find "$CACHE_DIR/wspeed/statistical_daily/ssp3-7.0" -name '2031_2060.nc' 2>/dev/null | wc -l | tr -d ' ')
echo "  cache probe: ${WARM} station cells with ssp3-7.0 wspeed mid-century"
[ "${WARM:-0}" -ge 100 ] || {
  echo "ERROR: the run-015 station cache looks absent (${WARM} cells)."
  echo "       This script fetches the two MISSING scenarios; it does not"
  echo "       rebuild the ssp3-7.0 half. Run run_validation_ec2.sh first."
  exit 1
}

AVAIL_GB=$(df -BG --output=avail . | tail -1 | tr -dc '0-9')
echo "  disk available: ${AVAIL_GB} GB"

# --------------------------------------------------------------------------- #
say "1. Station portfolio"
if [ -f "$PORTFOLIO" ]; then
  echo "  present: $PORTFOLIO"
else
  "${RUN[@]}" python scripts/make_cimis_station_portfolio.py
  [ -f "$PORTFOLIO" ] || { echo "ERROR: $PORTFOLIO was not written."; exit 1; }
fi
N_STATIONS=$("${RUN[@]}" python -c "
import pandas as pd; print(len(pd.read_parquet('$PORTFOLIO')))")
echo "  stations: $N_STATIONS"

# --------------------------------------------------------------------------- #
say "2. Fetch plan"
for SC in $NEW_SCENARIOS; do
  "${RUN[@]}" python - "$SC" "$PM_VARIABLES" <<'PY'
import importlib.util, sys
sc, vars_ = sys.argv[1], tuple(sys.argv[2].split(","))
spec = importlib.util.spec_from_file_location("pf", "scripts/prefetch_cal_adapt.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
specs = m._build_fetch_specs(vars_, include_drought=False, scenario=sc)
new = [s for s in specs if s[2] != "historical"]
print(f"  {sc}: {len(specs)} specs, {len(new)} scenario-dependent "
      f"({len(specs) - len(new)} historical, already cached and shared)")
PY
done

# --------------------------------------------------------------------------- #
say "3. Size probe — one station, measured not estimated"
PROBE_SC=$(echo "$NEW_SCENARIOS" | awk '{print $1}')

# A one-row portfolio, not the positional bldg_id shorthand: that positional is
# mutually exclusive with --portfolio and resolves coordinates through SPI
# rather than through the station parquet. Slicing the parquet keeps the probe
# on exactly the same code path as the full run.
PROBE_PORTFOLIO="data/interim/cimis_stations_probe.parquet"
PROBE_ID=$("${RUN[@]}" python - "$PORTFOLIO" "$PROBE_PORTFOLIO" <<'PROBEPY'
import sys
import pandas as pd
df = pd.read_parquet(sys.argv[1]).head(1)
df.to_parquet(sys.argv[2])
print(df.iloc[0]["bldg_id"])
PROBEPY
)
echo "  scenario=$PROBE_SC  station=$PROBE_ID"

BEFORE=$(cache_bytes)
"${RUN[@]}" python scripts/prefetch_cal_adapt.py \
  --portfolio "$PROBE_PORTFOLIO" \
  --scope all \
  --variables "$PM_VARIABLES" \
  --scenario "$PROBE_SC" \
  --parallelism 2 \
  --status-path "data/interim/prefetch_status_eto_probe.json" \
  --resume
AFTER=$(cache_bytes)

DELTA=$(( AFTER - BEFORE ))
DELTA_MB=$(echo "$DELTA" | awk '{printf "%.1f", $1/1048576}')
echo "  one station added: ${DELTA_MB} MB"

if [ "$DELTA" -le 0 ]; then
  echo "  NOTE: nothing was added -- this station was already cached for"
  echo "        $PROBE_SC. The estimate below cannot be measured; re-run with"
  echo "        a station that is not yet cached, or accept the fetch untimed."
  NEED_GB="?"
else
  N_SC=$(echo "$NEW_SCENARIOS" | wc -w | tr -d ' ')
  NEED_GB=$(echo "$DELTA $N_STATIONS $N_SC" | awk '{printf "%.1f", $1*$2*$3/1073741824}')
  echo "  projected for ${N_STATIONS} stations x ${N_SC} scenario(s): ${NEED_GB} GB"
  # 20% headroom, plus a few GB for the outputs.
  NEED_INT=$(echo "$NEED_GB" | awk '{printf "%.0f", $1*1.2 + 5}')
  [ "${AVAIL_GB:-0}" -ge "$NEED_INT" ] || {
    echo "ERROR: ${AVAIL_GB} GB free, need ~${NEED_INT} GB (measured + 20% + outputs)."
    exit 1
  }
fi

if [ "$PROBE_ONLY" = "1" ]; then
  say "PROBE ONLY — stopping before the full prefetch"
  echo "Re-run without PROBE_ONLY=1 to continue."
  exit 0
fi

# --------------------------------------------------------------------------- #
for SC in $NEW_SCENARIOS; do
  say "4. Prefetch ${SC} — ${N_STATIONS} stations, 6 variables"
  "${RUN[@]}" python scripts/prefetch_cal_adapt.py \
    --portfolio "$PORTFOLIO" \
    --scope all \
    --variables "$PM_VARIABLES" \
    --scenario "$SC" \
    --parallelism "$PARALLELISM" \
    --status-path "data/interim/prefetch_status_eto_${SC}.json" \
    --resume
  echo "  cache now: $(du -sh "$CACHE_DIR" | cut -f1)"
done

# --------------------------------------------------------------------------- #
say "5. Build the library — ${BUILD_SCENARIOS}"
# Cache-only on purpose: --allow-fetch is NOT passed. A station missing any
# (variable, horizon, scenario) is skipped and counted, which is the honest
# outcome; letting it fetch would turn a gap into an unbounded download.
#
# Coastal stations whose own LOCA2 cell is ocean are NOT a gap. The prefetch
# above resolved them to a nearest land cell within one ring and warmed that
# cell, recording the choice in data/interim/off_grid_substitutes.yaml; the
# build reads the same census, so it samples the cell that was warmed (#300).
# A skip here therefore means a genuinely unfetched spec, not a waterfront
# station. Pass --no-substitutes to get the strict own-cell behaviour back.
BUILD_ARGS=(--out-dir "$OUT_DIR" --scenarios "$BUILD_SCENARIOS")
# DOI=10.5281/zenodo.NNNNNNN bakes the citation into the bundle. Reserve it on
# Zenodo before this build -- see docs/runbook/library_release.md.
[ -n "${DOI:-}" ] && BUILD_ARGS+=(--doi "$DOI")
# DAILY=1 adds the five-percentile daily series (~20 M rows). Read the
# module docstring first: a percentile series is not a member, and daily
# percentiles do not sum to the annual ones.
[ "$DAILY" = "1" ] && BUILD_ARGS+=(--daily)
"${RUN[@]}" python scripts/build_eto_library.py "${BUILD_ARGS[@]}"

# --------------------------------------------------------------------------- #
say "6. Package"
# A bundle is a tree now, so `-d` alone is too weak: a build that died halfway
# through 261 station directories passes it. Check the files that are written
# LAST, and reconcile the manifest against what is on disk.
for f in manifest.csv SHA256SUMS.txt README.md methodology.md eto_annual.csv; do
  [ -s "$OUT_DIR/$f" ] || { echo "ERROR: $OUT_DIR/$f missing or empty."; exit 1; }
done
MANIFEST_ROWS=$(( $(wc -l < "$OUT_DIR/manifest.csv") - 1 ))
# -mindepth 3, because the per-station files live at
# <station>/<scenario>/<file>.csv while the root CSVs sit at depth 1. Matching
# on name instead counts the root `eto_annual.csv` too -- it ends in
# `_annual.csv` -- so the reconciliation was off by exactly one and refused to
# package a bundle that was correct. (`eto_monthly_climatology.csv` does not
# match `*_monthly.csv`, which is why it was one and not two.)
DATA_FILES=$(find "$OUT_DIR" -mindepth 3 -name '*.csv' | wc -l | tr -d ' ')
echo "  manifest rows: ${MANIFEST_ROWS}   data files on disk: ${DATA_FILES}"
[ "$MANIFEST_ROWS" = "$DATA_FILES" ] || {
  echo "ERROR: manifest lists ${MANIFEST_ROWS} files but ${DATA_FILES} are on disk."
  exit 1; }
echo "  stations: $(find "$OUT_DIR" -name station.json | wc -l | tr -d ' ')"
echo "  size: $(du -sh "$OUT_DIR" | cut -f1)"
# Verify before packaging, not after: a corrupt file inside a tarball is much
# more expensive to discover.
( cd "$OUT_DIR" && sha256sum -c SHA256SUMS.txt --quiet ) || {
  echo "ERROR: checksum verification failed inside $OUT_DIR."; exit 1; }
echo "  sha256: all files verify"
head -3 "$OUT_DIR/manifest.csv"
TARBALL="eto_library.tar.gz"
tar -czf "$TARBALL" -C "$(dirname "$OUT_DIR")" "$(basename "$OUT_DIR")"
echo "  bundled: $REPO_DIR/$TARBALL ($(du -h "$TARBALL" | cut -f1))"

say "DONE"
echo "Fetch to your laptop:"
echo "  scp ubuntu@<instance-ip>:$REPO_DIR/$TARBALL ."
echo
echo "Before publishing, read docs/methods/projected_eto_dataset.md — the +5.5%"
echo "high bias, the daily-vs-hourly convention and the 95-station validation"
echo "limit must ship with the data."
echo
echo "STOP or TERMINATE the instance to stop billing."
