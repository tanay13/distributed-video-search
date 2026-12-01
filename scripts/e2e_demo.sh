#!/usr/bin/env bash
# End-to-end demo of the whole stack in containers: build, start, upload, wait for indexing, search.
#
#   scripts/e2e_demo.sh                       # generates a 40 s test video (needs ffmpeg on the host)
#   scripts/e2e_demo.sh lecture.mp4 "where does he explain big O notation"
#   WORKERS=2 scripts/e2e_demo.sh             # two worker containers share the segments
#
# Needs: docker, curl, python3 (for pretty-printing JSON). The first run downloads the models (~1 GB) into the
# model_cache volume, so it is slow; later runs reuse them.
set -euo pipefail
cd "$(dirname "$0")/.."

API="http://localhost:${API_PORT:-8000}"
VIDEO="${1:-}"
QUERY="${2:-a plain solid red screen}"
WORKERS="${WORKERS:-1}"

if [[ -z "$VIDEO" ]]; then
  VIDEO="$(mktemp -d)/demo_red_bars_mandelbrot.mp4"
  echo "== generating a 40 s test video: red, colour bars, then a mandelbrot zoom"
  ffmpeg -v error -y \
    -f lavfi -i "color=c=red:size=640x360:rate=25:duration=12" \
    -f lavfi -i "smptebars=size=640x360:rate=25:duration=14" \
    -f lavfi -i "mandelbrot=size=640x360:rate=25" \
    -f lavfi -i "sine=frequency=440:duration=40" \
    -filter_complex "[2:v]trim=duration=14,setpts=PTS-STARTPTS[m];[0:v][1:v][m]concat=n=3:v=1:a=0[v]" \
    -map "[v]" -map 3:a -c:v libx264 -pix_fmt yuv420p -c:a aac -shortest "$VIDEO"
fi

echo "== docker compose up --build (workers: $WORKERS)"
docker compose up -d --build --scale "worker=$WORKERS"

echo "== waiting for the API to be ready"
for _ in $(seq 1 120); do
  curl -fsS "$API/health/ready" >/dev/null 2>&1 && break
  sleep 2
done
curl -fsS "$API/health/ready"; echo

echo "== POST /videos  ($VIDEO)"
RESP=$(curl -fsS -F "file=@$VIDEO" "$API/videos")
echo "$RESP"
VID=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["video_id"])' <<<"$RESP")

echo "== GET /videos/$VID/status  (polling until READY)"
START=$(date +%s)
while true; do
  ST=$(curl -fsS "$API/videos/$VID/status")
  STATUS=$(python3 -c '
import json, sys
d = json.load(sys.stdin); s = d["segments"]
print("%s %d/%d done, %d processing, %d failed" % (d["status"], s["done"], s["total"], s["processing"], s["failed"]))
' <<<"$ST")
  echo "  $(( $(date +%s) - START ))s  $STATUS"
  case "$STATUS" in READY*) break ;; FAILED*) echo "indexing FAILED"; exit 1 ;; esac
  sleep 3
done

echo "== POST /search  \"$QUERY\""
curl -fsS -X POST "$API/search" -H 'content-type: application/json' \
  -d "$(python3 -c 'import json,sys; print(json.dumps({"query": sys.argv[1], "top_k": 3}))' "$QUERY")" |
  python3 -c '
import json, sys
d = json.load(sys.stdin)
print("  cached: %s" % d["cached"])
for i, m in enumerate(d["results"], 1):
    print("  %d. %s  %.1fs -> %.1fs  score %.3f" % (i, m["filename"], m["start_sec"], m["end_sec"], m["score"]))
    print("     " + m["clip_url"])
'
echo "== done. Open a clip_url in a browser to play the moment. Stop everything with: docker compose down"
