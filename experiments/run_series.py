#!/usr/bin/env python3
"""Step-load series against POST /wrk2-api/post/compose.

For each offered rate the script runs wrk2 (open loop, exponential inter-arrivals) inside the
loadgen container and then saves, for the recorded part of the step:
  wrk2.txt        raw wrk2 output (HdrHistogram, coordinated-omission corrected latency)
  latency.csv     wrk2 detailed percentile spectrum (ms)
  services.csv    per-container CPU, CPU pressure (PSI), CFS throttling, memory, network
  spans.csv       per-service/per-operation span latency quantiles and call rates (spanmetrics)
  traces.json.gz  sample of full Jaeger traces for critical-path analysis
and appends one row per step to <series>/steps.csv.

Only the standard library is used; Prometheus and Jaeger are reached on localhost.
"""
import argparse
import csv
import datetime as dt
import gzip
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
TARGET = "http://nginx-thrift:8080/wrk2-api/post/compose"
SCRIPT = "/dsb/wrk2/scripts/social-network/compose-post.lua"
PROM = os.environ.get("PROM_URL", "http://localhost:9090")
JAEGER = os.environ.get("JAEGER_URL", "http://localhost:16686")
# wrk2 calibrates for the first 10 s of a run and leaves them out of its histogram.
WRK2_CALIBRATION_S = 10
OBSERVABILITY = {"otel-collector", "jaeger", "cadvisor", "prometheus", "grafana", "loadgen"}


def compose(*args, capture=True, check=True):
    return subprocess.run(["docker", "compose", *args], cwd=DEPLOY, check=check,
                          capture_output=capture, text=True)


def http_json(url, timeout=60):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.load(r)


def prom_query(expr, at):
    url = f"{PROM}/api/v1/query?" + urllib.parse.urlencode({"query": expr, "time": f"{at:.3f}"})
    d = http_json(url)
    if d["status"] != "success":
        raise RuntimeError(f"prometheus: {d}")
    return [(r["metric"], float(r["value"][1])) for r in d["data"]["result"]]


# ------------------------------------------------------------------ wrk2 output

_UNITS = {"us": 1e-3, "ms": 1.0, "s": 1e3, "m": 6e4}


def _ms(text):
    m = re.fullmatch(r"([\d.]+)(us|ms|s|m)", text)
    return float(m.group(1)) * _UNITS[m.group(2)]


def parse_wrk2(out):
    res = {}
    for p, v in re.findall(r"^\s*(\d+\.\d+)%\s+([\d.]+(?:us|ms|s|m))\s*$", out, re.M):
        res[f"p{float(p):g}"] = _ms(v)
    m = re.search(r"#\[Mean\s*=\s*([\d.]+), StdDeviation\s*=\s*([\d.]+)\]", out)
    if m:
        res["mean"], res["stdev"] = float(m.group(1)), float(m.group(2))
    m = re.search(r"#\[Max\s*=\s*([\d.]+), Total count\s*=\s*(\d+)\]", out)
    if m:
        res["max"], res["recorded"] = float(m.group(1)), int(m.group(2))
    m = re.search(r"(\d+) requests in ([\d.]+)(\w+),", out)
    if m:
        res["requests"] = int(m.group(1))
    m = re.search(r"Requests/sec:\s*([\d.]+)", out)
    if m:
        res["achieved_rps"] = float(m.group(1))
    m = re.search(r"Socket errors: connect (\d+), read (\d+), write (\d+), timeout (\d+)", out)
    res["err_connect"], res["err_read"], res["err_write"], res["err_timeout"] = (
        map(int, m.groups()) if m else (0, 0, 0, 0))
    m = re.search(r"Non-2xx or 3xx responses:\s*(\d+)", out)
    res["non2xx"] = int(m.group(1)) if m else 0
    spectrum = re.findall(r"^\s+([\d.]+)\s+([\d.]+)\s+(\d+)\s+(?:[\d.]+|inf)\s*$", out, re.M)
    return res, [(float(v), float(p), int(c)) for v, p, c in spectrum]


# ------------------------------------------------------------------ metrics

def collect_services(t_end, window):
    w = f"{window}s"
    exprs = {
        "cpu_cores": f'sum by (service) (rate(container_cpu_usage_seconds_total{{service!=""}}[{w}]))',
        "cpu_psi_waiting": f'sum by (service) (rate(container_pressure_cpu_waiting_seconds_total{{service!=""}}[{w}]))',
        "cpu_throttled_ratio": (
            f'sum by (service) (rate(container_cpu_cfs_throttled_periods_total{{service!=""}}[{w}]))'
            f' / sum by (service) (rate(container_cpu_cfs_periods_total{{service!=""}}[{w}]))'),
        "cpu_throttled_s": f'sum by (service) (rate(container_cpu_cfs_throttled_seconds_total{{service!=""}}[{w}]))',
        "mem_working_set_mb": f'max by (service) (max_over_time(container_memory_working_set_bytes{{service!=""}}[{w}])) / 2^20',
        "net_rx_mbps": f'sum by (service) (rate(container_network_receive_bytes_total{{service!=""}}[{w}])) * 8 / 1e6',
        "net_tx_mbps": f'sum by (service) (rate(container_network_transmit_bytes_total{{service!=""}}[{w}])) * 8 / 1e6',
    }
    rows = {}
    for name, expr in exprs.items():
        for labels, value in prom_query(expr, t_end):
            rows.setdefault(labels["service"], {"service": labels["service"]})[name] = value
    return sorted(rows.values(), key=lambda r: r["service"])


def collect_spans(t_end, window):
    w = f"{window}s"
    bucket = f"increase(traces_span_metrics_duration_milliseconds_bucket[{w}])"
    exprs = {
        "calls_per_s": f"sum by (service_name, span_name) (rate(traces_span_metrics_calls_total[{w}]))",
        "mean_ms": (f"sum by (service_name, span_name) (increase(traces_span_metrics_duration_milliseconds_sum[{w}]))"
                    f" / sum by (service_name, span_name) (increase(traces_span_metrics_duration_milliseconds_count[{w}]))"),
    }
    for q in (0.5, 0.95, 0.99):
        exprs[f"p{q * 100:g}_ms"] = f"histogram_quantile({q}, sum by (le, service_name, span_name) ({bucket}))"
    rows = {}
    for name, expr in exprs.items():
        for labels, value in prom_query(expr, t_end):
            key = (labels["service_name"], labels["span_name"])
            rows.setdefault(key, {"service": key[0], "span": key[1]})[name] = value
    # Spans of other endpoints (register/follow during graph loading) have no calls in the window.
    return sorted((r for r in rows.values() if r.get("calls_per_s", 0) > 0),
                  key=lambda r: (r["service"], r["span"]))


def collect_traces(t_start, t_end, limit):
    params = {"service": "nginx-web-server", "operation": "/wrk2-api/post/compose",
              "start": int(t_start * 1e6), "end": int(t_end * 1e6), "limit": limit}
    return http_json(f"{JAEGER}/api/traces?" + urllib.parse.urlencode(params), timeout=300)["data"]


def write_csv(path, rows):
    if not rows:
        path.write_text("")
        return
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


# ------------------------------------------------------------------ resources

def app_containers():
    services = compose("config", "--services").stdout.split()
    return [s for s in services if s not in OBSERVABILITY]


def set_cpu_limits(limits):
    """Clears CPU quotas of all app containers, then applies the requested ones.

    `docker update --cpus=0` does not clear a quota; `--cpu-quota=-1` sets cpu.max back to
    "max" (while `docker inspect` keeps showing the old NanoCpus), so the snapshot below reads
    cpu.max from the cgroup itself.
    """
    unknown = set(limits) - set(app_containers())
    if unknown:
        sys.exit(f"unknown services in --cpus: {sorted(unknown)}")
    for svc in app_containers():
        cid = compose("ps", "-q", svc).stdout.strip()
        if not cid:
            continue
        flag = f"--cpus={limits[svc]}" if svc in limits else "--cpu-quota=-1"
        subprocess.run(["docker", "update", flag, cid], check=True, capture_output=True)


def set_netem(params):
    """tc netem on the veth of every app container ("" removes it); returns the qdisc per container."""
    run = subprocess.run([str(ROOT / "scripts" / "netem.sh"), params or "off"], check=True,
                         capture_output=True, text=True)
    return run.stdout.splitlines()


def resource_snapshot():
    snap = {}
    for svc in app_containers():
        cid = compose("ps", "-q", svc).stdout.strip()
        if not cid:
            continue
        info = json.loads(subprocess.run(["docker", "inspect", cid], check=True,
                                         capture_output=True, text=True).stdout)[0]
        cpu_max = subprocess.run(["docker", "exec", cid, "cat", "/sys/fs/cgroup/cpu.max"],
                                 capture_output=True, text=True).stdout.strip()
        snap[svc] = {"cpu_max": cpu_max, "cpuset": info["HostConfig"]["CpusetCpus"],
                     "memory": info["HostConfig"]["Memory"], "image": info["Image"]}
    return snap


# ------------------------------------------------------------------ main

def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", required=True, help="series directory under results/")
    p.add_argument("--rates", required=True, help="comma-separated offered rates, req/s")
    p.add_argument("--duration", type=int, default=60, help="seconds per step, incl. 10 s wrk2 calibration")
    p.add_argument("--threads", type=int, default=2)
    p.add_argument("--connections", type=int, default=64)
    p.add_argument("--timeout", default="10s", help="wrk2 socket timeout")
    p.add_argument("--dist", default="exp", choices=["fixed", "exp", "norm", "zipf"])
    p.add_argument("--cooldown", type=int, default=15, help="idle seconds between steps")
    p.add_argument("--traces", type=int, default=300, help="traces sampled from Jaeger per step")
    p.add_argument("--cpus", action="append", default=[], metavar="SERVICE=CPUS",
                   help="CFS CPU quota for a service during the series (repeatable); others unlimited")
    p.add_argument("--netem", default="", metavar="PARAMS",
                   help='tc netem parameters for packets entering app containers, e.g. "delay 100us"')
    p.add_argument("--reset", action="store_true", help="empty the databases and reload the graph first")
    p.add_argument("--stop-p99-ms", type=float, default=0, help="stop after a step with p99 above this")
    return p.parse_args()


def main():
    a = parse_args()
    rates = [int(r) for r in a.rates.split(",")]
    limits = {}
    for item in a.cpus:
        svc, _, val = item.partition("=")
        limits[svc] = float(val)

    out_dir = ROOT / "results" / a.name
    if out_dir.exists() and any(out_dir.iterdir()):
        sys.exit(f"{out_dir} already exists; choose another --name")
    out_dir.mkdir(parents=True, exist_ok=True)

    if a.reset:
        print("resetting application state ...", flush=True)
        subprocess.run([str(ROOT / "scripts" / "reset_app.sh")], check=True)
    set_cpu_limits(limits)
    netem = set_netem(a.netem)

    git = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    meta = {
        "name": a.name, "started": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "args": vars(a), "cpu_limits": limits, "git_commit": git,
        "resources": resource_snapshot(), "netem": netem, "steps": [],
    }
    window = a.duration - WRK2_CALIBRATION_S
    steps_rows = []

    for rate in rates:
        step_dir = out_dir / f"{rate:05d}rps"
        step_dir.mkdir()
        cmd = ["run", "--rm", "-T", "loadgen", "wrk", "-D", a.dist, "-t", str(a.threads),
               "-c", str(a.connections), "-d", f"{a.duration}s", "--timeout", a.timeout, "-L",
               "-s", SCRIPT, TARGET, "-R", str(rate)]
        print(f"[{a.name}] {rate} req/s for {a.duration}s ...", flush=True)
        t_start = time.time()
        run = compose(*cmd, check=False)
        t_end = time.time()
        (step_dir / "wrk2.txt").write_text(run.stdout + run.stderr)
        if run.returncode != 0:
            sys.exit(f"wrk2 failed (exit {run.returncode}), see {step_dir / 'wrk2.txt'}")

        summary, spectrum = parse_wrk2(run.stdout)
        write_csv(step_dir / "latency.csv",
                  [{"latency_ms": v, "percentile": p, "count": c} for v, p, c in spectrum])

        # Container start-up takes ~1 s, so the recorded window is the last `window` seconds.
        time.sleep(4)  # let the last scrape and span flush land
        services = collect_services(t_end, window)
        spans = collect_spans(t_end, window)
        write_csv(step_dir / "services.csv", services)
        write_csv(step_dir / "spans.csv", spans)
        traces = collect_traces(t_end - window, t_end, a.traces) if a.traces else []
        with gzip.open(step_dir / "traces.json.gz", "wt") as f:
            json.dump(traces, f)

        row = {"rate": rate, **summary, "t_start": round(t_start, 3), "t_end": round(t_end, 3),
               "traces": len(traces)}
        steps_rows.append(row)
        meta["steps"].append(row)
        write_csv(out_dir / "steps.csv", steps_rows)
        (out_dir / "meta.json").write_text(json.dumps(meta, indent=2))
        print(f"    achieved {summary.get('achieved_rps', 0):.1f} req/s, p50 {summary.get('p50', 0):.1f} ms,"
              f" p99 {summary.get('p99', 0):.1f} ms, non2xx {summary['non2xx']},"
              f" timeouts {summary['err_timeout']}", flush=True)

        if a.stop_p99_ms and summary.get("p99", 0) > a.stop_p99_ms:
            print(f"    p99 above {a.stop_p99_ms} ms, stopping the series")
            break
        if rate != rates[-1]:
            time.sleep(a.cooldown)

    set_cpu_limits({})
    set_netem("")
    meta["finished"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2))
    print(f"done: {out_dir}")


if __name__ == "__main__":
    main()
