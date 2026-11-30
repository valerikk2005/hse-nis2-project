#!/usr/bin/env bash
# Recreates the application tier with empty databases and loads the social graph again,
# so that every series starts from the same state. The observability stack is kept.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root/deploy"

graph=${GRAPH:-socfb-Reed98}
observability="otel-collector jaeger cadvisor prometheus grafana loadgen"

app=()
for s in $(docker compose config --services); do
  [[ " $observability " == *" $s "* ]] || app+=("$s")
done

docker compose --progress quiet rm -sfv "${app[@]}" >/dev/null
docker compose --progress quiet up -d --wait "${app[@]}"
# The C++ services retry their DB connections on their own; give them a moment.
sleep 5
"$root/scripts/init_graph.sh" "$graph"
