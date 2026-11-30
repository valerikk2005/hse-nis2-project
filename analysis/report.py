#!/usr/bin/env python3
"""Processing of runs made by experiments/run.py: per-run tables (cached next to the run) and
the figures of docs/experiments.md.

  python3 analysis/report.py process results/main/*/          # per-run processing (cached)
  python3 analysis/report.py table   results/main/*/ --out results/processed/main.csv
  python3 analysis/report.py figures --campaign results/main --out docs/img

Per run (processed/ inside the run directory):
  summary.json   counts of requests scheduled in the window, latency quantiles (from the actual
                 send, as wrk2 reports, and from the scheduled time), block-bootstrap CIs,
                 stability, entry decomposition, CPU per service, run-queue wait, steal
  queue.csv      per service and metric (Q_wait, N_busy, N_dep, N_own, in_db; entry Q_client,
                 Q_conn, N_nginx, Q_back): time-average and time-p99 over the window
  queue_ts.csv   the same as 100 ms means over the window (for time-series plots)
  cp.csv         critical path of every complete sampled trace (us per component)
"""
import argparse
import gzip
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import traces as T  # noqa: E402

BLOCK_S = 10
N_BOOT = 1000
RNG = np.random.default_rng(12345)


# ------------------------------------------------------------------ per run

def window(meta):
    return int(meta["window"][0] * 1e6), int(meta["window"][1] * 1e6)


def block_bootstrap(t_us, x, stats, block_s=BLOCK_S, n=N_BOOT):
    """Bootstrap over consecutive blocks of the window (latencies of neighbours are correlated).
    Returns {name: (lo, hi)} 95 % intervals."""
    if len(x) == 0:
        return {k: (np.nan, np.nan) for k in stats}
    b = ((t_us - t_us.min()) // (block_s * 1_000_000)).astype(int)
    blocks = [x[b == i] for i in range(b.max() + 1)]
    blocks = [v for v in blocks if len(v)]
    res = {k: [] for k in stats}
    for _ in range(n):
        pick = RNG.integers(0, len(blocks), len(blocks))
        s = np.concatenate([blocks[i] for i in pick])
        q50, q95, q99 = np.percentile(s, [50, 95, 99])  # one sort for all quantiles
        m = s.mean()
        vals = {"mean": m, "p50": q50, "p95": q95, "p99": q99, "p99_mean": q99 / m}
        for k in stats:
            res[k].append(vals[k])
    return {k: (float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))) for k, v in res.items()}


STATS = {
    "mean": np.mean,
    "p50": lambda s: np.percentile(s, 50),
    "p95": lambda s: np.percentile(s, 95),
    "p99": lambda s: np.percentile(s, 99),
    "p99_mean": lambda s: np.percentile(s, 99) / np.mean(s),
}


def cpu_table(run, w0, w1):
    p = run / "host.csv.gz"
    if not p.exists():
        return {}
    h = pd.read_csv(p)
    h = h[(h["t"] * 1e6 >= w0) & (h["t"] * 1e6 <= w1)]
    out = {}
    for svc, g in h.groupby("service"):
        g = g.sort_values("t")
        dt = g["t"].iloc[-1] - g["t"].iloc[0]
        if dt <= 0:
            continue
        rd = pd.to_numeric(g["run_delay_ns"], errors="coerce").iloc[1:].sum()
        out[svc] = {
            "cpu_cores": (g["usage_usec"].iloc[-1] - g["usage_usec"].iloc[0]) / 1e6 / dt,
            "runq_wait": rd / 1e9 / dt,            # average number of threads waiting for CPU
            "psi_some": (g["psi_some_us"].iloc[-1] - g["psi_some_us"].iloc[0]) / 1e6 / dt,
            "throttled_share": ((g["nr_throttled"].iloc[-1] - g["nr_throttled"].iloc[0])
                                / max(g["nr_periods"].iloc[-1] - g["nr_periods"].iloc[0], 1)),
            "threads": float(g["threads"].mean()), "runnable_mean": float(g["runnable"].mean()),
        }
    return out


def steal_table(run, w0, w1):
    p = run / "cpus.csv.gz"
    if not p.exists():
        return {}
    c = pd.read_csv(p)
    c = c[(c["t"] * 1e6 >= w0) & (c["t"] * 1e6 <= w1)]
    out = {}
    for cpu, g in c.groupby("cpu"):
        g = g.sort_values("t")
        d = g.iloc[-1] - g.iloc[0]
        tot = sum(d[k] for k in ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal"))
        if tot > 0:
            out[str(cpu)] = {"busy": 1 - (d["idle"] + d["iowait"]) / tot, "steal": d["steal"] / tot}
    return out


def process_run(run, force=False):
    run = Path(run)
    pdir = run / "processed"
    if (pdir / "summary.json").exists() and not force:
        return json.loads((pdir / "summary.json").read_text())
    pdir.mkdir(exist_ok=True)
    meta = json.loads((run / "meta.json").read_text())
    a = meta["args"]
    w0, w1 = window(meta)
    win_s = (w1 - w0) / 1e6
    req = T.load_requests(run)
    acc = T.load_access(run)
    j = T.join_entry(req, acc)
    j = j[(j["sched_us"] >= w0) & (j["sched_us"] < w1)].copy()
    ok = (j["done_us"] > 0) & (j["status"] >= 200) & (j["status"] < 400)
    unfinished = int((j["done_us"] == 0).sum())
    o = j[ok]
    lat = ((o["done_us"] - o["sent_us"]) / 1e3).to_numpy()
    lat_sched = ((o["done_us"] - o["sched_us"]) / 1e3).to_numpy()
    t_ok = o["sched_us"].to_numpy()

    s = {"run": run.name, "campaign": run.parent.name, "rate": a["rate"], "seed": a["seed"],
         "sampling": a["sampling"], "conns": a["conns"], "tag": a.get("tag", ""),
         "author_dist": a.get("author_dist", "uniform"), "cpuset": ";".join(a.get("cpuset", [])),
         "snapshot": a.get("snapshot", ""), "window_s": win_s,
         "scheduled": int(len(j)), "ok": int(ok.sum()), "non2xx": int(((j["done_us"] > 0) & ~ok).sum()),
         "unfinished": unfinished, "ok_rps": float(ok.sum() / win_s),
         "sched_rps": float(len(j) / win_s)}
    # throughput by completion time: 2xx responses received inside the window (any schedule time)
    allr = req[(req["done_us"] >= w0) & (req["done_us"] < w1)]
    s["done_rps"] = float(((allr["status"] >= 200) & (allr["status"] < 400)).sum() / win_s)
    for k, f in STATS.items():
        s[k] = float(f(lat)) if len(lat) else np.nan
        s[f"{k}_sched"] = float(f(lat_sched)) if len(lat_sched) else np.nan
    s["p99.9"] = float(np.percentile(lat, 99.9)) if len(lat) else np.nan
    # quantile over all scheduled requests, unfinished = +inf (censored): inf means "beyond the run"
    allv = np.concatenate([lat_sched, np.full(unfinished, np.inf)])
    s["p99_all_sched"] = float(np.percentile(allv, 99)) if len(allv) else np.nan
    ci = block_bootstrap(t_ok, lat, STATS)
    for k, (lo, hi) in ci.items():
        s[f"{k}_lo"], s[f"{k}_hi"] = lo, hi
    # stability: backlog (scheduled, not done) sampled each second, linear trend
    end = np.where(j["done_us"] > 0, j["done_us"], np.iinfo(np.int64).max)
    sched = j["sched_us"].to_numpy()
    marks = np.arange(w0, w1, 1_000_000)
    backlog = T.count_series(sched, end, marks)
    s["backlog_mean"] = float(backlog.mean())
    s["backlog_slope"] = float(np.polyfit(np.arange(len(backlog)), backlog, 1)[0]) if len(backlog) > 3 else 0.0
    s["gen_ok"] = bool(abs(len(j) - a["rate"] * win_s) <= 4 * np.sqrt(a["rate"] * win_s))
    s["stable"] = bool(ok.sum() >= 0.98 * len(j) and unfinished == 0 and s["backlog_slope"] < 0.5 and s["gen_ok"])
    # p99 in the first and the second half of the window (drift: DB growth, warm caches)
    half = w0 + (w1 - w0) // 2
    for nm, m in (("p99_h1", t_ok < half), ("p99_h2", t_ok >= half)):
        s[nm] = float(np.percentile(lat[m], 99)) if m.sum() else np.nan
    # entry decomposition (nginx log has ms resolution)
    jj = o[o["ng_start"].notna()]
    parts = {
        "send_lag": (jj["sent_us"] - jj["sched_us"]) / 1e3,
        "before_nginx": np.maximum((jj["ng_start"] - jj["sent_us"]) / 1e3, 0),
        "nginx": (jj["ng_end"] - jj["ng_start"]) / 1e3,
        "after_nginx": np.maximum((jj["done_us"] - jj["ng_end"]) / 1e3, 0),
    }
    tot = (jj["done_us"] - jj["sent_us"]) / 1e3
    tail = tot >= np.percentile(tot, 99) if len(tot) else tot.astype(bool)
    for k, v in parts.items():
        s[f"entry_{k}_mean"] = float(v.mean()) if len(v) else np.nan
        s[f"entry_{k}_p99"] = float(np.percentile(v, 99)) if len(v) else np.nan
        s[f"entry_{k}_tailmean"] = float(v[tail].mean()) if tail.sum() else np.nan
    s["joined"] = int(len(jj))
    # nginx's own time distribution (in-system, all requests)
    if len(jj):
        s["nginx_p99"] = float(np.percentile(parts["nginx"], 99))
        s["nginx_mean"] = float(parts["nginx"].mean())

    # queue: entry (exact, all requests)
    qrows, ts = [], {}
    grid, eq = T.entry_series(req[(req["sched_us"] >= w0 - 30_000_000) & (req["sched_us"] < w1)], acc, w0, w1)
    for k, v in eq.items():
        qrows.append({"service": "entry", "metric": k, "mean": float(v.mean()), "p99": float(np.percentile(v, 99)),
                      "max": float(v.max())})
        ts[("entry", k)] = v
    # queue: per service from spans
    if (run / "spans.json.gz").exists() and a["sampling"] > 0:
        df = T.annotate(T.load_spans(run))
        full = T.complete_traces(df)
        s["traces"] = int(df["trace"].nunique())
        s["traces_complete"] = len(full)
        g2, q = T.queue_series(df, w0, w1, a["sampling"])
        for (svc, m), v in q.items():
            qrows.append({"service": svc, "metric": m, "mean": float(v.mean()), "p99": float(np.percentile(v, 99)),
                          "max": float(v.max())})
            ts[(svc, m)] = v
        # waiting time to enter each service (client start -> server start), per call
        rpc = df[df["kind"] == "rpc_client"]
        srv = df.set_index("span")
        wait = (srv.loc[rpc["server_child"], "start"].to_numpy() - rpc["start"].to_numpy()) / 1e3
        wt = pd.DataFrame({"callee": rpc["callee"].to_numpy(), "wait_ms": wait,
                           "t": rpc["start"].to_numpy()})
        wt = wt[(wt["t"] >= w0) & (wt["t"] < w1)]
        s["entry_wait"] = {c: {"mean": float(g["wait_ms"].mean()), "p99": float(np.percentile(g["wait_ms"], 99)),
                               "calls_per_s": float(len(g) / win_s / a["sampling"])}
                           for c, g in wt.groupby("callee")}
        # server span durations per service
        sv = df[df["kind"] == "server"]
        sv = sv[(sv["start"] >= w0) & (sv["start"] < w1)]
        s["server_ms"] = {c: {"mean": float(((g["end"] - g["start"]) / 1e3).mean()),
                              "p99": float(np.percentile((g["end"] - g["start"]) / 1e3, 99))}
                          for c, g in sv.groupby("service")}
        cp = T.critical_paths(df, full)
        if len(cp):
            cp = cp[(cp["root_start"] >= w0) & (cp["root_start"] < w1)]
            cp.to_csv(pdir / "cp.csv", index=False)
    pd.DataFrame(qrows).to_csv(pdir / "queue.csv", index=False)
    # 100 ms means for time series
    if ts:
        k = 100
        tsd = {"t_s": (grid[: len(grid) // k * k].reshape(-1, k)[:, 0] - w0) / 1e6}
        for (svc, m), v in ts.items():
            tsd[f"{svc}|{m}"] = v[: len(v) // k * k].reshape(-1, k).mean(axis=1)
        pd.DataFrame(tsd).to_csv(pdir / "queue_ts.csv.gz", index=False)
    s["cpu"] = cpu_table(run, w0, w1)
    s["steal"] = steal_table(run, w0, w1)
    s["counts_before"] = meta.get("counts_before")
    s["counts_after"] = meta.get("counts_after")
    (pdir / "summary.json").write_text(json.dumps(s, indent=1, default=float))
    return s


def flat(s):
    """summary.json -> one flat row (nested dicts as service__key columns)."""
    row = {k: v for k, v in s.items() if not isinstance(v, dict)}
    for k in ("cpu", "entry_wait", "server_ms"):
        for svc, d in (s.get(k) or {}).items():
            for kk, vv in d.items():
                row[f"{k}:{svc}:{kk}"] = vv
    st = s.get("steal") or {}
    if st:
        row["steal_max"] = max(v["steal"] for v in st.values())
        row["steal_mean"] = float(np.mean([v["steal"] for v in st.values()]))
    for k in ("counts_before", "counts_after"):
        for kk, vv in (s.get(k) or {}).items():
            row[f"{k}:{kk}"] = vv
    return row


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["process", "table"])
    p.add_argument("runs", nargs="+")
    p.add_argument("--out")
    p.add_argument("--force", action="store_true")
    a = p.parse_args()
    rows = []
    for r in a.runs:
        r = Path(r)
        if not (r / "meta.json").exists():
            continue
        try:
            s = process_run(r, force=a.force)
            rows.append(flat(s))
            print(f"{r}: rate {s['rate']} ok {s['ok_rps']:.1f}/s p50 {s['p50']:.2f} p99 {s['p99']:.2f} "
                  f"stable {s['stable']}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"{r}: ERROR {e!r}", flush=True)
    if a.cmd == "table" and a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows).to_csv(a.out, index=False)
        print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
