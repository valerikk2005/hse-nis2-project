#!/usr/bin/env bash
# Prepares runtime/ (span file, nginx access log, snapshots) and sets the trace sampling ratio.
#
#   scripts/sampling.sh 0.2            write runtime/nginx-jaeger-config.json with ratio 0.2
#   scripts/sampling.sh 0.2 --restart  ... and restart nginx-thrift if it is running
#
# The decision is taken once per request at nginx (head sampling); the C++ services follow
# the sampled flag of their parent span, so this one ratio is the share of traced requests.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
ratio=${1:?usage: sampling.sh <ratio> [--restart]}
mkdir -p "$root/runtime/spans" "$root/runtime/nginx-log" "$root/runtime/snapshots"
chmod 777 "$root/runtime/spans" "$root/runtime/nginx-log"
python3 - "$root" "$ratio" <<'EOF'
import json, sys
root, ratio = sys.argv[1], float(sys.argv[2])
src = f"{root}/third_party/DeathStarBench/socialNetwork/nginx-web-server/jaeger-config.json"
cfg = json.load(open(src))
cfg["sampler"] = {"type": "probabilistic", "param": ratio}
json.dump(cfg, open(f"{root}/runtime/nginx-jaeger-config.json", "w"), indent=2)
EOF
if [[ ${2:-} == --restart ]] && [[ -n $(docker compose -f "$root/deploy/docker-compose.yml" ps -q nginx-thrift) ]]; then
  docker compose -f "$root/deploy/docker-compose.yml" restart nginx-thrift >/dev/null
fi
echo "sampling ratio $ratio"
