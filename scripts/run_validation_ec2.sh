#!/usr/bin/env bash
# =============================================================================
# Single-agency validation run on EC2 (us-west-2) — the cheap rehearsal.
#
# WHY THIS EXISTS: the statewide runner commits to a 10-20 h prefetch before it
# tells you anything. This runs the identical code path against one agency for
# well under a dollar, and answers the three questions you would otherwise
# discover fifteen hours into an unattended run:
#
#   1. Does the cold-cell prefetch actually COMPLETE in-region? Every prior
#      attempt from a home network livelocked (#158). The EC2 path is documented
#      as the workaround but has never been proven.
#   2. What is the real in-region per-cell fetch time? Every wall-clock estimate
#      downstream is extrapolated from home-network numbers.
#   3. What is peak memory per worker? This decides whether PARALLELISM/WORKERS
#      of 14 fits in 64 GB, or whether the instance needs to be bigger.
#
#   Question 3 matters because the previously reported ~5.3 GB/worker was
#   measured DURING the #158 livelock and is not trustworthy. Post-fix runs look
#   dramatically lighter. This script measures it properly.
#
# SCOPE: pick with AGENCY. Two profiles are pre-sized from the real SPI
# portfolio; anything else falls back to conservative defaults.
#
#   AGENCY=DSH   (default)  680 facilities,   6 LOCA2 cells,  5 counties
#   AGENCY=CDCR           3,739 facilities,  38 LOCA2 cells, 20 counties
#
# Run DSH first — it is the cheapest thing that still exercises a cold prefetch,
# so it answers questions 1 and 2 for pennies. Then run CDCR if the memory
# number is going to drive an instance decision: DSH's 18 distinct points leave
# the workers with almost nothing to do once the #159 memo collapses the
# portfolio, so its assessment figures are startup-dominated and read low.
# CDCR's 38 cells over 20 counties give the pool real work and real Cal-Adapt
# arrays to hold.
#
# WHAT IT DOES NOT DO: skips the ~59 GB Noah-MP download by default, so
# water_supply_drought is cleanly SKIPPED by the offline-readiness guard rather
# than scored. That is deliberate — Noah-MP is a fixed statewide cost with
# nothing agency-specific to validate. Set WITH_WATER_SUPPLY=1 to include it,
# and expect hours instead of minutes.
#
# PREREQUISITES:
#   * m6i.4xlarge in us-west-2, Ubuntu 24.04 LTS  (same instance family as the
#     statewide run, so the memory number transfers). See "UBUNTU" below.
#   * EBS gp3 >= 40 GB. This run needs only a few GB, but use the real volume if
#     you intend to keep the caches for the statewide run afterwards.
#   * Outbound HTTPS. NO AWS credentials — every source is public/anonymous.
#   * GitHub access to this PRIVATE repo (see USAGE). This is the only
#     credential the run needs.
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
# USAGE (on the instance). The repository is PRIVATE, so there is no
# curl-the-raw-URL bootstrap — raw.githubusercontent.com 404s without
# credentials. Get the repo onto the box first, then run from inside it:
#
#   tmux new -s val                     # the run outlives an SSH drop
#   sudo apt-get update -y && sudo apt-get install -y gh git
#   gh auth login                       # GitHub.com -> HTTPS -> web browser
#   gh repo clone cal-resilience/cal-resilience ~/cal-resilience
#   cd ~/cal-resilience
#   bash scripts/run_validation_ec2.sh 2>&1 | tee validation.log
#
# `gh auth login` also installs git's credential helper, so step 2's `git pull`
# does not prompt. Without gh, clone over HTTPS and give a fine-grained PAT
# (Contents: Read) at the password prompt — do NOT embed the token in the URL,
# which would persist it in .git/config.
#
# Step 2 reuses an existing $REPO_DIR/.git rather than re-cloning, and its pull
# is best-effort, so a pre-cloned repo is the supported path and not a
# workaround.
#
#   AGENCY=CDCR bash scripts/run_validation_ec2.sh     # the sizing-grade rehearsal
#   WITH_WATER_SUPPLY=1 bash scripts/run_validation_ec2.sh
#   AGENCY=CDCR WORKERS=4 bash scripts/run_validation_ec2.sh   # env beats profile
#
# MEASURING A COLD CACHE (COLD=1). Re-timing a cold prefetch is the only way to
# check a fetch-path change, and the temptation is to delete the cache to get
# back to zero. Do not. The warm cache is ~114 GB statewide and CDCR's 38 cells
# alone cost 28h55m; deleting it to produce a number makes the number
# unrepeatable and puts the statewide run back a day and a half.
#
# COLD=1 instead points CAL_ADAPT_CACHE_DIR at a scratch tree and tags the
# status file and reports `_cold`, so the run genuinely starts from zero and the
# warm cache is never opened. Throw the scratch directory away afterwards.
#
#   COLD=1 AGENCY=CDCR bash scripts/run_validation_ec2.sh 2>&1 | tee cold_cdcr.log
#   rm -rf data/interim/cold_cache_cdcr        # when the number is banked
#
# CDCR cold is ~2.9 GB of scratch (38 of 1,514 cells), so disk is not the
# constraint. DISPATCH=spec is the default (#189); DISPATCH=cell reproduces the
# pre-#189 loop order, which is how to get a same-box A/B rather than comparing
# against the 28h55m figure from a different code revision.
#
#   # A user-supplied locations file instead of an SPI agency:
#   PORTFOLIO_FILE=/path/to/portfolio.xlsx bash scripts/run_validation_ec2.sh
#
# PORTFOLIO_FILE exercises code no agency rung reaches -- the
# .csv/.xlsx/.geojson locations loader, address geocoding, and county
# inference. SPI structures arrive pre-geocoded at confidence 1.0, so none of
# that has run here. It warns about facilities with no coordinates (dropped
# from the assessment) and no county (sea-level rise reports not_exposed
# regardless of elevation), both of which are silent on the SPI path.
#
# The scope label comes from the filename; the runner has no notion of whose
# portfolio it is. A named public-agency portfolio belongs on the AGENCY= path
# as an ordinary SPI agency, not here.
#
# GEOCODING: prefer to geocode LOCALLY and hand this a pre-geocoded .parquet.
# resolve_portfolio dispatches on suffix, so a .parquet loads via
# Portfolio.from_parquet and skips geocoding entirely. Nominatim is free but
# self-rate-limited to 1 req/s, and the addresses it misses need a Mapbox token
# -- neither of which belongs on a metered instance when the on-disk geocode
# cache lives on your laptop:
#
#   # locally
#   python -m cal_resilience.cli geocode --input portfolio.xlsx \
#     --output data/interim/my_portfolio.parquet \
#     --cache-path data/interim/geocode_cache.parquet --provider cascade
#   scp data/interim/my_portfolio.parquet <instance>:~/cal-resilience/data/interim/
#
# Passing a .csv/.xlsx/.geojson here does work, and will geocode on the
# instance -- export MAPBOX_TOKEN first if Nominatim cannot resolve everything.
#
# Both agencies write to their own portfolio, status file and report names, so
# running DSH then CDCR on one instance is safe and the second reuses whatever
# the first already cached.
# =============================================================================
set -euo pipefail

# ---- knobs (override via env) ----------------------------------------------
REPO_URL="${REPO_URL:-https://github.com/cal-resilience/cal-resilience.git}"
REPO_DIR="${REPO_DIR:-$HOME/cal-resilience}"
ENV_NAME="${ENV_NAME:-cal-resilience}"
AGENCY="${AGENCY:-DSH}"
SCENARIO="${SCENARIO:-ssp3-7.0}"
STALL_TIMEOUT="${STALL_TIMEOUT:-3600}"    # abort a prefetch making no progress (#158);
                                          # must exceed CAL_ADAPT_FETCH_TIMEOUT (1800)
WITH_WATER_SUPPLY="${WITH_WATER_SUPPLY:-0}"
DISPATCH="${DISPATCH:-spec}"              # prefetch loop order (#189): spec|cell
CELL_BATCH="${CELL_BATCH:-200}"           # cells per unit under DISPATCH=spec
EPQS_CONCURRENCY="${EPQS_CONCURRENCY:-8}" # parallel USGS elevation requests (#226).
                                          # Kept modest on purpose: epqs.nationalmap.gov
                                          # is a shared federal service, and 8 already
                                          # turns 8.2 h of serial lookups into ~1 h.
# COLD=1 measures a cold cache WITHOUT deleting the warm one. It redirects
# CAL_ADAPT_CACHE_DIR at a scratch tree and uses its own status file, so the
# run genuinely starts from zero while the real cache -- ~114 GB statewide,
# and 28h55m of wall-clock for CDCR's slice alone -- is untouched and still
# there when the measurement is over. Never wipe to measure.
COLD="${COLD:-0}"
COLD_CACHE_DIR="${COLD_CACHE_DIR:-data/interim/cold_cache_${SLUG:-run}}"
# Record whether the operator set these BEFORE the profile block fills them
# in, so the instance auto-cap below can leave an explicit choice alone.
PARALLELISM_EXPLICIT="${PARALLELISM:+set}"
WORKERS_EXPLICIT="${WORKERS:+set}"

# ---- agency profiles --------------------------------------------------------
# Sized from the real SPI portfolio, so a named agency needs no hand-tuning.
# Anything set in the environment still wins, and the counts are auto-capped to
# the instance below.
#
#   rung      facs   points  cells  new cells  cal-adapt  stresses first
#   ---------------------------------------------------------------------------
#   DSH        680       18      6          6     0.4 GB  memo extreme, 37.8 fac/pt
#   CDCR     3,739       61     38         38     2.9 GB  highest collapse ratio
#   CSU      1,634    1,045     47         47     3.5 GB  per-POINT overlay path
#   UC       4,389    1,293     66         65     5.0 GB  scale + point diversity
#   Parks    6,149      260    221        217    16.6 GB  geographic dispersion
#   Caltrans 3,656      868    481        449    36.1 GB  prefetch breadth + disk
#
# "new cells" is what a rung adds when the ladder is climbed in this order. The
# six agencies overlap in ZERO cells, so the ladder accumulates: 822 cells, 54%
# of the 1,514 statewide, ~62 GB. Climbing it is over half the statewide
# prefetch, delivered in increments that fail cheaply.
#
# The shapes matter more than the sizes. CDCR collapses 3,739 facilities onto 61
# points and exercises memoization (#159); CSU has 1,045 points for 1,634
# facilities and exercises the opposite path -- the per-point USGS/CGS lookups
# that memoization cannot help. Running both is not redundant.
#
# DATADIR_GB_MIN is the INCREMENTAL free space a rung needs plus margin, since
# the check measures space available at the time it runs, not total footprint.
#
# The per-worker memory floor is largely portfolio-INDEPENDENT: every worker
# loads its own copy of the FEMA NFHL (~401 MB) and CGS tsunami (~133 MB)
# geoparquets whatever the agency, and that floor is what constrains the pool.
case "$AGENCY" in
  DSH)      : "${PARALLELISM:=6}"  "${WORKERS:=8}"  "${DATADIR_GB_MIN:=15}" ;;
  CDCR)     : "${PARALLELISM:=10}" "${WORKERS:=12}" "${DATADIR_GB_MIN:=15}" ;;
  CSU)      : "${PARALLELISM:=10}" "${WORKERS:=12}" "${DATADIR_GB_MIN:=15}" ;;
  UC)       : "${PARALLELISM:=12}" "${WORKERS:=14}" "${DATADIR_GB_MIN:=20}" ;;
  Parks)    : "${PARALLELISM:=12}" "${WORKERS:=14}" "${DATADIR_GB_MIN:=30}" ;;
  Caltrans) : "${PARALLELISM:=14}" "${WORKERS:=14}" "${DATADIR_GB_MIN:=50}" ;;
  *)
    : "${PARALLELISM:=6}"  "${WORKERS:=8}"  "${DATADIR_GB_MIN:=60}"
    [ -n "${PORTFOLIO_FILE:-}" ] || echo "NOTE: no profile for agency '$AGENCY'; using conservative defaults."
    echo "      Check the reported cell count in step 6 before trusting the"
    echo "      disk headroom check — cells x ~75 MB is the Cal-Adapt cost."
    ;;
esac

# Cap the worker counts to the machine actually running this. The profiles above
# are written for the reference m6i.4xlarge (16 vCPU), but the ladder may be
# climbed on a smaller box -- and oversubscribing does not just waste time, it
# makes the timing and memory numbers meaningless. Leave one core for the parent
# process and the memory sampler. An explicit PARALLELISM/WORKERS in the
# environment is respected as-is: if you have measured something better, that
# beats a heuristic.
# MEASURED per-worker peak RSS, from the first complete DSH run on an
# m6i.xlarge: 4.88 GB during prefetch, 5.03 GB during assessment. Both phases
# load their own copy of the offline overlays (FEMA NFHL ~401 MB, CGS tsunami
# ~133 MB) plus the Cal-Adapt arrays in flight, and that floor is largely
# portfolio-independent.
#
# This is not a theoretical limit. That run put 3 workers x ~4.9 GB against
# 15 GB of RAM, the kernel OOM-killed the pool, and every cell came back
# BrokenProcessPool. Cores alone are the wrong cap: a 4-vCPU box has room for
# 3 workers by CPU and 2 by memory, and memory is what actually kills the run.
WORKER_PEAK_GB="${WORKER_PEAK_GB:-5}"

NPROC=$(nproc 2>/dev/null || echo 0)
MEM_GB=$(awk '/MemTotal/ {printf "%d", $2/1048576}' /proc/meminfo 2>/dev/null || echo 0)
CAP_CPU=$(( NPROC > 1 ? NPROC - 1 : 1 ))
# 80% of RAM, leaving headroom for the parent, the sampler and page cache.
CAP_MEM=$(( MEM_GB > 0 ? (MEM_GB * 8 / 10) / WORKER_PEAK_GB : 999 ))
[ "$CAP_MEM" -lt 1 ] && CAP_MEM=1
CAP=$(( CAP_CPU < CAP_MEM ? CAP_CPU : CAP_MEM ))
echo "instance caps: ${NPROC} vCPU -> ${CAP_CPU}; ${MEM_GB} GB / ${WORKER_PEAK_GB} GB per worker -> ${CAP_MEM}; using ${CAP}"

if [ -z "${PARALLELISM_EXPLICIT:-}" ] && [ "$PARALLELISM" -gt "$CAP" ]; then
  echo "NOTE: capping PARALLELISM $PARALLELISM -> $CAP."
  PARALLELISM=$CAP
fi
if [ -z "${WORKERS_EXPLICIT:-}" ] && [ "$WORKERS" -gt "$CAP" ]; then
  echo "NOTE: capping WORKERS $WORKERS -> $CAP."
  WORKERS=$CAP
fi
if [ "$CAP" = "$CAP_MEM" ] && [ "$CAP_MEM" -lt "$CAP_CPU" ]; then
  echo "      (memory-bound, not CPU-bound: ${MEM_GB} GB fits ${CAP_MEM} worker(s)"
  echo "       at the measured ${WORKER_PEAK_GB} GB each. More cores will not help.)"
fi

# PORTFOLIO_FILE runs a user-supplied locations file instead of an SPI agency.
# This exercises code no agency rung reaches: the .csv/.xlsx/.geojson locations
# loader, address geocoding, and county inference -- SPI structures arrive
# pre-geocoded at confidence 1.0, so none of that has ever run here.
#
# The scope label is derived from the FILENAME. Whatever portfolio you point it
# at is just an input file; the runner has no notion of whose it is, and no
# organisation-specific handling belongs here. A named public-agency portfolio
# should go through AGENCY= as an ordinary SPI agency instead.
PORTFOLIO_FILE="${PORTFOLIO_FILE:-}"
if [ -n "$PORTFOLIO_FILE" ]; then
  # Resolve to an absolute path BEFORE anything uses it. This guard runs in the
  # launch directory but the portfolio build below runs after `cd "$REPO_DIR"`,
  # so a relative path was being resolved against two different directories --
  # it could pass the check here and then not be found there, or the reverse.
  # A guard that tests a different thing than the code it protects is the #182
  # shape, and this one was one `cd` away from lying.
  case "$PORTFOLIO_FILE" in
    /*) ;;
    *)  PORTFOLIO_FILE="$(pwd)/$PORTFOLIO_FILE" ;;
  esac
  [ -f "$PORTFOLIO_FILE" ] || {
    echo "ERROR: PORTFOLIO_FILE '$PORTFOLIO_FILE' not found."
    echo "       Give an absolute path -- a relative one is resolved from the"
    echo "       directory you launched from, not from \$REPO_DIR."
    exit 1
  }
  echo "PORTFOLIO_FILE resolved to: $PORTFOLIO_FILE"
  SCOPE_LABEL="$(basename "$PORTFOLIO_FILE")"
  SLUG="file_$(echo "${SCOPE_LABEL%.*}" | tr '[:upper:] ' '[:lower:]_' | tr -cd 'a-z0-9_')"
else
  SCOPE_LABEL="$AGENCY"
  SLUG="$(echo "$AGENCY" | tr '[:upper:] ' '[:lower:]_' | tr -cd 'a-z0-9_')"
fi
PORTFOLIO="data/interim/validation_${SLUG}.parquet"

# COLD re-resolves the scratch path now that SLUG exists, and tags every
# artefact so a cold run cannot overwrite the warm run it is compared against.
if [ "$COLD" = "1" ]; then
  COLD_CACHE_DIR="${COLD_CACHE_DIR/cold_cache_run/cold_cache_${SLUG}}"
  export CAL_ADAPT_CACHE_DIR="$COLD_CACHE_DIR"
  STATUS_SLUG="${SLUG}_cold"
  REPORT_SLUG="${SLUG}_cold"
  # A second COLD run is not cold. Both the scratch cache and the _cold status
  # file survive the first one, so the prefetch reports "nothing to do", skips
  # every phase including off-grid resolution, and the run silently measures the
  # cache instead of the fetch. That happened: a rerun reported a 2-second
  # prefetch and looked like a pass.
  #
  # Refuse rather than clear. The flag's contract is "measure cold", and
  # quietly deleting a 19 GB tree someone may still want is worse than stopping.
  _COLD_STATUS="data/interim/prefetch_status_${STATUS_SLUG}.json"
  if [ "${COLD_RESET:-0}" = "1" ]; then
    echo "COLD_RESET=1: removing $COLD_CACHE_DIR and $_COLD_STATUS"
    rm -rf "$REPO_DIR/$COLD_CACHE_DIR" "$REPO_DIR/$_COLD_STATUS"
  elif [ -d "$REPO_DIR/$COLD_CACHE_DIR" ] || [ -f "$REPO_DIR/$_COLD_STATUS" ]; then
    echo "ERROR: COLD=1 but a previous cold run's state is still here:"
    [ -d "$REPO_DIR/$COLD_CACHE_DIR" ] && echo "         $COLD_CACHE_DIR ($(du -sh "$REPO_DIR/$COLD_CACHE_DIR" 2>/dev/null | cut -f1))"
    [ -f "$REPO_DIR/$_COLD_STATUS" ]   && echo "         $_COLD_STATUS"
    echo
    echo "       Re-running on top of it measures the CACHE, not the fetch, and"
    echo "       skips off-grid resolution entirely. Either:"
    echo "         COLD_RESET=1 ... bash scripts/run_validation_ec2.sh   # clear and go"
    echo "         COLD=0 ...                                            # warm run, on purpose"
    exit 1
  fi
else
  STATUS_SLUG="$SLUG"
  REPORT_SLUG="$SLUG"
fi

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


# ---- memory sampler ---------------------------------------------------------
# /usr/bin/time -v reports the peak of the largest single process, which is the
# wrong number here: what constrains the instance is the SUM across the worker
# pool at one instant. Sample the whole tree and keep the peak of the sum.
PEAK_FILE=$(mktemp)
start_mem_sampler() {
  echo 0 > "$PEAK_FILE"
  (
    while :; do
      total=$(ps -eo rss=,comm= | awk '/python/ {s+=$1} END {print s+0}')
      peak=$(cat "$PEAK_FILE" 2>/dev/null || echo 0)
      [ "$total" -gt "$peak" ] && echo "$total" > "$PEAK_FILE"
      sleep 2
    done
  ) &
  SAMPLER_PID=$!
}
stop_mem_sampler() {
  kill "${SAMPLER_PID:-}" 2>/dev/null || true
  wait "${SAMPLER_PID:-}" 2>/dev/null || true
  awk '{printf "%.2f", $1/1048576}' "$PEAK_FILE"
}

# ---- 0. sanity: region + disk ----------------------------------------------
say "0. Environment check"
AZ=$(_imds placement/availability-zone)
case "$AZ" in
  us-west-2*) echo "region OK: $AZ (adjacent to the Cal-Adapt/LOCA2 S3 buckets)";;
  unknown)    echo "WARN: no EC2 metadata (fine if you know you are in us-west-2)";;
  *)          echo "WARN: instance is in '$AZ', NOT us-west-2 — the whole point of this run is in-region timing, so the numbers will not transfer.";;
esac
INSTANCE_TYPE=$(_imds instance-type)
TOTAL_MEM_GB=$(awk '/MemTotal/ {printf "%.0f", $2/1048576}' /proc/meminfo 2>/dev/null || echo "?")
OS_PRETTY=$(. /etc/os-release 2>/dev/null && echo "$PRETTY_NAME" || echo "unknown")
OS_VER=$(. /etc/os-release 2>/dev/null && echo "$VERSION_ID" || echo "")
echo "instance: $INSTANCE_TYPE   vCPU: $(nproc 2>/dev/null || echo '?')   RAM: ${TOTAL_MEM_GB} GB"
echo "os:       $OS_PRETTY   kernel: $(uname -r 2>/dev/null || echo '?')"
# Sanity-check the hardware against the worker counts this profile asks for.
# Getting these numbers on an undersized box is the failure mode worth catching
# loudly: the prefetch/timing answers still hold, but the per-worker memory
# figure -- the whole reason for measuring -- will not transfer to the larger
# statewide instance.
NPROC=$(nproc 2>/dev/null || echo 0)
MAX_REQ=$(( PARALLELISM > WORKERS ? PARALLELISM : WORKERS ))
if [ "$NPROC" -gt 0 ] && [ "$MAX_REQ" -gt "$NPROC" ]; then
  echo "WARN: this profile asks for up to $MAX_REQ workers but the instance has"
  echo "      $NPROC vCPU. The run will oversubscribe and the timing/memory"
  echo "      numbers will not transfer to a larger box. The reference instance"
  echo "      is m6i.4xlarge (16 vCPU / 64 GB). Override with PARALLELISM/WORKERS"
  echo "      to measure this box honestly, or relaunch on the reference size."
fi

case "$OS_VER" in
  24.04) ;;                                  # the recommended baseline
  22.04) echo "NOTE: 22.04 standard support ends April 2027; 24.04 LTS is the current recommendation.";;
  26.04) echo "NOTE: 26.04 ships python 3.14 (outside the project's >=3.12,<3.14) and sudo-rs."
         echo "      Harmless here — everything runs via 'conda run' on a pinned 3.12 env — but"
         echo "      report the OS line above with your results so the numbers stay comparable.";;
  *)     echo "NOTE: untested OS for this script; 24.04 LTS is the recommended baseline.";;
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
  # The repo is private, so an unauthenticated clone fails with a bare
  # "Authentication failed" that gives no hint what to do about it. Say it here.
  if ! git clone "$REPO_URL" "$REPO_DIR"; then
    echo
    echo "ERROR: could not clone $REPO_URL into $REPO_DIR."
    echo "The repository is PRIVATE, so the clone needs credentials. Either:"
    echo "    gh auth login   # GitHub.com -> HTTPS -> web browser, then re-run"
    echo "  or clone it yourself first (a fine-grained PAT with Contents: Read"
    echo "  at the password prompt) and re-run this script from inside it."
    exit 1
  fi
fi
cd "$REPO_DIR"
# Best-effort: a pre-cloned repo without a credential helper cannot pull, which
# is fine — the checkout on disk is what the run uses.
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

# ---- 4. disk headroom ------------------------------------------------------
say "4. Disk headroom"
AVAIL_GB=$(df -BG --output=avail "$REPO_DIR" | tail -1 | tr -dc '0-9')
echo "available: ${AVAIL_GB} GB (need >= ${DATADIR_GB_MIN} GB)"
[ "${AVAIL_GB:-0}" -ge "$DATADIR_GB_MIN" ] || { echo "ERROR: attach a larger EBS volume (>= ${DATADIR_GB_MIN} GB)"; exit 1; }

# ---- 5. offline layer caches ------------------------------------------------
say "5. Offline layer caches (SABL / SGMA / i07 / eAR) — minutes each"
"${RUN[@]}" python scripts/prefetch_swrcb_sabl.py || true
"${RUN[@]}" python scripts/prefetch_dwr_sgma.py || true
"${RUN[@]}" python scripts/prefetch_dwr_small_systems.py || true
"${RUN[@]}" python scripts/prefetch_swrcb_ear.py || true

# FEMA NFHL flood-zone layer. Without it `flooding` is skipped by the
# offline-readiness guard (#216) -- it used to fall through to one live FEMA
# query per facility, which cost 142 of 420 flood assessments on a run where
# the service reset connections. The acquisition uses OBJECTID-batched retries
# for FEMA's documented pagination quirk; see docs/methods/fema_nfhl_acquisition.md.
"${RUN[@]}" python scripts/acquire_data.py fema_nfhl || true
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
# county allowlist, which is correct but coarse: it admits 3,639 statewide
# coordinates to the elevation lookup where the layer admits 203.
"${RUN[@]}" python scripts/acquire_data.py noaa_slr_connected || {
  echo "  NOAA connected-extent layer unavailable -- sea_level_rise will fall"
  echo "  back to the county allowlist and warm ~18x more elevation points."
}
# CalFIRE FHSZ and CGS tsunami. Same story as the NFHL layer (#216): both are
# registered acquirable sources, neither runner built them, and the hazards were
# therefore skipped from every run -- silently, until the RUN SUMMARY started
# stating it. wildfire is a headline California hazard with a 642-line
# methodology memo and it had never actually run here.
"${RUN[@]}" python scripts/acquire_data.py calfire_fhsz || true
"${RUN[@]}" python scripts/acquire_data.py cgs_tsunami || true

if [ "$WITH_WATER_SUPPLY" = "1" ]; then
  say "5b. Noah-MP basin hydrology (~59 GB) — hours, resumable"
  # No --resume flag: the script skips cached files by default, so it is
  # already resumable; --overwrite is what forces a re-download. Passing
  # --resume made argparse exit non-zero, and with `set -e` active and no
  # guard here, WITH_WATER_SUPPLY=1 aborted the ENTIRE run at this line --
  # before the portfolio, the prefetch or the assessment. The statewide
  # runner had a `||` fallback that hid the same mistake; this one did not.
  "${RUN[@]}" python scripts/prefetch_noah_mp_basins.py || {
    echo
    echo "ERROR: the Noah-MP download failed. water_supply_drought needs it, so"
    echo "       it will be reported in skipped_hazards rather than scored."
    echo "       The rest of the run continues; re-run this step to include it."
  }
else
  echo
  echo "SKIPPING Noah-MP (~59 GB). water_supply_drought will be reported in"
  echo "skipped_hazards by the offline-readiness guard, which is expected here."
  echo "Set WITH_WATER_SUPPLY=1 to include it."
fi

# ---- 6. build the agency portfolio -----------------------------------------
if [ -n "$PORTFOLIO_FILE" ]; then
  say "6. Portfolio from file '$SCOPE_LABEL'"
else
  say "6. SPI portfolio for agency '$AGENCY'"
fi
# Write the helper to a FILE rather than piping a heredoc into `python -`.
# `conda run` does not forward stdin, so the piped form read an empty program,
# printed nothing, and exited 0 -- a silent no-op that only surfaced two steps
# later as "validation_dsh.parquet not found" from the prefetch.
BUILD_PY="$(mktemp -t build_portfolio.XXXXXX.py)"
cat > "$BUILD_PY" <<'PY'
import logging, os
logging.disable(logging.INFO)
from cal_resilience.portfolio.resolve import resolve_portfolio
from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

out = os.environ["PORTFOLIO"]
src = os.environ.get("PORTFOLIO_FILE") or ""
if src:
    # The resolver dispatches on suffix: .csv/.xlsx/.geojson through the
    # user-locations loader (which geocodes address-only rows), anything else
    # through Portfolio.from_parquet.
    p = resolve_portfolio(src)
    label = f"file={src}"
else:
    p = resolve_portfolio("spi", agency=os.environ["AGENCY"])
    label = f"agency={os.environ['AGENCY']}"

geo = [f for f in p.facilities if f.has_coordinates]
cells = {snap_to_loca2_cell(float(f.latitude), float(f.longitude)) for f in geo}
pts = {(round(float(f.latitude), 5), round(float(f.longitude), 5)) for f in geo}
p.to_parquet(out)
print(f"{label}  facilities={len(p.facilities)}  geocoded={len(geo)}")
print(f"distinct points={len(pts)} (overlay lookups after the #159 memo)")
print(f"distinct LOCA2 cells={len(cells)} (Cal-Adapt fetches, ~75 MB each)")
print(f"wrote -> {out}")

ungeocoded = len(p.facilities) - len(geo)
if ungeocoded:
    # Worth surfacing loudly for a user file: an ungeocoded facility is dropped
    # from the assessment entirely, and county-gated hazards (sea-level rise)
    # report not_exposed when county is blank.
    print(f"WARNING: {ungeocoded} facility(ies) have no coordinates and will be skipped")
no_county = sum(1 for f in p.facilities if not getattr(f, "county", ""))
if no_county:
    print(f"WARNING: {no_county} facility(ies) have no county; sea-level rise will")
    print("         report not_exposed for them regardless of elevation")
PY
AGENCY="$AGENCY" PORTFOLIO="$PORTFOLIO" PORTFOLIO_FILE="$PORTFOLIO_FILE" \
  "${RUN[@]}" python "$BUILD_PY"
rm -f "$BUILD_PY"

# Fail HERE if the portfolio did not land, not two steps downstream.
[ -s "$REPO_DIR/$PORTFOLIO" ] || { echo "ERROR: $PORTFOLIO was not written; cannot continue."; exit 1; }

# ---- 7. Cal-Adapt prefetch (THE question this run exists to answer) ---------
say "7. Cal-Adapt Pattern-A prefetch — the step that livelocked off-region (#158)"
start_mem_sampler
T0=$(date +%s)
set +e
"${RUN[@]}" python scripts/prefetch_cal_adapt.py \
  --portfolio "$PORTFOLIO" \
  --scope all --hazards all \
  --parallelism "$PARALLELISM" \
  --dispatch "$DISPATCH" \
  --cell-batch "$CELL_BATCH" \
  --stall-timeout "$STALL_TIMEOUT" \
  --status-path "data/interim/prefetch_status_${STATUS_SLUG}.json" \
  --resume
PREFETCH_RC=$?
set -e
PREFETCH_S=$(( $(date +%s) - T0 ))
PREFETCH_PEAK_GB=$(stop_mem_sampler)
if [ "$PREFETCH_RC" -ne 0 ]; then
  echo
  echo "PREFETCH FAILED (rc=$PREFETCH_RC). If this was a stall (#158), the pool was"
  echo "killed deliberately. STOP HERE and report before running the statewide job —"
  echo "that is exactly the failure this rehearsal is meant to catch."
  exit "$PREFETCH_RC"
fi

# ---- 7b. EPQS elevation prefetch (#226) -------------------------------------
# sea_level_rise reads a ground elevation per facility from a live USGS service.
# Left to the assessment these are issued one at a time: ~2,470 uncached
# statewide points at a measured ~12 s mean latency is 8.2 h of serial waiting,
# and the ~7% that time out lose sea_level_rise silently. Concurrent and up
# front, it is about an hour.
#
# Deliberately not fatal. A partial warm is a real improvement over none, and
# the unresolved points are named in the failures CSV rather than inferred.
say "7b. EPQS elevation prefetch — removes the serial live lookups (#226)"
T0=$(date +%s)
set +e
"${RUN[@]}" python scripts/prefetch_epqs.py \
  --portfolio "$PORTFOLIO" \
  --concurrency "$EPQS_CONCURRENCY" \
  --failures-csv "reports/epqs_failures_${REPORT_SLUG}.csv"
EPQS_RC=$?
set -e
EPQS_S=$(( $(date +%s) - T0 ))
if [ "$EPQS_RC" -ne 0 ]; then
  echo "  EPQS prefetch returned rc=$EPQS_RC — continuing; sea_level_rise will"
  echo "  fall back to live lookups for whatever is not cached."
fi

# ---- 8. the assessment ------------------------------------------------------
say "8. Assessment (all material hazards) with --workers $WORKERS"
mkdir -p reports
start_mem_sampler
T0=$(date +%s)
"${RUN[@]}" python -m cal_resilience.cli assess \
  --portfolio "$PORTFOLIO" \
  --scenario "$SCENARIO" --no-geocode \
  --workers "$WORKERS" \
  -o "reports/validation_${REPORT_SLUG}.xlsx" \
  --summary-csv "reports/validation_${REPORT_SLUG}_summary.csv" \
  --geojson "reports/validation_${REPORT_SLUG}.geojson" \
  --off-grid-csv "reports/validation_${REPORT_SLUG}_off_grid.csv" \
  --indicators-csv "reports/validation_${REPORT_SLUG}_indicators.csv" \
  --log-level INFO
ASSESS_S=$(( $(date +%s) - T0 ))
ASSESS_PEAK_GB=$(stop_mem_sampler)

# ---- 9. the numbers the statewide run needs --------------------------------
say "9. VALIDATION SUMMARY"
CELLS=$("${RUN[@]}" python -c "
import pandas as pd, sys
sys.path.insert(0, '.')
from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell
d = pd.read_parquet('$PORTFOLIO').dropna(subset=['latitude','longitude'])
print(len({snap_to_loca2_cell(float(a), float(b)) for a, b in zip(d.latitude, d.longitude)}))
" 2>/dev/null | tail -1)
NFAC=$("${RUN[@]}" python -c "import pandas as pd; print(len(pd.read_parquet('$PORTFOLIO')))" 2>/dev/null | tail -1)
CACHE_GB=$(du -sm "${CAL_ADAPT_CACHE_DIR:-data/interim/cal_adapt_cache}" 2>/dev/null | awk '{printf "%.2f", $1/1024}')

cat <<SUMMARY

  scope .................... $SCOPE_LABEL  ($NFAC facilities, $CELLS LOCA2 cells)
  instance ................. $INSTANCE_TYPE, ${TOTAL_MEM_GB} GB RAM

  PREFETCH   parallelism=$PARALLELISM  dispatch=$DISPATCH  cache=$([ "$COLD" = "1" ] && echo "COLD (scratch)" || echo "warm/resumed")
    wall-clock ............. ${PREFETCH_S}s  ($(awk -v s="$PREFETCH_S" 'BEGIN{printf "%.1f", s/3600}') h)
    per LOCA2 cell ......... $(awk -v s="$PREFETCH_S" -v c="${CELLS:-1}" 'BEGIN{printf "%.0f", s/(c>0?c:1)}')s
    peak python RSS (sum) .. ${PREFETCH_PEAK_GB} GB
    per worker ............. $(awk -v g="$PREFETCH_PEAK_GB" -v p="$PARALLELISM" 'BEGIN{printf "%.2f", g/p}') GB
    cal_adapt cache size ... ${CACHE_GB} GB

  EPQS ELEVATION   concurrency=$EPQS_CONCURRENCY
    wall-clock ............. ${EPQS_S}s  ($(awk -v s="${EPQS_S:-0}" 'BEGIN{printf "%.2f", s/3600}') h)
    unresolved points ...... $(f="reports/epqs_failures_${REPORT_SLUG}.csv"; [ -f "$f" ] && echo "$(( $(wc -l < "$f") - 1 ))  (see $f)" || echo "0")

  ASSESSMENT   workers=$WORKERS
    wall-clock ............. ${ASSESS_S}s
    per facility ........... $(awk -v s="$ASSESS_S" -v n="${NFAC:-1}" 'BEGIN{printf "%.2f", s/(n>0?n:1)}')s
    peak python RSS (sum) .. ${ASSESS_PEAK_GB} GB
    per worker ............. $(awk -v g="$ASSESS_PEAK_GB" -v w="$WORKERS" 'BEGIN{printf "%.2f", g/w}') GB

  AGAINST THE KNOWN CDCR COLD BASELINE (cell-major, 38 cells, 4 vCPU):
    that run took 28h55m -- 104,100s, 2,739s per cell -- which is the only
    clean cold number the project has and the basis of the 2,305 worker-hour
    statewide projection. This run: $(awk -v s="$PREFETCH_S" -v c="${CELLS:-1}" 'BEGIN{printf "%.0f", s/(c>0?c:1)}')s per cell.
    speedup vs baseline .... $(awk -v s="$PREFETCH_S" -v c="${CELLS:-1}" 'BEGIN{p=s/(c>0?c:1); if(p>0) printf "%.1fx", 2739/p; else print "n/a"}')
    Comparable ONLY if this was a COLD run on the same instance size against
    the same 38 cells. A warm or resumed run measures the cache, not the fetch.

  SIZING THE STATEWIDE RUN (26,207 facilities / 1,514 LOCA2 cells):
    prefetch ~ $(
      if [ "$DISPATCH" = "spec" ]; then
        awk -v s="$PREFETCH_S" -v c="${CELLS:-1}" -v b="${CELL_BATCH:-200}" \
          'BEGIN{ hb=int((c+b-1)/b); if(hb<1)hb=1; sb=int((1514+b-1)/b);
                  printf "%.1f", s*(sb/hb)/3600 }'
      else
        awk -v s="$PREFETCH_S" -v c="${CELLS:-1}" 'BEGIN{printf "%.1f", (s/(c>0?c:1))*1514/3600}'
      fi
    ) h at this parallelism
    assess   ~ $(awk -v s="$ASSESS_S" -v c="${CELLS:-1}" 'BEGIN{printf "%.1f", (s/(c>0?c:1))*1514/3600}') h at this worker count
    cache    ~ $(awk -v g="$CACHE_GB" -v c="${CELLS:-1}" 'BEGIN{printf "%.0f", (g/(c>0?c:1))*1514}') GB of Cal-Adapt cells, plus ~59 GB Noah-MP

    NOTE ON THE PREFETCH FIGURE. Under dispatch=spec the prefetch does NOT
    scale per cell, so a per-cell extrapolation is a category error -- it is
    what this line used to do, and on CDCR it overstated statewide by ~5x.
    A unit opens each Zarr store once and reads the whole batch, and a
    200-point read costs barely more than a 5-point one (measured: 7.2s vs
    8.9s on one store). So the cost is per BATCH-PASS: this run did
    $(awk -v c="${CELLS:-1}" -v b="${CELL_BATCH:-200}" 'BEGIN{h=int((c+b-1)/b); print (h<1?1:h)}') batch-pass(es), statewide needs $(awk -v b="${CELL_BATCH:-200}" 'BEGIN{print int((1514+b-1)/b)}'), and the figure above scales by
    that ratio. It assumes a full 200-cell batch costs about what this run's
    ${CELLS} cells cost, which is the untested part -- verify peak RSS before
    trusting it at CELL_BATCH=200 (see the memory line below).

    The ASSESSMENT figure does still scale by cell, and is unaffected.

    Both scale by CELL, not by facility. The Pattern-A hazards dominate the
    assessment and are memoized per LOCA2 cell (#159), so a portfolio's
    facility count barely moves the wall-clock -- DSH's 680 facilities over 6
    cells cost about what 6 facilities in 6 cells would. Extrapolating the
    per-FACILITY figure to 26,207 overstates the statewide assessment by
    roughly the collapse ratio, which is 17x statewide and 113x for DSH.

    Max workers that fit in ${TOTAL_MEM_GB} GB at the measured per-worker figure:
      prefetch $(awk -v m="$TOTAL_MEM_GB" -v g="$PREFETCH_PEAK_GB" -v p="$PARALLELISM" 'BEGIN{pw=g/p; if(pw<=0){print "n/a"}else{printf "%d", (m*0.8)/pw}}')
      assess   $(awk -v m="$TOTAL_MEM_GB" -v g="$ASSESS_PEAK_GB" -v w="$WORKERS" 'BEGIN{pw=g/w; if(pw<=0){print "n/a"}else{printf "%d", (m*0.8)/pw}}')
      (80% of RAM, leaving headroom for the parent and page cache)

SUMMARY

echo "Artifacts: reports/validation_${SLUG}.{xlsx,geojson} + _summary.csv"
say "DONE. STOP or TERMINATE the instance to stop billing."
