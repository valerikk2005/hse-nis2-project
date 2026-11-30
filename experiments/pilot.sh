#!/usr/bin/env bash
# First campaign on the VM (~1 h): prefill + snapshot + content checks, a smoke run,
# a knee search, and the tracing-overhead check at two rates picked from the knee search.
set -uo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
R=results/pilot
mkdir -p $R
log() { echo "[$(date -u +%H:%M:%S)] $*" | tee -a $R/campaign.log; }
run() { taskset -c 7 python3 experiments/run.py "$@" >> $R/campaign.log 2>&1; }
dc() { docker compose -f deploy/docker-compose.yml "$@"; }

log "content check on the empty timelines"
dc run --rm -T loadgen python3 /loadgen/check_feeds.py --seed 1 > $R/check_feeds_before_prefill.log 2>&1; log "rc=$?"
log "prefill 10 posts per user"
dc run --rm -T loadgen python3 /loadgen/prefill.py --posts-per-user 10 > $R/prefill.log 2>&1; log "rc=$? $(tail -1 $R/prefill.log)"
dc run --rm -T loadgen python3 /loadgen/check_feeds.py --seed 2 > $R/check_feeds_after_prefill.log 2>&1; log "check rc=$?"
scripts/state.sh save prefill10 >> $R/campaign.log 2>&1; log "snapshot rc=$?"

log "smoke"
run --out $R/smoke --rate 50 --warmup 10 --window 30 --drain 10 || { log "smoke failed"; exit 1; }
python3 analysis/quick.py $R/smoke | tee -a $R/quick.jsonl

log "knee search"
bad=0
for rate in 100 200 300 400 500 600 700 800 1000 1200; do
  run --out $R/knee-r$(printf %05d $rate) --rate $rate --warmup 30 --window 60 --drain 15
  line=$(python3 analysis/quick.py $R/knee-r$(printf %05d $rate)); echo "$line" >> $R/quick.jsonl; log "$line"
  if echo "$line" | grep -q '"stable": true'; then bad=0; else bad=$((bad+1)); fi
  [ $bad -ge 2 ] && break
done
kmax=$(python3 - <<'PY'
import json
rows=[json.loads(l) for l in open("results/pilot/quick.jsonl") if '"knee-' in l]
st=[r["rate"] for r in rows if r.get("stable")]
print(max(st) if st else 100)
PY
)
lo=$(( kmax * 3 / 10 )); hi=$(( kmax * 8 / 10 ))
log "max stable rate $kmax; overhead check at $lo and $hi req/s"
for seed in 101 202; do
  for s in 0 0.2 1.0; do
    for rate in $lo $hi; do
      d=$R/ovh-s$s-r$(printf %05d $rate)-seed$seed
      run --out $d --rate $rate --sampling $s --seed $seed --warmup 30 --window 60 --drain 15
      line=$(python3 analysis/quick.py $d); echo "$line" >> $R/quick.jsonl; log "$line"
    done
  done
done
log "pilot done"
