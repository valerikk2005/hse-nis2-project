#!/usr/bin/env bash
# Fetches DeathStarBench at the commit pinned in the task card into third_party/DeathStarBench.
# Only socialNetwork/ and wrk2/ (with the luajit submodule) are checked out.
set -euo pipefail

DSB_REPO=${DSB_REPO:-https://github.com/delimitrou/DeathStarBench.git}
DSB_COMMIT=${DSB_COMMIT:-6ecb09706140f8730b5385c08f1386c654c3c526}

root=$(cd "$(dirname "$0")/.." && pwd)
dst="$root/third_party/DeathStarBench"

if [ -d "$dst/.git" ] && [ "$(git -C "$dst" rev-parse HEAD)" = "$DSB_COMMIT" ]; then
  echo "DeathStarBench already at $DSB_COMMIT"
  exit 0
fi

rm -rf "$dst"
mkdir -p "$dst"
git -C "$dst" init -q
git -C "$dst" remote add origin "$DSB_REPO"
git -C "$dst" sparse-checkout set --cone socialNetwork wrk2
git -C "$dst" fetch -q --depth 1 origin "$DSB_COMMIT"
git -C "$dst" checkout -q FETCH_HEAD
git -C "$dst" submodule update -q --init --depth 1 wrk2/deps/luajit
echo "DeathStarBench checked out at $(git -C "$dst" rev-parse HEAD)"
