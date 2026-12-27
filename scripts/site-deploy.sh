#!/usr/bin/env bash
# site-deploy.sh — put the built pages of this repo on veraldar.org, check them live, and undo it if asked.
#
#   scripts/site-deploy.sh --dry-run     build, check the release, list what would change; touch nothing
#   scripts/site-deploy.sh               build → the release exists? → back up → copy → check live (undo by itself on a failed check)
#   scripts/site-deploy.sh --undo        put back the files of the last deploy, remove the pages it added
#   scripts/site-deploy.sh --list        the backups on the server
#
# The version on the pages is the newest release tag: refused otherwise. After a release, scripts/site-release.sh stamps it.
# It copies only the files this repo builds (FILES below). It never deletes anything else on the server:
# data/, aitrend.html and the rest stay as they are.
# Backups go to ~/site-backups/<stamp>/ on the server, outside the web root (never served).
#
#   --host H       ssh host (default veraldar)         --webroot DIR   (default /var/www/veraldar)
#   --url URL      the live address (default https://veraldar.org)
#   --no-release-check   tests only: refused for the real host
# Env: SITE_SSH_CONFIG=FILE   an ssh config for the host (tests).
#      SITE_RELEASES=URL      tests only (refused for the real host): where the release check looks, in
#                             place of https://github.com/veraldar/yggdrasil/releases
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
HOST=veraldar WEBROOT=/var/www/veraldar URL=https://veraldar.org MODE=deploy RELCHECK=1
while [ $# -gt 0 ]; do
  case $1 in
    --dry-run) MODE=dry ;; --undo) MODE=undo ;; --list) MODE=list ;;
    --host) HOST=$2; shift ;; --webroot) WEBROOT=$2; shift ;; --url) URL=${2%/}; shift ;;
    --no-release-check) RELCHECK=0 ;;
    -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 64 ;;
  esac; shift
done
say() { printf '%s\n' "$*"; }
die() { printf 'site-deploy: %s\n' "$*" >&2; exit 1; }
SSHO=(-o BatchMode=yes -o ConnectTimeout=10); [ -n "${SITE_SSH_CONFIG:-}" ] && SSHO+=(-F "$SITE_SSH_CONFIG")
on() { ssh "${SSHO[@]}" "$HOST" "$@"; }
[ $RELCHECK = 1 ] || [ "$HOST" != veraldar ] || die "--no-release-check is for test hosts only"
REL_BASE=https://github.com/veraldar/yggdrasil/releases
[ -z "${SITE_RELEASES:-}" ] || [ "$HOST" != veraldar ] || die "SITE_RELEASES is for test hosts only"

if [ $MODE = list ]; then on 'ls -1 ~/site-backups 2>/dev/null || echo "(none)"'; exit 0; fi

if [ $MODE = undo ]; then
  # the newest backup: its files go back; the pages that deploy added (new.txt) are removed
  on "set -e; b=\$(ls -1d ~/site-backups/*/ 2>/dev/null | tail -1); [ -n \"\$b\" ] || { echo 'no backup to put back'; exit 1; }
      cd '$WEBROOT'; tar -xpf \"\$b/old.tar\"
      while IFS= read -r f; do if [ -n \"\$f\" ] && [ -f \"\$f\" ]; then rm -- \"\$f\"; fi; done < \"\$b/new.txt\"
      mv \"\$b\" \"\${b%/}.undone\"; echo \"put back: \$(tar -tf \"\${b%/}.undone/old.tar\" | wc -l) files, removed \$(grep -c . \"\${b%/}.undone/new.txt\" || true) new\""
  exit 0
fi

# ── build, from committed sources only ─────────────────────────────────────
cd "$ROOT"
python3 -I brand/icons.py --check >/dev/null || die "the icons are not the mark in brand/MARK: run python3 -I brand/icons.py, build, commit"
[ -z "$(git status --porcelain -- src scripts brand films site.css site.js sw.js world-tree.html RELEASE "icon*" apple-touch-icon.png favicon.ico manifest.webmanifest)" ] || die "uncommitted changes in the sources: commit first"
python3 -I scripts/build.py >/dev/null
[ -z "$(git status --porcelain -- '*.html')" ] || die "the built pages differ from the committed ones: build, commit, then deploy"
V=$(cat RELEASE); REV=$(git rev-parse --short HEAD)
mapfile -t PAGES < <(cd src && ls -1 [!_]*.html)   # _*.html are shared blocks, not pages
mapfile -t FILMS < <(ls -1 films/*.mp4 films/*.webm films/*.jpg 2>/dev/null)
for v in $(grep -oh 'films/[a-z]*\.\(mp4\|webm\|jpg\)' index.html | sort -u); do
  [ -f "$v" ] || die "index.html shows $v, which is not in the repo: record the films first (tree-next sim/films/record.sh, then scripts/films-in.sh)"
done
ICONS=(icon.svg icon-maskable.svg icon-192.png icon-512.png icon-maskable-512.png apple-touch-icon.png favicon.ico manifest.webmanifest)
FILES=("${PAGES[@]}" world-tree.html site.css site.js sw.js "${ICONS[@]}" "${FILMS[@]}")

# ── the pages show the newest release, and its files exist ─────────────────
# The download line is releases/latest/…, so it cannot lag; the version shown is RELEASE, so it must be the newest tag.
mapfile -t ASSETS < <(grep -oh "https://github.com/veraldar/yggdrasil/releases/latest/download/[A-Za-z0-9._-]*" "${PAGES[@]}" | sort -u)
[ ${#ASSETS[@]} -gt 0 ] || die "no page links a file of the newest release"
grep -q "releases/tag/$V\"" start.html || die "start.html does not show $V: is RELEASE right?"
pinned=$(grep -oh 'releases/download/[A-Za-z0-9._/-]*' "${PAGES[@]}" | head -1 || true)
[ -z "$pinned" ] || die "a page names a fixed release ($pinned): link releases/latest/download/ instead"
if [ $RELCHECK = 1 ]; then
  NEWEST=$(curl -s -o /dev/null -w '%{redirect_url}' --max-time 20 "${SITE_RELEASES:-$REL_BASE}/latest" | sed -n 's#.*/releases/tag/##p' || true)
  [ -n "$NEWEST" ] || die "GitHub did not name the newest release: is one out? (nothing was changed)"
  [ "$V" = "$NEWEST" ] || die "the pages show $V, the newest release is $NEWEST: run scripts/site-release.sh (nothing was changed)"
  miss=0
  for a in "${ASSETS[@]}"; do
    c=$(curl -s -o /dev/null -w '%{http_code}' -IL --max-time 20 "${SITE_RELEASES:-$REL_BASE}${a#"$REL_BASE"}" || true)
    [ "$c" = 200 ] || { say "  missing  $a → $c"; miss=1; }
  done
  [ $miss = 0 ] || die "the $V release is not complete on GitHub: publish it first (nothing was changed)"
  say "release  $V is the newest: ${#ASSETS[@]} linked files, all there"
else
  say "release  check skipped (test host)"
fi

# ── what changes ───────────────────────────────────────────────────────────
mapfile -t LIVE < <(on "cd '$WEBROOT' && for f in ${FILES[*]}; do [ -f \"\$f\" ] && sha256sum \"\$f\"; done; true")
declare -A LSUM; for l in "${LIVE[@]}"; do LSUM[${l##* }]=${l%% *}; done
CHANGED=() NEW=()
for f in "${FILES[@]}"; do
  s=$(sha256sum "$f" | cut -d' ' -f1)
  if [ -z "${LSUM[$f]:-}" ]; then NEW+=("$f"); elif [ "${LSUM[$f]}" != "$s" ]; then CHANGED+=("$f"); fi
done
say "deploy   $REV ($V) to $HOST:$WEBROOT — ${#CHANGED[@]} changed: ${CHANGED[*]:-none} · ${#NEW[@]} new: ${NEW[*]:-none}"
[ $MODE = dry ] && { say "dry run: nothing touched"; exit 0; }
[ $(( ${#CHANGED[@]} + ${#NEW[@]} )) -gt 0 ] || { say "the server already has these files"; exit 0; }

# ── back up, then copy ─────────────────────────────────────────────────────
STAMP=$(date -u +%Y%m%dT%H%M%SZ)-$REV
on "set -e; b=~/site-backups/$STAMP; mkdir -p \"\$b\"; cd '$WEBROOT'
    tar -cpf \"\$b/old.tar\" ${CHANGED[*]:-} --files-from /dev/null
    printf '%s\n' ${NEW[*]:-} > \"\$b/new.txt\"; echo '$REV $V' > \"\$b/what.txt\""
say "backup   ~/site-backups/$STAMP on $HOST"
rsync -aR --chmod=F644,D755 -e "ssh ${SSHO[*]}" "${CHANGED[@]}" "${NEW[@]}" "$HOST:$WEBROOT/"
say "copied   $(( ${#CHANGED[@]} + ${#NEW[@]} )) files"

# ── check it live: every file byte for byte, the release lines, no old install lines ─
bad=0
for f in "${FILES[@]}"; do
  got=$(curl -fsS --max-time 20 "$URL/$f?deploy=$STAMP" | sha256sum | cut -d' ' -f1 || true)
  [ "$got" = "$(sha256sum "$f" | cut -d' ' -f1)" ] || { say "  differs  $URL/$f"; bad=1; }
done
n=$(curl -fsS --max-time 20 "$URL/start.html?deploy=$STAMP" | grep -c "releases/tag/$V\"" || true)
[ "${n:-0}" -ge 1 ] || { say "  start.html does not show $V"; bad=1; }
for f in "${PAGES[@]}"; do
  curl -fsS --max-time 20 "$URL/$f?deploy=$STAMP" | grep -qiE 'git clone|lab/yggdrasil|docker compose' \
    && { say "  $f still shows an old install line"; bad=1; }
done
if [ $bad = 1 ]; then
  say "check failed: putting the old files back"; "$0" --undo --host "$HOST" --webroot "$WEBROOT" --url "$URL"; exit 1
fi
say "live     $URL — ${#FILES[@]} files match, start.html shows $V. Undo: scripts/site-deploy.sh --undo"
