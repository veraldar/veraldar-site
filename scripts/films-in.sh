#!/usr/bin/env bash
# films-in.sh DIR — take the films of one recording run (tree-next sim/films/record.sh → DIR) into films/.
# Refuses a run whose checks did not pass. The posters are made small (720 wide): they load with the page.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
D=${1:?the folder of the recording run}
grep -q "^rig+cut exit 0" "$D/record.log" 2>/dev/null || { echo "that run did not pass (no exit 0 in $D/record.log)"; exit 1; }
mkdir -p "$ROOT/films"
for n in talk tree file; do
  for x in mp4 webm; do cp "$D/$n.$x" "$ROOT/films/$n.$x"; done
  ffmpeg -v error -y -i "$D/$n.jpg" -vf scale=720:-2 -q:v 5 "$ROOT/films/$n.jpg"
done
# the main film, when that run has one (tree-next sim/films/movie/make.sh RUN)
if [ -f "$D/movie/yggdrasil.mp4" ]; then
  for x in mp4 webm; do cp "$D/movie/yggdrasil.$x" "$ROOT/films/yggdrasil.$x"; done
  ffmpeg -v error -y -i "$D/movie/yggdrasil.jpg" -vf scale=720:-2 -q:v 5 "$ROOT/films/yggdrasil.jpg"
fi
ls -l "$ROOT/films" | awk 'NR>1 {print $5, $9}'
