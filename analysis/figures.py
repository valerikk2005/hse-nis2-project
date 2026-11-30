#!/usr/bin/env python3
"""Figures for docs/experiments.md from processed runs (analysis/report.py process ...).

  python3 analysis/figures.py --runs 'results/main/*' --out docs/img [--variants baseline]

Each figure is a static PNG. Colors: the validated categorical palette of the dataviz
reference (light mode), in fixed order; identity is also given by labels or legends.
"""
import argparse
import glob
import json
from pathlib import Path

import logging

import matplotlib

matplotlib.use("Agg")
logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)  # fallback font on servers without Helvetica
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
OTHER = "#b5b3ab"
INK, INK2, MUTED, GRID, AXIS, SURFACE = "#191919", "#666666", "#898781", "#e1e0d9", "#c3c2b7", "#ffffff"
plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "axes.edgecolor": AXIS, "axes.labelcolor": INK2, "axes.titlecolor": INK,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
    "axes.spines.top": False, "axes.spines.right": False,
    "xtick.color": MUTED, "ytick.color": MUTED, "text.color": INK,
    "lines.linewidth": 2, "lines.markersize": 5, "legend.frameon": False,
    "font.family": ["Helvetica", "Arial", "DejaVu Sans"], "font.size": 10,
    "axes.titlesize": 11, "axes.titleweight": "bold", "axes.titlelocation": "left",
})


def finish(fig, path, title=None, note=None):
    if title:
        fig.suptitle(title, x=0.01, ha="left", fontsize=12, fontweight="bold", color=INK)
    if note:
        fig.text(0.01, 0.005, note, ha="left", va="bottom", fontsize=8, color=MUTED)
    fig.tight_layout(rect=(0, 0.03 if note else 0, 1, 1))
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print("wrote", path)


def load(pattern):
    rows = []
    for d in sorted(glob.glob(pattern)):
        p = Path(d) / "processed" / "summary.json"
        if p.exists():
            s = json.loads(p.read_text())
            s["dir"] = str(Path(d))
            rows.append(s)
    return rows


def frame(rows):
    keep = [k for k, v in rows[0].items() if not isinstance(v, (dict, list))] if rows else []
    return pd.DataFrame([{k: r.get(k) for k in keep} for r in rows])


def spread(df, col, by="rate"):
    g = df.groupby(by)[col]
    return g.median(), g.min(), g.max(), g.size()


# ------------------------------------------------------------------ figures

def fig_latency(df, out, name, title):
    fig, ax = plt.subplots(figsize=(7, 4.4))
    for (col, lbl), c in zip([("p50", "p50"), ("mean", "mean"), ("p95", "p95"), ("p99", "p99")], SERIES):
        med, lo, hi, n = spread(df, col)
        ax.plot(med.index, med.values, marker="o", color=c, label=lbl)
        if n.max() > 1:
            ax.fill_between(med.index, lo.values, hi.values, color=c, alpha=0.15, lw=0)
    unstable = df[~df["stable"].astype(bool)]["rate"].unique()
    for r in unstable:
        ax.axvline(r, color=AXIS, lw=1, ls=":")
    ax.set_yscale("log")
    ax.set_xlabel("offered load, req/s")
    ax.set_ylabel("latency (wrk2, from send), ms — log")
    ax.legend(loc="upper left")
    finish(fig, out / f"{name}.png", title,
           f"median over repeats, band = min–max (n={int(df.groupby('rate').size().max())}); dotted = unstable step")


def fig_tail_ratio(df, out, name, title, base_rate=None):
    """H(λ) = (p99/mean)(λ) / (p99/mean)(L0), per seed against the same seed at L0."""
    base_rate = base_rate or df["rate"].min()
    fig, ax = plt.subplots(figsize=(7, 4.2))
    base = df[df["rate"] == base_rate].set_index("seed")
    rows = []
    for _, r in df.iterrows():
        if r["seed"] in base.index:
            b = base.loc[r["seed"]]
            b = b.iloc[0] if isinstance(b, pd.DataFrame) else b
            rows.append({"rate": r["rate"], "seed": r["seed"], "H": r["p99_mean"] / b["p99_mean"],
                         "lo": r["p99_mean_lo"] / b["p99_mean_hi"], "hi": r["p99_mean_hi"] / b["p99_mean_lo"],
                         "G_p99": r["p99"] / b["p99"], "G_mean": r["mean"] / b["mean"], "stable": r["stable"]})
    h = pd.DataFrame(rows)
    for i, (seed, g) in enumerate(h.groupby("seed")):
        g = g.sort_values("rate")
        ax.errorbar(g["rate"] + (i - 1) * 4, g["H"], yerr=[g["H"] - g["lo"], g["hi"] - g["H"]],
                    marker="o", color=SERIES[i % 8], lw=1.5, capsize=2, label=f"seed {seed}")
    ax.axhline(1, color=INK2, lw=1)
    ax.set_xlabel("offered load, req/s")
    ax.set_ylabel("H = (p99/mean) / (p99/mean at lowest load)")
    ax.legend(loc="upper left")
    finish(fig, out / f"{name}.png", title,
           "bars: conservative 95 % interval from 10-s block bootstrap of both runs (ratio of interval ends)")
    return h


def fig_growth(df, out, name, title):
    base = df[df["rate"] == df["rate"].min()].groupby("seed")[["mean", "p99"]].first()
    fig, ax = plt.subplots(figsize=(7, 4.2))
    for (col, lbl), c in zip([("mean", "mean"), ("p99", "p99")], SERIES[1:3]):
        d = df.copy()
        d["g"] = d.apply(lambda r: r[col] / base.loc[r["seed"], col] if r["seed"] in base.index else np.nan, axis=1)
        med, lo, hi, n = spread(d, "g")
        ax.plot(med.index, med.values, marker="o", color=c, label=f"{lbl} / {lbl} at lowest load")
        ax.fill_between(med.index, lo.values, hi.values, color=c, alpha=0.15, lw=0)
    ax.axhline(1, color=INK2, lw=1)
    ax.set_yscale("log")
    ax.set_xlabel("offered load, req/s")
    ax.set_ylabel("growth factor — log")
    ax.legend(loc="upper left")
    finish(fig, out / f"{name}.png", title, "same seed at the lowest load as the base; median and min–max over seeds")


def fig_throughput(df, out, name, title):
    fig, ax = plt.subplots(figsize=(6.4, 4.2))
    med, lo, hi, n = spread(df, "ok_rps")
    ax.plot(med.index, med.index, color=AXIS, lw=1, ls="--", label="offered")
    ax.plot(med.index, med.values, marker="o", color=SERIES[0], label="scheduled in the window and answered 2xx")
    ax.fill_between(med.index, lo.values, hi.values, color=SERIES[0], alpha=0.15, lw=0)
    if "done_rps" in df:
        med, lo, hi, n = spread(df, "done_rps")
        ax.plot(med.index, med.values, marker="s", color=SERIES[1], label="2xx responses received in the window")
        ax.fill_between(med.index, lo.values, hi.values, color=SERIES[1], alpha=0.15, lw=0)
    ax.set_xlabel("offered load, req/s")
    ax.set_ylabel("req/s")
    ax.legend(loc="upper left")
    finish(fig, out / f"{name}.png", title)


def queue_frame(rows):
    out = []
    for r in rows:
        p = Path(r["dir"]) / "processed" / "queue.csv"
        if p.exists():
            q = pd.read_csv(p)
            q["rate"], q["seed"], q["tag"] = r["rate"], r["seed"], r.get("tag", "")
            out.append(q)
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def fig_queue_vs_load(q, out, name, title, metric="Q_wait", stat="mean", top=6, ylabel=None):
    d = q[q["metric"] == metric]
    if d.empty:
        return
    piv = d.groupby(["service", "rate"])[stat].median().unstack(0)
    order = piv.max().sort_values(ascending=False).index.tolist()
    fig, ax = plt.subplots(figsize=(7.2, 4.4))
    for i, svc in enumerate(order[:top]):
        ax.plot(piv.index, piv[svc], marker="o", color=SERIES[i], label=svc)
    if len(order) > top:
        ax.plot(piv.index, piv[order[top:]].sum(axis=1), marker="o", color=OTHER, label=f"other {len(order) - top} (sum)")
    ax.set_xlabel("offered load, req/s")
    ax.set_ylabel(ylabel or f"{metric}, {stat} over time (requests)")
    ax.set_yscale("symlog", linthresh=0.01)
    ax.legend(loc="upper left", fontsize=8)
    finish(fig, out / f"{name}.png", title, "median over repeats; per-service counts from sampled spans scaled by 1/sampling")


def fig_queue_ts(run_dir, out, name, title, services=None, metric="Q_wait"):
    p = Path(run_dir) / "processed" / "queue_ts.csv.gz"
    if not p.exists():
        return
    ts = pd.read_csv(p)
    cols = [c for c in ts.columns if c.endswith(f"|{metric}")]
    if services:
        cols = [c for c in cols if c.split("|")[0] in services]
    cols = sorted(cols, key=lambda c: -ts[c].mean())[:6]
    ent = [c for c in ("entry|Q_conn", "entry|N_nginx", "entry|Q_client") if c in ts.columns]
    fig, axes = plt.subplots(2, 1, figsize=(8, 5.6), sharex=True)
    for i, c in enumerate(ent):
        axes[0].plot(ts["t_s"], ts[c], color=SERIES[i], lw=1.2, label=c.split("|")[1])
    axes[0].set_ylabel("requests (all, exact)")
    axes[0].legend(loc="upper left", fontsize=8)
    axes[0].set_title("entry: waiting before nginx / in nginx / inside wrk2")
    for i, c in enumerate(cols):
        axes[1].plot(ts["t_s"], ts[c].rolling(10, min_periods=1).mean(), color=SERIES[i], lw=1.2, label=c.split("|")[0])
    axes[1].set_ylabel(f"{metric} (1 s rolling, scaled)")
    axes[1].set_xlabel("time in the measurement window, s")
    axes[1].legend(loc="upper left", fontsize=8)
    axes[1].set_title(f"per service: {metric}")
    finish(fig, out / f"{name}.png", title)


def fig_cpu(rows, out, name, title, key="cpu_cores", ylabel="CPU, cores", top=7):
    recs = []
    for r in rows:
        for svc, d in (r.get("cpu") or {}).items():
            recs.append({"service": svc, "rate": r["rate"], "v": d.get(key, np.nan)})
    d = pd.DataFrame(recs)
    if d.empty:
        return
    obs = {"otel-collector", "jaeger", "cadvisor", "prometheus", "grafana", "loadgen"}
    d = d[~d["service"].isin(obs)]
    piv = d.groupby(["service", "rate"])["v"].median().unstack(0)
    order = piv.max().sort_values(ascending=False).index.tolist()
    fig, ax = plt.subplots(figsize=(7.2, 4.4))
    for i, svc in enumerate(order[:top]):
        ax.plot(piv.index, piv[svc], marker="o", color=SERIES[i], label=svc)
    if len(order) > top:
        ax.plot(piv.index, piv[order[top:]].sum(axis=1), marker="o", color=OTHER, label=f"other {len(order) - top} (sum)")
    ax.set_xlabel("offered load, req/s")
    ax.set_ylabel(ylabel)
    ax.legend(loc="upper left", fontsize=8)
    finish(fig, out / f"{name}.png", title)


def cp_frame(rows):
    out = []
    for r in rows:
        p = Path(r["dir"]) / "processed" / "cp.csv"
        if p.exists():
            c = pd.read_csv(p)
            c["rate"], c["seed"], c["tag"] = r["rate"], r["seed"], r.get("tag", "")
            out.append(c)
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


CP_GROUPS = ["nginx-thrift", "compose-post-service", "text-service",
             "RPC: waiting to enter the callee", "RPC: response back + caller wake-up",
             "MongoDB", "Redis", "other services"]


def cp_group(c):
    if c.endswith("(rpc in)"):
        return "RPC: waiting to enter the callee"
    if c.endswith("(rpc back)"):
        return "RPC: response back + caller wake-up"
    if c.endswith("-mongodb"):
        return "MongoDB"
    if c.endswith("-redis"):
        return "Redis"
    return c if c in CP_GROUPS else "other services"


def fig_cp(cp, out, name, title, top=7):
    if cp.empty:
        return
    meta = {"trace", "root_start", "wrk_id", "rate", "seed", "tag", "total", "phase1_blocking"}
    raw = [c for c in cp.columns if c not in meta and not c.startswith("slack_")]
    cp = cp.fillna({c: 0 for c in raw})
    for g in CP_GROUPS:
        cols = [c for c in raw if cp_group(c) == g]
        cp[g] = cp[cols].sum(axis=1) if cols else 0.0
    comps = CP_GROUPS
    rows = []
    for rate, g in cp.groupby("rate"):
        q40, q60, q99 = g["total"].quantile([0.4, 0.6, 0.99])
        for sub, gg in (("median (p40–p60)", g[(g["total"] >= q40) & (g["total"] <= q60)]),
                        ("tail (≥ p99)", g[g["total"] >= q99])):
            rows.append({"rate": rate, "subset": sub, "n": len(gg), **(gg[comps].mean() / 1e3).to_dict()})
    t = pd.DataFrame(rows)
    shown = comps[:top]
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.6), sharey=True)
    for ax, sub in zip(axes, ["median (p40–p60)", "tail (≥ p99)"]):
        d = t[t["subset"] == sub].set_index("rate")
        tot = d[comps].sum(axis=1)
        x = np.arange(len(d))
        bottom = np.zeros(len(d))
        for i, c in enumerate(shown):
            v = (d[c] / tot * 100).to_numpy()
            ax.bar(x, v, bottom=bottom, color=SERIES[i] if c != "other services" else OTHER, width=0.7,
                   label=c, edgecolor=SURFACE, linewidth=1)
            bottom += v
        rest = [c for c in comps if c not in shown]
        if rest:
            v = (d[rest].sum(axis=1) / tot * 100).to_numpy()
            ax.bar(x, v, bottom=bottom, color=OTHER, width=0.7, label="other", edgecolor=SURFACE, linewidth=1)
        for xi, tt in zip(x, tot):
            ax.text(xi, 101, f"{tt:.3g}", ha="center", va="bottom", fontsize=7, color=INK2)
        ax.set_xticks(x, [f"{int(r)}" for r in d.index])
        ax.set_ylim(0, 108)
        ax.set_title(f"{sub} traces")
        ax.set_xlabel("offered load, req/s")
    axes[0].set_ylabel("share of the critical path, % (mean ms above the bar)")
    h, l = axes[1].get_legend_handles_labels()
    axes[1].legend(h[::-1], l[::-1], loc="upper left", bbox_to_anchor=(1.01, 1), fontsize=8)
    finish(fig, out / f"{name}.png", title, "critical path from the end of the root span back; segments add up to the root's duration; mean over traces of all repeats")
    return t


def fig_entry(df, out, name, title):
    fig, ax = plt.subplots(figsize=(7.4, 4.4))
    parts = [("entry_send_lag_tailmean", "inside wrk2 (send lag)"), ("entry_before_nginx_tailmean", "before nginx starts it"),
             ("entry_nginx_tailmean", "in nginx and below"), ("entry_after_nginx_tailmean", "after nginx, until read")]
    g = df.groupby("rate")[[p for p, _ in parts]].median().fillna(0)
    tot = g.sum(axis=1)
    x = np.arange(len(g))
    bottom = np.zeros(len(g))
    for i, (p, lbl) in enumerate(parts):
        v = (g[p] / tot * 100).to_numpy()
        ax.bar(x, v, bottom=bottom, color=SERIES[i], width=0.7, label=lbl, edgecolor=SURFACE, linewidth=1)
        bottom += v
    for xi, tt in zip(x, tot):
        ax.text(xi, 101, f"{tt:.3g}", ha="center", va="bottom", fontsize=7, color=INK2)
    ax.set_xticks(x, [str(int(r)) for r in g.index])
    ax.set_ylim(0, 108)
    ax.set_xlabel("offered load, req/s")
    ax.set_ylabel("share of time, % (mean ms above the bar)")
    h, l = ax.get_legend_handles_labels()
    ax.legend(h[::-1], l[::-1], loc="upper left", bbox_to_anchor=(1.01, 1), fontsize=8)
    finish(fig, out / f"{name}.png", title,
           "slowest 1 % of each run by latency (send to response); wrk2 log joined with the nginx access log by X-Request-Id; "
           "nginx times have 1 ms resolution")

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--runs", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--prefix", default="")
    p.add_argument("--title", default="")
    a = p.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = load(a.runs)
    df = frame(rows)
    pre = a.prefix
    fig_latency(df, out, f"{pre}latency", f"{a.title} latency vs offered load")
    fig_growth(df, out, f"{pre}growth", f"{a.title} growth relative to the lowest load")
    h = fig_tail_ratio(df, out, f"{pre}tail_ratio", f"{a.title} tail-to-mean ratio relative to the lowest load")
    h.to_csv(out / f"{pre}tail_ratio.csv", index=False)
    fig_throughput(df, out, f"{pre}throughput", f"{a.title} throughput")
    q = queue_frame(rows)
    fig_queue_vs_load(q, out, f"{pre}queue_wait", f"{a.title} requests waiting to enter each service", "Q_wait")
    fig_queue_vs_load(q, out, f"{pre}queue_own", f"{a.title} requests in own work of each service", "N_own")
    fig_cpu(rows, out, f"{pre}cpu", f"{a.title} CPU by container")
    fig_cpu(rows, out, f"{pre}runq", f"{a.title} threads waiting for CPU (schedstat)", "runq_wait",
            "average threads waiting for CPU")
    cp = cp_frame(rows)
    t = fig_cp(cp, out, f"{pre}critical_path", f"{a.title} critical path: median vs tail traces")
    if t is not None:
        t.to_csv(out / f"{pre}critical_path.csv", index=False)
    fig_entry(df, out, f"{pre}entry", f"{a.title} where the slowest 1 % spend their time")
    df.to_csv(out / f"{pre}runs.csv", index=False)


if __name__ == "__main__":
    main()


# ------------------------------------------------------------------ one request

def fig_trace(run_dir, out, name, title, quantile=0.5):
    """Gantt chart of one sampled request (trace closest to the given quantile of root duration):
    every span as a bar in tree order; for RPCs the part between the client span start and the
    server span start (waiting to enter the callee) is drawn separately; critical-path spans
    are outlined."""
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
    import traces as T
    run = Path(run_dir)
    meta = json.loads((run / "meta.json").read_text())
    w0, w1 = (int(x * 1e6) for x in meta["window"])
    df = T.annotate(T.load_spans(run))
    full = T.complete_traces(df)
    roots = df[(df["parent"] == "") & df["trace"].isin(full) & (df["start"] >= w0) & (df["start"] < w1)].copy()
    roots["dur"] = roots["end"] - roots["start"]
    target = roots["dur"].quantile(quantile)
    tr = roots.iloc[(roots["dur"] - target).abs().argsort().iloc[0]]["trace"]
    g = df[df["trace"] == tr].copy()
    by = {r.span: r for r in g.itertuples()}
    kids = {}
    for r in g.itertuples():
        kids.setdefault(r.parent, []).append(r)
    order = []

    def walk(r, depth):
        order.append((r, depth))
        for c in sorted(kids.get(r.span, []), key=lambda c: c.start):
            walk(c, depth + 1)
    root = [r for r in g.itertuples() if r.parent not in by][0]
    walk(root, 0)
    # critical path membership: re-run the walk and collect spans that contribute
    on_cp = set()

    def cp(r, bound):
        t = min(bound, r.end)
        on_cp.add(r.span)
        for c in sorted(kids.get(r.span, []), key=lambda c: c.end, reverse=True):
            if c.start >= t:
                continue
            cp(c, min(c.end, t))
            t = max(c.start, r.start)
            if t <= r.start:
                break
    cp(root, root.end)
    t0 = root.start
    fig, ax = plt.subplots(figsize=(12, 0.28 * len(order) + 1.4))
    labels = []
    for i, (r, depth) in enumerate(order):
        y = len(order) - 1 - i
        s, e = (r.start - t0) / 1e3, (r.end - t0) / 1e3
        color = {"server": SERIES[0], "rpc_client": SERIES[1], "db_client": SERIES[2]}.get(r.kind, OTHER)
        ax.barh(y, e - s, left=s, height=0.62, color=color,
                edgecolor=INK if r.span in on_cp else SURFACE, linewidth=1.2 if r.span in on_cp else 0.5)
        if r.kind == "rpc_client" and r.server_child in by:
            ws = (by[r.server_child].start - t0) / 1e3
            ax.barh(y, ws - s, left=s, height=0.62, color=SERIES[3], edgecolor="none")
            we = (by[r.server_child].end - t0) / 1e3
            ax.barh(y, e - we, left=we, height=0.62, color=SERIES[4], edgecolor="none")
        labels.append("  " * depth + f"{r.service.replace('-service', '')}: {r.name}")
    ax.set_yticks(range(len(order)), labels[::-1], fontsize=7)
    ax.set_xlabel("ms from the start of the request at nginx")
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=SERIES[0], label="server span (handler)"),
                       Patch(color=SERIES[1], label="RPC client span"),
                       Patch(color=SERIES[3], label="RPC: waiting to enter the callee"),
                       Patch(color=SERIES[4], label="RPC: response back + caller wake-up"),
                       Patch(color=SERIES[2], label="database call"),
                       Patch(facecolor=SURFACE, edgecolor=INK, label="on the critical path")],
              loc="upper left", bbox_to_anchor=(1.01, 1), fontsize=7)
    ax.grid(axis="y", visible=False)
    finish(fig, out / f"{name}.png", title,
           f"run {run.name}, trace {tr[-8:]}, duration {(root.end - root.start) / 1e3:.2f} ms "
           f"(the q={quantile} trace of the window)")


# ------------------------------------------------------------------ causal check

CFG_ORDER = ["A-baseline", "B-compose-post", "C-control-unique-id", "D-pool"]
CFG_LABEL = {"A-baseline": "A baseline", "B-compose-post": "B +core compose-post",
             "C-control-unique-id": "C +core unique-id (control)", "D-pool": "D +core whole pool"}


def causal_table(rows):
    recs = []
    for r in rows:
        cpu = r.get("cpu") or {}
        obs = {"otel-collector", "jaeger", "cadvisor", "prometheus", "grafana", "loadgen"}
        rec = {"cfg": r.get("tag"), "rate": r["rate"], "seed": r["seed"], "p99": r["p99"], "mean": r["mean"],
               "p50": r["p50"], "p99_lo": r["p99_lo"], "p99_hi": r["p99_hi"], "stable": r["stable"],
               "done_rps": r.get("done_rps"), "backlog_slope": r["backlog_slope"],
               "app_cpu": sum(v["cpu_cores"] for k, v in cpu.items() if k not in obs),
               "cp_cpu": cpu.get("compose-post-service", {}).get("cpu_cores"),
               "cp_runq": cpu.get("compose-post-service", {}).get("runq_wait"),
               "uid_runq": cpu.get("unique-id-service", {}).get("runq_wait"),
               "text_runq": cpu.get("text-service", {}).get("runq_wait")}
        p = Path(r["dir"]) / "processed" / "cp.csv"
        if p.exists():
            c = pd.read_csv(p)
            tail = c[c["total"] >= c["total"].quantile(0.99)]
            comps = [x for x in c.columns if x not in ("trace", "root_start", "wrk_id", "total", "phase1_blocking")
                     and not x.startswith("slack_")]
            rec["cp_tail_ms"] = float(tail["total"].mean() / 1e3)
            rec["cp_tail_compose_share"] = float(tail["compose-post-service"].fillna(0).sum() / tail["total"].sum())
            rec["phase1_tail_uid"] = float((tail["phase1_blocking"] == "unique_id").mean())
        recs.append(rec)
    return pd.DataFrame(recs)


def fig_causal(t, out, name, title):
    rates = sorted(t["rate"].unique())
    fig, axes = plt.subplots(1, len(rates), figsize=(5.6 * len(rates), 4.4), squeeze=False)
    for ax, rate in zip(axes[0], rates):
        d = t[t["rate"] == rate]
        for i, cfg in enumerate(CFG_ORDER):
            g = d[d["cfg"] == cfg]
            if g.empty:
                continue
            ax.scatter(np.full(len(g), i) + np.linspace(-0.12, 0.12, len(g)), g["p99"], s=40,
                       color=SERIES[i], edgecolor=SURFACE, linewidth=1.5, zorder=3,
                       marker="o")
            un = g[~g["stable"].astype(bool)]
            if len(un):
                ax.scatter(np.full(len(un), i) + 0.25, un["p99"], s=40, marker="x", color=INK2, zorder=4)
            ax.hlines(g["p99"].median(), i - 0.25, i + 0.25, color=SERIES[i], lw=2)
        ax.set_yscale("log")
        ax.set_xticks(range(len(CFG_ORDER)), [CFG_LABEL[c].replace(" ", "\n", 1) for c in CFG_ORDER], fontsize=8)
        ax.set_title(f"{rate} req/s")
        ax.set_ylabel("p99, ms — log")
        ax.grid(axis="x", visible=False)
    finish(fig, out / f"{name}.png", title, "dots: seeds 101/202/303, bar: median; x next to a dot: unstable step (queue grows)")
