#!/usr/bin/env python3
"""One measured run: one offered rate, one configuration, one seed.

  python3 experiments/run.py --out results/pilot/r00400-s101 --rate 400 --seed 101 \
      [--warmup 60 --window 300 --drain 15] [--conns 100 --threads 2] [--sampling 0.2] \
      [--snapshot prefill10] [--cpuset compose-post-service=0,1,4,5,2,6] [--author-dist uniform]

Order: restore the snapshot (same database on entry) -> apply CPU sets and sampling ->
empty the span file and the nginx log -> one wrk2 run of warmup + window + drain seconds
with the per-request log -> collect. The measurement window is [warmup, warmup + window) of
the wrk2 schedule; the drain lets requests scheduled in the window finish (or show as
unfinished) before wrk2 stops.

Saved in --out:
  meta.json          arguments, CPU sets read back from the cgroups, image digests, code hash,
                     window in Unix time, DB counts before and after
  wrk2.txt           wrk2 stdout/stderr
  requests.csv.gz    one row per request: tid, seq, conn, sched/sent/done (Unix us), status
  access.log.gz      nginx: end time, nginx time, status, connection, n-th on it, id
  spans.json.gz      every exported span (OTLP JSON lines) of the run
  host.csv.gz        1 s samples per container: CPU usage, throttling, PSI, threads,
                     runnable threads, run-queue delay (schedstat)
  cpus.csv.gz        1 s samples per vCPU of /proc/stat (incl. steal)
  services.csv       Prometheus/cAdvisor aggregates over the window (as in run_series.py)
"""
import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
RUNTIME = ROOT / "runtime"
sys.path.insert(0, str(ROOT / "experiments"))
from run_series import collect_services, collect_spans, write_csv  # noqa: E402

OBSERVABILITY = {"otel-collector", "jaeger", "cadvisor", "prometheus", "grafana", "loadgen"}
TARGET = "http://nginx-thrift:8080/wrk2-api/post/compose"


def sh(cmd, check=True, capture=True, **kw):
    return subprocess.run(cmd, shell=isinstance(cmd, str), check=check, capture_output=capture, text=True, **kw)


def compose(*args, check=True):
    return sh(["docker", "compose", *args], check=check, cwd=DEPLOY)


def services():
    return compose("config", "--services").stdout.split()


def app_services():
    return [s for s in services() if s not in OBSERVABILITY]


def container_ids():
    out = {}
    for s in services():
        cid = compose("ps", "-q", s, check=False).stdout.strip()
        if cid:
            out[s] = cid
    return out


def cgroup_dir(cid):
    for p in (f"/sys/fs/cgroup/system.slice/docker-{cid}.scope", f"/sys/fs/cgroup/docker/{cid}"):
        if os.path.isdir(p):
            return p
    return None


def code_hash():
    h = hashlib.sha256()
    for sub in ("deploy", "experiments", "loadgen", "scripts", "Makefile"):
        p = ROOT / sub
        files = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file() and "__pycache__" not in x.parts)
        for f in files:
            h.update(str(f.relative_to(ROOT)).encode())
            h.update(f.read_bytes())
    return h.hexdigest()[:16]


# ------------------------------------------------------------------ host sampler

class Sampler(threading.Thread):
    """1 s samples of cgroup CPU counters and per-thread run-queue delay of every container."""

    def __init__(self, cids, period=1.0):
        super().__init__(daemon=True)
        self.cids, self.period = cids, period
        self.rows, self.cpu_rows = [], []
        self.stop_ev = threading.Event()
        self.prev_rd = {}  # service -> {tid: run_delay_ns}

    @staticmethod
    def _kv(path):
        out = {}
        try:
            for line in open(path):
                k, _, v = line.partition(" ")
                out[k] = v.strip()
        except OSError:
            pass
        return out

    def sample(self):
        t = time.time()
        for svc, cid in self.cids.items():
            cg = cgroup_dir(cid)
            if not cg:
                continue
            st = self._kv(f"{cg}/cpu.stat")
            psi = 0
            try:
                for line in open(f"{cg}/cpu.pressure"):
                    if line.startswith("some"):
                        psi = int(line.split("total=")[1])
            except OSError:
                pass
            try:
                tids = [int(x) for x in open(f"{cg}/cgroup.threads").read().split()]
            except OSError:
                tids = []
            rd, runnable = {}, 0
            for tid in tids:
                try:
                    rd[tid] = int(open(f"/proc/{tid}/schedstat").read().split()[1])
                    stat = open(f"/proc/{tid}/stat").read()
                    if stat[stat.rindex(")") + 2] == "R":
                        runnable += 1
                except (OSError, IndexError, ValueError):
                    pass
            prev = self.prev_rd.get(svc)
            delta = None
            if prev is not None:
                # threads present in both samples: their increase; new threads: all of it
                delta = sum(v - prev.get(k, 0) for k, v in rd.items())
            self.prev_rd[svc] = rd
            self.rows.append({
                "t": round(t, 3), "service": svc,
                "usage_usec": int(st.get("usage_usec", 0)), "nr_periods": int(st.get("nr_periods", 0)),
                "nr_throttled": int(st.get("nr_throttled", 0)), "throttled_usec": int(st.get("throttled_usec", 0)),
                "psi_some_us": psi, "threads": len(tids), "runnable": runnable,
                "run_delay_ns": delta if delta is not None else "",
            })
        for line in open("/proc/stat"):
            if line.startswith("cpu") and line[3] != " ":
                f = line.split()
                self.cpu_rows.append({"t": round(t, 3), "cpu": f[0][3:], **dict(zip(
                    ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal"), map(int, f[1:9])))})

    def run(self):
        nxt = time.time()
        while not self.stop_ev.is_set():
            self.sample()
            nxt += self.period
            self.stop_ev.wait(max(0, nxt - time.time()))


def write_csv_gz(path, rows):
    if not rows:
        return
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with gzip.open(path, "wt") as f:
        f.write(",".join(keys) + "\n")
        for r in rows:
            f.write(",".join(str(r.get(k, "")) for k in keys) + "\n")


# ------------------------------------------------------------------ configuration

def apply_cpusets(app_cpus, overrides):
    """Every app container gets app_cpus, except the overridden ones; read back from cgroups."""
    cids = container_ids()
    for svc in app_services():
        cpus = overrides.get(svc, app_cpus)
        sh(["docker", "update", f"--cpuset-cpus={cpus}", cids[svc]])
    out = {}
    for svc, cid in cids.items():
        cg = cgroup_dir(cid)
        try:
            out[svc] = {"cpuset": open(f"{cg}/cpuset.cpus").read().strip() or open(f"{cg}/cpuset.cpus.effective").read().strip(),
                        "cpu_max": open(f"{cg}/cpu.max").read().strip(),
                        "cpu_weight": open(f"{cg}/cpu.weight").read().strip()}
        except (OSError, TypeError):
            pass
    return out


def db_counts():
    r = sh([str(ROOT / "scripts" / "state.sh"), "counts"], check=False)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": r.stdout[-300:] + r.stderr[-300:]}


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", required=True)
    p.add_argument("--rate", type=int, required=True)
    p.add_argument("--seed", type=int, default=101)
    p.add_argument("--warmup", type=int, default=60)
    p.add_argument("--window", type=int, default=300)
    p.add_argument("--drain", type=int, default=15)
    p.add_argument("--conns", type=int, default=100)
    p.add_argument("--threads", type=int, default=2)
    p.add_argument("--dist", default="exp")
    p.add_argument("--sampling", type=float, default=0.2)
    p.add_argument("--snapshot", default="prefill10", help="snapshot to restore first ('' = keep the current state)")
    p.add_argument("--app-cpus", default=os.environ.get("APP_CPUS", "0,1,4,5"))
    p.add_argument("--cpuset", action="append", default=[], metavar="SERVICE=CPUS")
    p.add_argument("--author-dist", default="uniform", choices=["uniform", "degree"])
    p.add_argument("--keep-spans", action="store_true", default=True)
    p.add_argument("--tag", default="")
    p.add_argument("--redis-nosave", action="store_true",
                   help="disable Redis RDB snapshots (default 'save 3600 1 300 100 60 10000': BGSAVE every 60 s under load)")
    return p.parse_args()


def main():
    a = parse_args()
    out = Path(a.out)
    if out.exists() and any(out.iterdir()):
        sys.exit(f"{out} exists")
    out.mkdir(parents=True, exist_ok=True)
    overrides = dict(x.split("=", 1) for x in a.cpuset)

    # same sampling ratio file for every run; nginx restarts with the app on restore
    sh([str(ROOT / "scripts" / "sampling.sh"), str(a.sampling)])
    if a.snapshot:
        print(f"restore {a.snapshot} ...", flush=True)
        r = sh([str(ROOT / "scripts" / "state.sh"), "restore", a.snapshot], check=False)
        if r.returncode:
            sys.exit(f"restore failed: {r.stdout}{r.stderr}")
    else:
        compose("restart", "nginx-thrift")
    counts_before = db_counts()
    redis_save = {}
    for r in ("user-timeline-redis", "home-timeline-redis", "social-graph-redis"):
        if a.redis_nosave:
            compose("exec", "-T", r, "redis-cli", "config", "set", "save", "")
        redis_save[r] = compose("exec", "-T", r, "redis-cli", "config", "get", "save").stdout.split("\n")[1:2]
    cpus = apply_cpusets(a.app_cpus, overrides)

    # fresh span file and nginx log for this run
    compose("stop", "otel-collector")
    for f in (RUNTIME / "spans").glob("*"):
        f.unlink()
    (RUNTIME / "nginx-log" / "access.log").write_text("")
    compose("start", "otel-collector")
    time.sleep(3)

    reqlog_dir = ROOT / "results" / ".reqlog"
    shutil.rmtree(reqlog_dir, ignore_errors=True)
    reqlog_dir.mkdir(parents=True)
    os.chmod(reqlog_dir, 0o777)

    cids = container_ids()
    sampler = Sampler(cids)
    sampler.start()
    duration = a.warmup + a.window + a.drain
    cmd = ["docker", "compose", "run", "--rm", "-T",
           "-e", "WRK_REQLOG=/results/.reqlog/req", "-e", f"seed={a.seed}", "-e", f"author_dist={a.author_dist}",
           "loadgen", "wrk", "-D", a.dist, "-t", str(a.threads), "-c", str(a.conns), "-d", f"{duration}s",
           "--timeout", "10s", "-L", "-s", "/loadgen/compose-text.lua", TARGET, "-R", str(a.rate)]
    print(f"wrk2 {a.rate} req/s, {duration} s, seed {a.seed}, sampling {a.sampling}, cpusets {overrides or 'default'}", flush=True)
    t0 = time.time()
    run = sh(cmd, check=False, cwd=DEPLOY)
    t1 = time.time()
    (out / "wrk2.txt").write_text(run.stdout + run.stderr)
    time.sleep(4)  # last span flush and scrape
    sampler.stop_ev.set()
    sampler.join()
    if run.returncode:
        sys.exit(f"wrk2 failed ({run.returncode}), see {out / 'wrk2.txt'}")

    # merge the per-thread request logs, times -> Unix us
    start_real = None
    with gzip.open(out / "requests.csv.gz", "wt") as g:
        g.write("tid,seq,conn,sched_us,sent_us,done_us,status\n")
        for f in sorted(reqlog_dir.glob("req.*.csv")):
            lines = f.read_text().splitlines()
            hdr = dict(x.split("=") for x in lines[0][2:].split())
            off = int(hdr["real_us"]) - int(hdr["mono_us"])
            for line in lines[2:]:
                tid, seq, conn, sc, se, do, stt = line.split(",")
                sc, se, do = int(sc) + off, int(se) + off, (int(do) + off if do != "0" else 0)
                start_real = sc if start_real is None else min(start_real, sc)
                g.write(f"{tid},{seq},{conn},{sc},{se},{do},{stt}\n")
    shutil.rmtree(reqlog_dir, ignore_errors=True)
    # first scheduled request ~ wrk2 start; the window is defined on the schedule
    w0 = (start_real or t0 * 1e6) / 1e6 + a.warmup
    w1 = w0 + a.window

    with open(RUNTIME / "nginx-log" / "access.log", "rb") as src, gzip.open(out / "access.log.gz", "wb") as dst:
        shutil.copyfileobj(src, dst)
    spans = RUNTIME / "spans" / "spans.json"
    if spans.exists():
        sh(f"gzip -1 -c {spans} > {out / 'spans.json.gz'}")
    write_csv_gz(out / "host.csv.gz", sampler.rows)
    write_csv_gz(out / "cpus.csv.gz", sampler.cpu_rows)
    try:
        write_csv(out / "services.csv", collect_services(w1, a.window))
        write_csv(out / "spanmetrics.csv", collect_spans(w1, a.window))
    except Exception as e:  # metrics are secondary to the request log
        print(f"prometheus: {e}", flush=True)

    images = {s: sh(["docker", "inspect", "--format", "{{.Image}}", c]).stdout.strip() for s, c in cids.items()}
    meta = {
        "args": vars(a), "started": dt.datetime.fromtimestamp(t0, dt.timezone.utc).isoformat(timespec="seconds"),
        "wrk_t0": t0, "wrk_t1": t1, "window": [w0, w1], "code_hash": code_hash(),
        "cpus": cpus, "images": images, "counts_before": counts_before, "counts_after": db_counts(),
        "redis_save": redis_save,
        "nproc": os.cpu_count(), "kernel": os.uname().release,
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=2))
    print(f"done {out}", flush=True)


if __name__ == "__main__":
    main()
