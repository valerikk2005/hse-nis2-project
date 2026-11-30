#!/usr/bin/env bash
# Checks the patched wrk2 and the request-log processing against loadgen/stub_server.py,
# whose response time is known. Uses the reserve core 2 for the stub; run it when no
# campaign is running. Output: results/wrk2check/<case>/ (requests.csv.gz, wrk2.txt, case.json).
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root/deploy"
out="$root/results/wrk2check"
mkdir -p "$out"

case_run() {  # name rate duration conns stub-args...
  local name=$1 rate=$2 dur=$3 conns=$4; shift 4
  local d="$out/$name"
  rm -rf "$d"; mkdir -p "$d"; chmod 777 "$d"
  docker rm -f wrk2-stub >/dev/null 2>&1 || true
  docker run -d --name wrk2-stub --network socialnet_default --cpuset-cpus 2 \
    -v "$root/loadgen:/loadgen:ro" socialnet-loadgen:local python3 /loadgen/stub_server.py "$@" >/dev/null
  sleep 1
  docker compose run --rm -T -e WRK_REQLOG="/results/wrk2check/$name/req" -e seed=1 loadgen \
    wrk -D exp -t 2 -c "$conns" -d "${dur}s" --timeout 10s -L -s /loadgen/compose-text.lua \
    http://wrk2-stub:9999/ -R "$rate" > "$d/wrk2.txt" 2>&1
  docker rm -f wrk2-stub >/dev/null
  printf '{"name": "%s", "rate": %s, "duration": %s, "conns": %s, "stub": "%s"}\n' \
    "$name" "$rate" "$dur" "$conns" "$*" > "$d/case.json"
  # merge per-thread logs (Unix us), as experiments/run.py does
  python3 - "$d" <<'EOF'
import gzip, pathlib, sys
d = pathlib.Path(sys.argv[1])
with gzip.open(d / "requests.csv.gz", "wt") as g:
    g.write("tid,seq,conn,sched_us,sent_us,done_us,status\n")
    for f in sorted(d.glob("req.*.csv")):
        lines = f.read_text().splitlines()
        hdr = dict(x.split("=") for x in lines[0][2:].split())
        off = int(hdr["real_us"]) - int(hdr["mono_us"])
        for line in lines[2:]:
            t, s, c, a, b, e, st = line.split(",")
            g.write(f"{t},{s},{c},{int(a)+off},{int(b)+off},{int(e)+off if e != '0' else 0},{st}\n")
        f.unlink()
EOF
  echo "$name done"
}

case_run sleep10-r500 500 70 100 --mode sleep --delay-ms 10
case_run mix-r500 500 70 100 --mode mix --delay-ms 5 --slow-ms 50 --slow-p 0.01
for r in 100 200 300 400; do
  case_run md1-r$r $r 70 100 --mode md1 --service-ms 2
done
