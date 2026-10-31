#!/usr/bin/env bash
# Archive what an EC2 run produced that CANNOT be regenerated, before the
# instance is terminated.
#
# The distinction this script encodes is the whole point of it. Most of what a
# statewide box holds is large and reproducible -- ~132 GB of Cal-Adapt cells,
# 60 GB of Noah-MP basins, 393 MB of NOAA rasters. Re-downloading is slow and
# free. What is NOT reproducible:
#
#   * the RUN LOGS. They hold the only cold-fetch timings this project has --
#     Caltrans at 37 s/cell, the 11h51m statewide prefetch -- and every future
#     sizing decision rests on them. They cannot be re-measured without paying
#     for another cold run.
#   * the EPQS and NSHM POINT CACHES. Small, but each entry is a live query to
#     a federal service that rate-limits and times out; the EPQS fetch lost ~7%
#     of its points to timeouts before retry was added. Re-fetching costs time
#     and reintroduces that failure rate.
#   * the OFF-GRID CENSUS and prefetch status. They record what the prefetch
#     decided, not just what it fetched.
#
# Everything is compressed: run logs are ~29x, so 806 MB becomes 28 MB and the
# whole archive fits comfortably in a single scp.
#
# Usage, on the instance:
#
#     bash scripts/archive_before_teardown.sh
#
# then from your laptop:
#
#     scp -i ~/.ssh/<key>.pem ubuntu@<host>:'~/cal_resilience_archive_*.tar.gz' .
#
# VERIFY THE TRANSFER before terminating. The script prints a checksum for
# exactly that.

set -euo pipefail

REPO_DIR="${REPO_DIR:-$HOME/cal-resilience}"
OUT_DIR="${OUT_DIR:-$HOME}"
STAMP="$(date -u +%Y%m%d_%H%M%S)"
STAGE="$(mktemp -d -t cal_archive.XXXXXX)"
ARCHIVE="${OUT_DIR}/cal_resilience_archive_${STAMP}.tar.gz"

trap 'rm -rf "$STAGE"' EXIT

say() { printf '\n=== %s ===\n' "$1"; }

say "1. Run logs (compressing)"
mkdir -p "$STAGE/logs"
shopt -s nullglob
logs=("$HOME"/*.log "$REPO_DIR"/reports/*.log)
if [ ${#logs[@]} -eq 0 ]; then
  echo "  none found in $HOME or $REPO_DIR/reports"
else
  for f in "${logs[@]}"; do
    base="$(basename "$f")"
    raw_mb=$(du -m "$f" | cut -f1)
    gzip -6 -c "$f" > "$STAGE/logs/${base}.gz"
    gz_mb=$(du -m "$STAGE/logs/${base}.gz" | cut -f1)
    printf '  %-34s %5s MB -> %s MB\n' "$base" "$raw_mb" "$gz_mb"
  done
fi

say "2. Result bundles"
mkdir -p "$STAGE/results"
bundles=("$REPO_DIR"/*results*.tar.gz "$HOME"/*results*.tar.gz)
if [ ${#bundles[@]} -eq 0 ]; then
  echo "  none found"
else
  for f in "${bundles[@]}"; do
    cp "$f" "$STAGE/results/"
    printf '  %-46s %s MB\n' "$(basename "$f")" "$(du -m "$f" | cut -f1)"
  done
fi

say "3. Point caches and census (small, expensive to rebuild)"
mkdir -p "$STAGE/interim"
# Each of these is either a live-query cache or a record of a decision the
# prefetch made. None is derivable from the bulk caches left behind.
for rel in \
  "data/interim/off_grid_substitutes.yaml" \
  "data/interim/prefetch_status_statewide.json" \
  "data/interim/elevations/epqs_cache.json" \
  "data/interim/usgs_nshm/designmaps_cache.json" \
  "data/raw/manual_coordinates.yaml"
do
  src="$REPO_DIR/$rel"
  if [ -f "$src" ]; then
    mkdir -p "$STAGE/interim/$(dirname "$rel")"
    cp "$src" "$STAGE/interim/$rel"
    printf '  %-48s %s\n' "$rel" "$(du -h "$src" | cut -f1)"
  else
    printf '  %-48s MISSING\n' "$rel"
  fi
done

say "4. Run status: what the box actually did"
{
  echo "archived_at_utc: $STAMP"
  echo "instance_type:   $(curl -s --max-time 3 -H "X-aws-ec2-metadata-token: $(curl -sX PUT --max-time 3 'http://169.254.169.254/latest/api/token' -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' 2>/dev/null)" http://169.254.169.254/latest/meta-data/instance-type 2>/dev/null || echo unknown)"
  echo "repo_commit:     $(git -C "$REPO_DIR" log --oneline -1 2>/dev/null || echo unknown)"
  echo "disk:"
  df -h / | tail -1 | sed 's/^/  /'
  echo "cache_sizes:"
  du -sh "$REPO_DIR"/data/interim/* 2>/dev/null | sort -rh | head -12 | sed 's/^/  /'
} > "$STAGE/RUN_CONTEXT.txt"
sed 's/^/  /' "$STAGE/RUN_CONTEXT.txt"

say "5. Packing"
tar czf "$ARCHIVE" -C "$STAGE" .
SIZE_MB=$(du -m "$ARCHIVE" | cut -f1)
SUM=$(sha256sum "$ARCHIVE" | cut -d' ' -f1)

cat <<SUMMARY

=== ARCHIVE READY ===

  $ARCHIVE
  ${SIZE_MB} MB
  sha256 $SUM

Pull it, then VERIFY before terminating anything:

  scp -i ~/.ssh/<key>.pem ubuntu@<host>:$ARCHIVE .
  shasum -a 256 $(basename "$ARCHIVE")     # must match the sha256 above

DELIBERATELY NOT INCLUDED -- large and fully regenerable:
  data/interim/cal_adapt_cache     the LOCA2 cells (~132 GB statewide)
  data/interim/noah_mp_basins      Noah-MP runoff (~60 GB)
  data/interim/noaa_slr            NOAA connected-extent rasters (393 MB)
  data/interim/fema_nfhl           FEMA flood layer (2.6 GB)

Re-acquiring those is slow but deterministic. Note that a future statewide run
from an empty cache pays the full cold cost -- roughly 12 hours of prefetch --
against about 1h40m warm. If another run is likely soon, consider stopping the
instance rather than terminating it, or snapshot the volume.
SUMMARY
