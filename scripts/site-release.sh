#!/usr/bin/env bash
# site-release.sh — veraldar.org shows the newest release: read its tag from GitHub, stamp it, deploy.
# tree-next's scripts/publish.sh runs this after a release is out; running it again changes nothing.
#
#   scripts/site-release.sh             newest tag → RELEASE → build → commit → push main → site-deploy.sh
#   scripts/site-release.sh --dry-run   show the tag and what would change; no commit, no push, no deploy
#
# It works on origin/main in a checkout of its own, so whatever is open in this folder is left alone.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd); DRY=0
case ${1:-} in '') ;; --dry-run) DRY=1 ;; -h|--help) sed -n '2,9p' "$0"; exit 0 ;; *) echo "unknown option: $1" >&2; exit 64 ;; esac
die() { printf 'site-release: %s\n' "$*" >&2; exit 1; }
TAG=$(curl -s -o /dev/null -w '%{redirect_url}' --max-time 20 https://github.com/veraldar/yggdrasil/releases/latest | sed -n 's#.*/releases/tag/##p')
[[ $TAG =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "GitHub did not name the newest release (got: ${TAG:-nothing})"
git -C "$ROOT" fetch -q origin main
T=$(mktemp -d "${TMPDIR:-/tmp}/site-release.XXXXXX")
trap 'git -C "$ROOT" worktree remove --force "$T/site" >/dev/null 2>&1 || true; rmdir "$T" 2>/dev/null || true' EXIT
git -C "$ROOT" worktree add -q --detach "$T/site" origin/main
cd "$T/site"
echo "site     shows $(cat RELEASE) · newest release $TAG"
echo "$TAG" > RELEASE
python3 -I scripts/build.py >/dev/null
if [ $DRY = 1 ]; then git --no-pager diff --stat; echo "dry run: nothing committed or deployed"; exit 0; fi
if ! git diff --quiet; then
  git commit -qam "site: $TAG is the newest release"
  git push -q origin HEAD:main || die "main moved while stamping: run it again"
fi
scripts/site-deploy.sh
