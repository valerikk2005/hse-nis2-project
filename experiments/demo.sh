#!/usr/bin/env bash
# End-to-end demo of one reproducible scenario (checkpoint 2), ~4 min on the 8-vCPU VM:
#   1. restore the prefilled database (962 users, 37 624 follows, 10 text posts per user);
#   2. content check: a new post appears in the author's timeline and a follower's home
#      timeline, and nowhere else;
#   3. one measured run: 300 req/s of text posts, 30 s warm-up, 60 s window;
#   4. processing: requests scheduled / sent / done, successful rate, errors, latency,
#      the path of one request across the services and the queue per service.
# Assumes `make up`, `make init`, the prefill and `scripts/state.sh save prefill10` were done once
# (experiments/pilot.sh does that).
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
out=results/demo/r00300-s101
rm -rf results/demo; mkdir -p results/demo

echo "== 1. restore the prefilled database"
scripts/state.sh restore prefill10
scripts/state.sh counts

echo "== 2. content check"
docker compose -f deploy/docker-compose.yml run --rm -T loadgen python3 /loadgen/check_feeds.py --seed 42 \
  | tee results/demo/check_feeds.log

echo "== 3. measured run: 300 req/s"
python3 experiments/run.py --out $out --rate 300 --seed 101 --warmup 30 --window 60 --drain 15 --sampling 0.2

echo "== 4. processing"
python3 analysis/report.py process $out
python3 - "$out" <<'EOF'
import json, sys
s = json.load(open(f"{sys.argv[1]}/processed/summary.json"))
print(f"window {s['window_s']:.0f} s: scheduled {s['scheduled']}, ok {s['ok']}, non-2xx {s['non2xx']}, "
      f"unfinished {s['unfinished']}; successful rate {s['ok_rps']:.1f} req/s")
print(f"latency ms: mean {s['mean']:.2f}, p50 {s['p50']:.2f}, p95 {s['p95']:.2f}, p99 {s['p99']:.2f} "
      f"[95% CI {s['p99_lo']:.2f}-{s['p99_hi']:.2f}]")
print("waiting to enter each service (client span start -> server span start), ms:")
for svc, d in sorted(s["entry_wait"].items(), key=lambda x: -x[1]["mean"]):
    print(f"  {svc:24} mean {d['mean']:.3f}  p99 {d['p99']:.3f}  calls/s {d['calls_per_s']:.0f}")
EOF
python3 -c "
import sys; sys.path.insert(0, 'analysis')
import figures as F; from pathlib import Path
F.fig_trace('$out', Path('results/demo'), 'trace_p99', 'One request at 300 req/s (p99 trace)', 0.99)
F.fig_queue_ts('$out', Path('results/demo'), 'queue_ts', 'Requests waiting to enter each service, 300 req/s')
"
ls results/demo
