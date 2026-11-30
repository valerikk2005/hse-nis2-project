#!/usr/bin/env bash
# Delays every packet that enters an application container: tc netem on the host side of the
# container's veth. A call between containers (RPC or DB) gets the delay once on the request and
# once on the response. Observability containers and the load generator are left alone.
#
#   scripts/netem.sh "delay 100us"                           fixed delay
#   scripts/netem.sh "delay 100us 100us distribution pareto" random delay with a heavy tail
#   scripts/netem.sh off
#
# The qdiscs live on the veth pairs, so recreating a container (scripts/reset_app.sh) drops them.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root/deploy"

spec=${1:?usage: netem.sh \"<netem parameters>\" | off}
observability="otel-collector jaeger cadvisor prometheus grafana loadgen"

# "<service> <ifindex of the host-side veth>" for every running app container.
pairs=$(for s in $(docker compose config --services); do
  [[ " $observability " == *" $s "* ]] && continue
  cid=$(docker compose ps -q "$s")
  if [[ -n $cid ]]; then
    echo "$s $(docker exec "$cid" cat /sys/class/net/eth0/iflink)"
  fi
done)

# tc runs in the Docker host's network namespace, from a privileged container of the loadgen image.
docker run --rm -i --privileged --net=host -e SPEC="$spec" -e PAIRS="$pairs" socialnet-loadgen:local \
  bash -s <<'EOF'
set -euo pipefail
while read -r svc idx; do
  dev=$(ip -o link | awk -F': ' -v i="$idx" '$1 == i { sub(/@.*/, "", $2); print $2 }')
  if [[ $SPEC == off ]]; then
    tc qdisc del dev "$dev" root 2>/dev/null || true
  else
    tc qdisc replace dev "$dev" root netem $SPEC
  fi
  printf '%-24s %-16s %s\n' "$svc" "$dev" "$(tc qdisc show dev "$dev" root | head -1)"
done <<< "$PAIRS"
EOF
