#!/usr/bin/env bash
# Follow-up added during the run: waits for run_all.sh, then the Redis-snapshot control.
set -uo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
while pgrep -f experiments/run_all.sh >/dev/null; do sleep 10; done
echo "[$(date -u +%H:%M:%S)] campaign nosave" >> results/run_all.log
python3 experiments/campaign.py experiments/plans/nosave.json >> results/run_all.log 2>&1
echo "[$(date -u +%H:%M:%S)] after done" >> results/run_all.log
