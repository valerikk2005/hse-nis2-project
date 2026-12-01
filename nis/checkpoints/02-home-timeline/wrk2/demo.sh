#!/usr/bin/env bash
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
wrk=${1:?Specify the instrumented wrk2 executable}
out=${2:?Specify a new output directory}
python3 -B "$here/campaign.py" --wrk "$wrk" --out "$out" --rates 300 --seeds 101 \
  --warmup 30 --duration 60 --drain 15 --cpu 3 --observe-compose nis-kt2-home
python3 -B "$here/../trace.py" "$out/r300-s101" --rate 300 --full-window --sample-fraction 0.2
