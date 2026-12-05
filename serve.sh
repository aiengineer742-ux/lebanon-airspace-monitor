#!/usr/bin/env bash
# Serve the site on the OpenHands work host and keep the data fresh.
#
#   ./serve.sh            # port 12000 -> work-1 URL
#   ./serve.sh 12001      # port 12001 -> work-2 URL
#
# The refresh loop re-runs the collector every REFRESH_S seconds so the page
# always has a recent snapshot. Both processes die with the sandbox.
set -u

PORT="${1:-12000}"
REFRESH_S="${REFRESH_S:-120}"
ROOT="$(cd "$(dirname "$0")" && pwd)"

cd "$ROOT" || exit 1

# One immediate snapshot so the page is never empty on first load.
python3 tools/collector.py --out site/data || echo "[warn] initial collect failed; serving last snapshot"

# Background refresh loop.
(
  while true; do
    sleep "$REFRESH_S"
    python3 tools/collector.py --out site/data >>/tmp/collector.log 2>&1 \
      || echo "[warn] collect failed at $(date -u +%H:%M:%SZ)" >>/tmp/collector.log
  done
) &
LOOP_PID=$!

cleanup() {
  kill "$LOOP_PID" 2>/dev/null
  exit 0
}
trap cleanup INT TERM

echo "serving $ROOT/site on 0.0.0.0:$PORT (refresh every ${REFRESH_S}s)"
exec python3 -m http.server "$PORT" --bind 0.0.0.0 --directory site
