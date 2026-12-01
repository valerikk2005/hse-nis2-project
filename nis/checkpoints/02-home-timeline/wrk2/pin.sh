#!/usr/bin/env bash
set -euo pipefail

project=nis-kt2-home
containers=$(docker ps --filter "label=com.docker.compose.project=$project" \
  --format '{{.ID}} {{.Label "com.docker.compose.service"}}')
app=()
jaeger=
while read -r id service; do
  if [[ $service == jaeger-agent ]]; then
    jaeger=$id
  elif [[ -n $id ]]; then
    app+=("$id")
  fi
done <<< "$containers"
[[ ${#app[@]} -gt 0 && -n $jaeger ]]
docker update --cpuset-cpus 0-1 "${app[@]}"
docker update --cpuset-cpus 2 "$jaeger"
docker inspect --format '{{.Name}} {{.HostConfig.CpusetCpus}}' "${app[@]}" "$jaeger"
