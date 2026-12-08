#!/bin/sh
# Copies the SDKs into the bounty-integrate skill, which vendors them into other apps.
# Run after changing sdk/; CI fails if the copies are stale (scripts/sync-skill-assets.sh --check).
set -e
root=$(cd "$(dirname "$0")/.." && pwd)
dst="$root/skills/bounty-integrate/assets"
(cd "$root/sdk/js" && node scripts/build-global.js >/dev/null)
tmp=$(mktemp -d)
mkdir -p "$tmp/bounty_sdk"
cp "$root/sdk/js/src/bounty.js" "$root/sdk/js/src/bounty.d.ts" "$root/sdk/js/dist/bounty.global.js" "$tmp/"
cp "$root"/sdk/python/src/bounty_sdk/*.py "$tmp/bounty_sdk/"
if [ "$1" = "--check" ]; then
  diff -r "$tmp" "$dst" >/dev/null || { echo "skill assets are stale: run scripts/sync-skill-assets.sh"; exit 1; }
  echo "skill assets up to date"
else
  rm -rf "$dst" && mv "$tmp" "$dst" && echo "synced $dst"
fi
