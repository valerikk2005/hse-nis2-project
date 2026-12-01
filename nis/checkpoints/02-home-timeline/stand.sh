#!/usr/bin/env bash
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
upstream=${1:?Usage: bash stand.sh /path/to/DeathStarBench/socialNetwork up|down|config|ps|logs}
action=${2:?Specify up, down, config, ps, or logs}

if [[ -n ${COMPOSE_BIN:-} ]]; then
  compose=("$COMPOSE_BIN")
else
  compose=(docker compose)
fi
compose+=(-p nis-kt2-home -f "$upstream/docker-compose.yml" -f "$here/compose.override.yml")

case "$action" in
  up)
    configured=$("${compose[@]}" config --services)
    services=()
    while IFS= read -r service; do
      if [[ -n $service && $service != media-frontend ]]; then
        services+=("$service")
      fi
    done <<< "$configured"
    if [[ ${#services[@]} == 0 ]]; then
      printf 'No DeathStarBench services found\n' >&2
      exit 1
    fi
    "${compose[@]}" up -d --wait --wait-timeout 120 "${services[@]}"
    ;;
  down|config|ps|logs)
    "${compose[@]}" "$action" "${@:3}"
    ;;
  *)
    printf 'Unknown action: %s\n' "$action" >&2
    exit 2
    ;;
esac
