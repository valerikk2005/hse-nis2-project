#!/usr/bin/env bash
# Registers the users of a DSB social graph and their follow edges through nginx
# (DSB's scripts/init_social_graph.py, run inside the loadgen container).
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root/deploy"

graph=${1:-socfb-Reed98}
out=$(docker compose run --rm loadgen \
  python3 scripts/init_social_graph.py --graph="$graph" --ip nginx-thrift --port 8080 2>&1)

if grep -qE "^Failed" <<<"$out"; then
  grep -E "^(Succeeded|Failed)" <<<"$out" >&2
  echo "init_graph: some requests failed" >&2
  exit 1
fi
grep -E "^Succeeded" <<<"$out"
