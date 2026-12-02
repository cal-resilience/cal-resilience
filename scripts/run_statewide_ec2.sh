#!/usr/bin/env bash
# =============================================================================
# Full-state statewide assessment on EC2 (us-west-2).
#
# WHY EC2: the LOCA2/Noah-MP climate data lives in S3 us-west-2. From a laptop,
# cold-cell fetches are slow and the concurrent access pattern collapses (many
# parallel S3 reads from one home IP stall) — a full-state pre-warm is
# effectively impractical. On an instance IN us-west-2 the reads are adjacent to
# the bucket: no collapse, ~10-100x faster, reliable. This is the documented
# Path-2 workflow (docs/cloud_architecture.md).
#
# WHAT IT DOES (idempotent / resumable):
#   1. system deps + Miniforge + the cal-resilience conda env
#   2. clone the repo (or use $REPO_DIR if already present)
#   3. prefetch every offline cache in-region (Noah-MP, SABL, SGMA, i07, eAR,
#      and the Pattern-A Cal-Adapt cells) — the slow, one-time step
#   4. regenerate the statewide SPI portfolio (26k structures) from DGS SPI
#   5. run the default assessment (all material hazards, incl. water-supply)
#   6. package results (xlsx/csv/geojson) into reports/ for download
#
# COST/TIME: m6i.4xlarge (16 vCPU / 64 GB) @ ~$0.77/h on-demand + EBS gp3.
#   First prefetch ~10-20 h (Noah-MP ~59 GB + Cal-Adapt cells).
#   Assessment: a warm 5,506-facility run measured 4.4 s/facility SERIAL, i.e.
#   ~32 h for the 26,207-structure portfolio. WORKERS (#159) parallelises that
#   loop; at 14 the projection is ~2-3 h. PARALLELISM is a separate knob and
#   applies to the prefetch only. Budget ~$15-25 per on-demand rebuild (~$8 on
#   spot; this script is resumable, so spot interruption is cheap).
#
#   Run scripts/run_validation_ec2.sh FIRST. It exercises the same path on one
#   agency for under a dollar and reports the measured per-worker memory this
#   run's WORKERS/PARALLELISM should be sized against.
#
# PREREQUISITES (do these in the AWS console / CLI before running):
#   * Launch an m6i.4xlarge in us-west-2, Ubuntu 24.04 LTS. See "UBUNTU" below.
#   * Attach an EBS gp3 volume >= 450 GB. Measured footprint: Noah-MP ~59 GB +
#     ~111 GB of Cal-Adapt cells (1,514 distinct LOCA2 cells statewide at
#     ~75 MB each) + ~5 GB of overlays.
#
#     REVISED 2026-08-29: adding `hurs` for wildfire took the Cal-Adapt plan
#     from 21 specs per cell to 24, so that cache grows ~121 -> ~138 GB.
#     With Noah-MP (59 GB) and the overlays (~5 GB) the total is ~202 GB, so
#     a 200 GB volume is now BELOW the requirement rather than merely tight.
#
#     REVISED 2026-09-06: the Penman-Monteith drought companion needs rsds,
#     hursmin, hursmax and wspeed, taking the plan from 24 specs per cell to
#     42. Measured per-spec sizes (not a per-file average -- the six drought
#     specs span 30 to 85 years, so averaging is wrong by a factor of ~3):
#
#         rsds     76.1 kB/yr    18.4 MB/cell    ~27 GB statewide
#         hursmin  75.9 kB/yr    18.4 MB/cell    ~27 GB
#         hursmax  75.9 kB/yr    18.4 MB/cell    ~27 GB
#         wspeed   67.2 kB/yr    16.0 MB/cell    ~22 GB
#
#     That is ~103 GB on top, so the Cal-Adapt cache goes ~138 -> ~241 GB and
#     the total ~202 -> ~305 GB. Use 450 GB; 300 GB no longer fits.
#
#     Note the four are near-identical in size despite publishing 14, 13, 13
#     and 11 models. File size is NOT linear in member count -- do not scale
#     these figures by it.
#   * Security group: outbound HTTPS (443) open (default). No inbound needed
#     beyond your SSH.
#   * NO AWS credentials required — every source is anonymous/public S3 + ArcGIS.
#   * A GitHub login for `gh` (any account; see USAGE) is the only credential
#     the run needs. The repository itself is public; the login is for step 5a,
#     which downloads the pinned input-layer snapshots with
#     `gh release download`, and gh does not run unauthenticated.
#
# UBUNTU: use 24.04 LTS (Noble Numbat). All three current LTS releases work --
# every command here runs through `conda run` against a pinned python=3.12 env,
# so the system interpreter is never used -- but 24.04 is the lowest-risk pick
# on a metered instance:
#
#   22.04  system python 3.10.  Standard support ends April 2027. Oldest kernel.
#          Retired as the recommendation; it still works today.
#   24.04  system python 3.12 -- inside the project's own
#          requires-python = ">=3.12,<3.14" -- so even an accidental fallback to
#          the system interpreter succeeds. Supported to April 2029. RECOMMENDED.
#   26.04  system python 3.14, which is OUTSIDE that range, so a fallback fails
#          rather than degrades. Also swaps the default sudo for sudo-rs and apt
#          for 3.1, neither of which this script needs but both of which are new
#          defaults worth not discovering mid-run. Kernel 7.0 may help S3
#          throughput; worth revisiting once the statewide numbers are banked.
#
# USAGE (on the instance). Get the repo onto the box first, then run from
# inside it:
#
#   tmux new -s statewide               # this run is hours; do not lose it to SSH
#   sudo apt-get update -y && sudo apt-get install -y gh git
#   gh auth login                       # GitHub.com -> HTTPS -> web browser
#   gh repo clone cal-resilience/cal-resilience ~/cal-resilience
#   cd ~/cal-resilience
#   bash scripts/run_statewide_ec2.sh 2>&1 | tee run_statewide.log
#
# `gh auth login` is what step 5a needs; the clone and step 2's `git pull` work
# without it. On a box where the browser login is awkward, export GH_TOKEN
# instead (a fine-grained token with read-only access to public repositories
# is enough) — do NOT embed a token in the clone URL, which would persist it
# in .git/config.
#
# Step 2 reuses an existing $REPO_DIR/.git rather than re-cloning, and its pull
# is best-effort, so a pre-cloned repo is the supported path and not a
# workaround.
#
# Re-running is safe: prefetch --resume and the on-disk caches skip completed
# work, so a killed/spot-interrupted run picks up where it left off.
# =============================================================================
set -euo pipefail

# ---- knobs (override via env) ----------------------------------------------
REPO_URL="${REPO_URL:-https://github.com/cal-resilience/cal-resilience.git}"
REPO_DIR="${REPO_DIR:-$HOME/cal-resilience}"
ENV_NAME="${ENV_NAME:-cal-resilience}"
SCENARIO="${SCENARIO:-ssp3-7.0}"
PARALLELISM="${PARALLELISM:-4}"           # prefetch workers. 4, not 10 (#266): the per-worker
                                          # footprint scales with record length -- ~2.5 GB of
                                          # bare array on the 85-year SPEI specs, several times
                                          # that with xarray overhead -- and 10 OOM-killed a
                                          # 64 GB box mid-run. --resume makes restarts cheap.
DATADIR_GB_MIN=400   # measured statewide footprint is ~305 GB; leave headroom
WORKERS="${WORKERS:-10}"                  # assessment processes (#159); 1 = serial.
                                          # 10, not 14: measured peak is ~5 GB/worker, so
                                          # 64 GB fits 10 at 80% utilisation. 14 OOMs.
EPQS_CONCURRENCY="${EPQS_CONCURRENCY:-8}" # parallel USGS elevation requests (#226).
                                          # 3,639 distinct tidal-county coordinates at a
                                          # measured ~12 s mean latency: 8.2 h serial,
                                          # ~1 h at 8. Kept modest -- shared federal service.
STALL_TIMEOUT="${STALL_TIMEOUT:-3600}"    # abort a prefetch making no progress (#158);
                                          # must exceed CAL_ADAPT_FETCH_TIMEOUT (1800)
# A run never writes tracked config (#372). Rebuilt layers whose bytes differ
# from the hash recorded in config/sources.yaml (GeoParquet is not
# byte-reproducible across library versions) have the observed hash noted in
# data/interim/acquisition_hashes.json instead, so the checkout stays clean
# for the next run's guard and `git pull --ff-only`.
export CAL_RESILIENCE_READONLY_CONFIG=1
# Pinned input layers (#277). 1 (default): SABL, SGMA, i07, FEMA NFHL and CAL
# FIRE FHSZ come from the snapshots in config/input_layers.lock.yaml, never from
# the live services, and the run stops if they can't be installed. 0: re-fetch
# them live, as before -- for development runs only; a published run requires 1.
PIN_LAYERS="${PIN_LAYERS:-1}"
# Both of these used to be overridden here (600 / 16) and both were wrong:
#   * a 600 s fetch budget is BELOW the 900 s default the code now ships, and a
#     healthy cold ensemble fetch measured 365 s -- too little headroom.
#   * concurrency 16 is past the measured knee. zarr routes every read through
#     one global event loop per process, so 12 threads bought 5% over 4 while
#     tripling thread count and memory (#158).
# The in-code defaults are now the measured ones, so do not override them here.
# Set them in the environment only if you have measured something better.

say() { echo -e "\n=== [$(date '+%F %T')] $* ==="; }

# Instance metadata. Current AMIs enforce IMDSv2, which requires a session
# token -- the plain unauthenticated GET returns 401 and the run could not
# record what hardware produced its numbers. Falls back to IMDSv1 for older
# instances, and to "unknown" off-EC2.
_imds() {
  local path="$1" token
  token=$(curl -fsS --max-time 3 -X PUT "http://169.254.169.254/latest/api/token" \
    -H "X-aws-ec2-metadata-token-ttl-seconds: 300" 2>/dev/null || true)
  if [ -n "$token" ]; then
    curl -fsS --max-time 3 -H "X-aws-ec2-metadata-token: $token" \
      "http://169.254.169.254/latest/meta-data/$path" 2>/dev/null && return 0
  fi
  curl -fsS --max-time 3 "http://169.254.169.254/latest/meta-data/$path" 2>/dev/null && return 0
  echo "unknown"
}


# ---- 0. sanity: region + disk ----------------------------------------------
say "0. Environment check"
AZ=$(_imds placement/availability-zone)
case "$AZ" in
  us-west-2*) echo "region OK: $AZ (adjacent to the Cal-Adapt/LOCA2 S3 buckets)";;
  unknown)    echo "WARN: not on EC2 metadata (fine if you know you're in us-west-2)";;
  *)          echo "WARN: instance is in '$AZ', NOT us-west-2 — cross-region S3 will be slow/costly. Prefer us-west-2.";;
esac

# ---- 1. system deps + Miniforge --------------------------------------------
say "1. System deps + Miniforge"
sudo apt-get update -y && sudo apt-get install -y git curl bzip2 build-essential
# Test for the INSTALL, not for conda on PATH. Miniforge's `-b` install
# deliberately does not touch the shell profile, so on any re-run conda is
# absent from PATH while $HOME/miniforge3 already exists -- the old
# `command -v conda` guard then tried to reinstall and the installer aborted
# with "File or directory already exists", failing a resumable script on its
# second invocation.
if [ ! -x "$HOME/miniforge3/bin/conda" ]; then
  curl -fsSLO "https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-$(uname)-$(uname -m).sh"
  bash "Miniforge3-$(uname)-$(uname -m).sh" -b -p "$HOME/miniforge3"
  rm -f "Miniforge3-$(uname)-$(uname -m).sh"
else
  echo "Miniforge already installed at $HOME/miniforge3 — reusing it."
fi
# shellcheck disable=SC1091
source "$HOME/miniforge3/etc/profile.d/conda.sh"

# ---- 2. clone / update the repo --------------------------------------------
say "2. Repo"
if [ ! -d "$REPO_DIR/.git" ]; then
  # The public repository clones without credentials, so a failure here is the
  # network or a REPO_URL that needs a login (a private fork). git's own
  # message gives no hint what to do about either. Say it here.
  if ! git clone "$REPO_URL" "$REPO_DIR"; then
    echo
    echo "ERROR: could not clone $REPO_URL into $REPO_DIR."
    echo "Check outbound HTTPS (443) and the REPO_URL value. If REPO_URL is a"
    echo "private fork, log in first:"
    echo "    gh auth login   # GitHub.com -> HTTPS -> web browser, then re-run"
    echo "  or clone it yourself and re-run this script from inside the clone."
    exit 1
  fi
fi
cd "$REPO_DIR"
# Best-effort: a checkout that cannot pull (a detached HEAD, local commits, a
# private fork without a credential helper) is fine — the checkout on disk is
# what the run uses.
git pull --ff-only || echo "(pull skipped — using the checkout as-is)"
git log --oneline -1

# ---- 3. conda env ----------------------------------------------------------
say "3. conda env '$ENV_NAME'"
if ! conda env list | grep -q "^${ENV_NAME}\b"; then
  conda create -y -n "$ENV_NAME" python=3.12
fi
conda run -n "$ENV_NAME" python -m pip install -e ".[dev]" 2>&1 | tail -3
# --no-capture-output: without it `conda run` BUFFERS the child's stdout and
# stderr until the child exits. Bash's own `say` lines flush, Python's do not,
# so a multi-hour step writes NOTHING to the log until it finishes. A statewide
# run sat at 22 KB and a ten-hour-old timestamp while the prefetch was healthy
# and had fetched 66 GB -- indistinguishable, from the log alone, from a hang.
# The cost of that ambiguity is someone killing a working run.
RUN=(conda run --no-capture-output -n "$ENV_NAME")

# ---- 4. disk headroom check ------------------------------------------------
say "4. Disk headroom"
AVAIL_GB=$(df -BG --output=avail "$REPO_DIR" | tail -1 | tr -dc '0-9')

# What is already on disk counts TOWARD the footprint, not against it. The old
# check compared free space against the full ~300 GB and so demanded a 440 GB
# volume on a box already holding 134 GB of the very caches it was sizing for --
# it refused a run that needed ~80 GB more with 254 GB free. A guard that fires
# on a run that would have succeeded gets overridden, and then it protects
# nothing.
CACHED_GB=$(du -sBG \
    "$REPO_DIR/data/interim/cal_adapt_cache" \
    "$REPO_DIR/data/interim/noah_mp_basins" 2>/dev/null \
    | awk '{s+=$1} END{printf "%d", s+0}')
NEED_GB=$(( DATADIR_GB_MIN - ${CACHED_GB:-0} ))
# Floor: a fully-cached box still needs room for reports, the assessment's
# temporaries and a margin. Never conclude a run needs nothing.
[ "$NEED_GB" -lt 40 ] && NEED_GB=40

echo "available: ${AVAIL_GB} GB"
echo "already cached: ${CACHED_GB:-0} GB of the ~${DATADIR_GB_MIN} GB footprint"
echo "still needed: ${NEED_GB} GB"
[ "${AVAIL_GB:-0}" -ge "$NEED_GB" ] || {
  echo "ERROR: ${AVAIL_GB} GB free but ${NEED_GB} GB still needed."
  echo "       Grow the EBS volume, or free space, before starting a multi-hour run."
  exit 1
}

# ---- 5. prefetch every offline cache (the slow, one-time, RESUMABLE step) ---
if [ "$PIN_LAYERS" = "1" ]; then
  say "5a. Pinned input layers (SABL / SGMA / i07 / NFHL / FHSZ) from config/input_layers.lock.yaml"
  # No `|| true`: a run that cannot read its pinned vintages must not start
  # scoring on whatever happens to be in the cache (#277).
  "${RUN[@]}" python scripts/input_layers.py fetch || {
    echo "ERROR: the pinned input layers could not be installed (see above)."
    echo "  gh must be installed and logged in (gh auth login, or GH_TOKEN) to"
    echo "  download the snapshots."
    exit 1
  }
  "${RUN[@]}" python scripts/input_layers.py manifest --header
else
  say "5a. LIVE input layers (PIN_LAYERS=0, development only) — minutes each"
  # eAR is not fetched: it is a curation input, not a scoring one.
  "${RUN[@]}" python scripts/prefetch_swrcb_sabl.py || true
  "${RUN[@]}" python scripts/prefetch_dwr_sgma.py || true
  "${RUN[@]}" python scripts/prefetch_dwr_small_systems.py || true
fi

# FEMA NFHL flood-zone layer. NOT optional here: without it `flooding` is
# skipped by the offline-readiness guard (#216). It used to fall through to one
# live FEMA query PER FACILITY -- 26,207 of them statewide, against a federal
# service, inside the assessment. A portfolio run lost 142 of 420 flood
# assessments that way when FEMA reset connections, eight of which had scored
# high. The acquisition uses OBJECTID-batched retries for FEMA's documented
# pagination quirk; see docs/methods/fema_nfhl_acquisition.md.
[ "$PIN_LAYERS" = "1" ] || "${RUN[@]}" python scripts/acquire_data.py fema_nfhl || true
# CalFIRE FHSZ and CGS tsunami. Same story as the NFHL layer (#216): both are
# registered acquirable sources, neither runner built them, and the hazards were
# therefore skipped from every run -- silently, until the RUN SUMMARY started
# stating it. wildfire is a headline California hazard with a 642-line
# methodology memo and it had never actually run here.
[ "$PIN_LAYERS" = "1" ] || "${RUN[@]}" python scripts/acquire_data.py calfire_fhsz || true
"${RUN[@]}" python scripts/acquire_data.py cgs_tsunami || true
# California land mask -- clips the CalFIRE multi-ring exposure areas to land.
# Without it the ring area includes ocean, which inflates the denominator of
# every area_fraction and biases the multi-ring score LOW for coastal
# facilities. It degrades quietly (a warning per facility, a plausible number),
# so it must be acquired, not assumed.
"${RUN[@]}" python scripts/acquire_data.py ca_land_mask || {
  echo "  ca_land_mask unavailable -- coastal wildfire multi-ring scores will be"
  echo "  biased LOW (ring areas include ocean). Not fatal; note it in the run."
}


# NOAA ocean-connected inundation extent -- the sea_level_rise coastal gate
# (#226). ~393 MB across seven regions. Without it the hazard falls back to the
# county allowlist: correct, but it admits 3,639 statewide coordinates to the
# elevation lookup where the layer admits 203.
"${RUN[@]}" python scripts/acquire_data.py noaa_slr_connected || {
  echo "  NOAA connected-extent layer unavailable -- sea_level_rise will fall"
  echo "  back to the county allowlist and warm ~18x more elevation points."
}
if [ ! -f data/interim/fema_nfhl/nfhl_ca.geoparquet ]; then
  echo
  echo "WARNING: the FEMA NFHL layer did not build. flooding will be SKIPPED"
  echo "         for all 26,207 facilities and reported in skipped_hazards."
  echo "         That is the intended degradation -- it is stated, not silent --"
  echo "         but it means no flood assessment in this run. Re-run"
  echo "         'python scripts/acquire_data.py fema_nfhl' before relying on"
  echo "         the workbook's flooding column."
fi

say "5b. Noah-MP basin hydrology (~59 GB; the water-supply source) — hours, resumable"
# No --resume flag: the script skips cached files by default, so it is already
# resumable, and --overwrite is what forces a re-download. The previous form
# passed --resume and relied on a `||` fallback, which meant every run printed
# an argparse ERROR on a completely healthy path.
"${RUN[@]}" python scripts/prefetch_noah_mp_basins.py

# ---- 6. build the statewide SPI portfolio ----------------------------------
say "6. Statewide SPI portfolio (26k structures, from DGS SPI)"
# REUSE_PORTFOLIO=1 keeps the existing parquet instead of pulling SPI again, so
# a re-run that changes only methodology (e.g. a threshold recalibration)
# differs from its predecessor in that change alone, not in the building list.
# (The block below is not indented: its heredoc terminator must stay in column 0.)
if [ "${REUSE_PORTFOLIO:-0}" = "1" ] && [ -s "$REPO_DIR/data/interim/full_spi_statewide.parquet" ]; then
  echo "REUSE_PORTFOLIO=1: keeping the existing statewide portfolio (not re-pulling SPI)."
else
# File, not a stdin heredoc: `conda run` does not forward stdin, so the piped
# form was a silent no-op that only surfaced later as a missing-parquet error.
BUILD_PY="$(mktemp -t build_statewide.XXXXXX.py)"
cat > "$BUILD_PY" <<'PY'
import logging; logging.disable(logging.INFO)
from cal_resilience.portfolio.spi_loader import load_dgs_spi_portfolio
# refresh=True: always pull DGS live for a statewide run rather than trusting
# the 7-day cache TTL, so the run states exactly which SPI snapshot it used.
# The loader corrects dropped longitude signs and logs them (#353); the
# assessment skips anything left outside California.
p = load_dgs_spi_portfolio(agency=None, refresh=True)  # None = every structure
out = "data/interim/full_spi_statewide.parquet"
p.to_parquet(out)
print(f"wrote {len(p.facilities)} facilities -> {out}")
PY
"${RUN[@]}" python "$BUILD_PY"
rm -f "$BUILD_PY"
fi

[ -s "$REPO_DIR/data/interim/full_spi_statewide.parquet" ] || {
  echo "ERROR: the statewide portfolio was not written; cannot continue."; exit 1; }

# ---- 7. prefetch the Pattern-A Cal-Adapt cells for the portfolio ------------
# In-region this is fast and reliable (no home-network concurrency collapse).
# 'all' = the 4 Pattern-A ensemble hazards' variable union (tasmax/tasmin/pr/wspeed).
# NOTE (scope): wildfire_smoke (PM2.5/smoke var) and wildfire compound-triggering
# (hurs) are NOT in this set — they prefetch separately (tracked in v0.4 #152).
# Without them, wildfire scores via FHSZ only and wildfire_smoke is skipped.
say "7. Cal-Adapt Pattern-A prefetch (statewide cells) — the long pole, resumable"
"${RUN[@]}" python scripts/prefetch_cal_adapt.py \
  --portfolio data/interim/full_spi_statewide.parquet \
  --scope all --hazards all \
  --parallelism "$PARALLELISM" \
  --stall-timeout "$STALL_TIMEOUT" \
  --status-path data/interim/prefetch_status_statewide.json \
  --resume

# ---- 7b. EPQS elevation prefetch (#226) -------------------------------------
# sea_level_rise reads a ground elevation per facility from epqs.nationalmap.gov.
# Left to the assessment those go out one at a time -- 8.2 h of serial waiting
# statewide -- and the ~7% that time out lose sea_level_rise silently. This is
# the same "live dependency with no prefetch step" class as fema_nfhl above.
#
# Not fatal: a partial warm beats none, and unresolved points are named in the
# failures CSV rather than left to be inferred from a count.
say "7b. EPQS elevation prefetch (statewide tidal-county points)"
"${RUN[@]}" python scripts/prefetch_epqs.py \
  --portfolio data/interim/full_spi_statewide.parquet \
  --concurrency "$EPQS_CONCURRENCY" \
  --failures-csv reports/epqs_failures_statewide.csv || {
  echo "  EPQS prefetch returned non-zero — continuing; sea_level_rise will fall"
  echo "  back to live lookups for whatever is not cached."
}

# ---- 8. the assessment -----------------------------------------------------
say "8. Statewide default assessment (all material hazards, incl. water-supply)"
mkdir -p reports
"${RUN[@]}" python -m cal_resilience.cli assess \
  --portfolio data/interim/full_spi_statewide.parquet \
  --scenario "$SCENARIO" --no-geocode \
  --workers "$WORKERS" \
  -o reports/statewide_default_assessment.xlsx \
  --summary-csv reports/statewide_summary.csv \
  --water-supply-csv reports/statewide_water_supply.csv \
  --geojson reports/statewide.geojson \
  --indicators-csv reports/statewide_indicators.csv \
  --hazard-metrics-csv reports/statewide_hazard_metrics.csv \
  --log-level INFO

# ---- 9. package results ----------------------------------------------------
say "9. Package results"
STAMP=$(date '+%Y%m%d_%H%M%S')
TARBALL="statewide_results_${STAMP}.tar.gz"
# Which vintage of every pinned layer the run read (#277).
"${RUN[@]}" python scripts/input_layers.py manifest --out reports/input_layers_manifest.json || true
tar -czf "$TARBALL" -C reports \
  statewide_default_assessment.xlsx statewide_summary.csv \
  statewide_water_supply.csv statewide.geojson statewide_indicators.csv \
  statewide_hazard_metrics.csv input_layers_manifest.json
echo "Results bundled: $REPO_DIR/$TARBALL"
echo "Fetch to your laptop with, e.g.:"
echo "  scp ubuntu@<instance-ip>:$REPO_DIR/$TARBALL ."
echo
say "DONE. Remember to STOP or TERMINATE the instance to stop billing."
