#!/usr/bin/env bash
# The whole shortened programme after the pilot: wrk2 check on the reference server, then the
# main, causal, connections, DB-growth and fan-out campaigns (experiments/plans/*.json).
set -uo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
log=results/run_all.log
say() { echo "[$(date -u +%H:%M:%S)] $*" | tee -a $log; }

# the pilot's tracing check is kept for seed 101 only: stop the pilot once that is done
until [ -f results/pilot/ovh-s1.0-r00960-seed101/meta.json ]; do sleep 5; done
pkill -f experiments/pilot.sh; sleep 1; pkill -f experiments/run.py
docker ps -q --filter name=socialnet-loadgen-run | xargs -r docker rm -f >/dev/null
for d in results/pilot/ovh-*seed202; do [ -f "$d/meta.json" ] || rm -rf "$d"; done
say "pilot stopped after the seed-101 tracing check"

say "wrk2 check"; experiments/validate_wrk2.sh >> $log 2>&1; say "wrk2 check rc=$?"
for plan in main causal conns dbgrowth fanout; do
  say "campaign $plan"
  python3 experiments/campaign.py experiments/plans/$plan.json >> $log 2>&1
done
say "all done"
