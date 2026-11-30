#!/usr/bin/env python3
"""Checks of the patched wrk2 against the reference server (experiments/validate_wrk2.sh).

  python3 analysis/wrk2check.py results/wrk2check --out docs/img

For every case: the schedule (count vs rate x time, inter-arrival times vs exponential, KS test),
latency quantiles from the per-request log vs wrk2's own HdrHistogram output, and the measured
response time vs the configured one. For the M/D/1 cases the mean time in system is compared
with Pollaczek-Khinchine: W = D + rho*D / (2 (1 - rho)).
"""
import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from figures import SERIES, finish, plt  # noqa: E402

UNITS = {"us": 1e-3, "ms": 1.0, "s": 1e3}


def wrk2_quantiles(text):
    out = {}
    for p, v, u in re.findall(r"^\s*(\d+\.\d+)%\s+([\d.]+)(us|ms|s)\s*$", text, re.M):
        out[float(p)] = float(v) * UNITS[u]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rows = []
    md1 = []
    for d in sorted(Path(a.dir).iterdir()):
        if not (d / "case.json").exists():
            continue
        case = json.loads((d / "case.json").read_text())
        req = pd.read_csv(d / "requests.csv.gz")
        t0 = req["sched_us"].min()
        # skip wrk2's first 10 s (connections start staggered) and the last 5 s
        r = req[(req["sched_us"] >= t0 + 10e6) & (req["sched_us"] < t0 + (case["duration"] - 5) * 1e6)]
        dur = (case["duration"] - 15)
        sched = np.sort(r["sched_us"].to_numpy())
        ia = np.diff(sched) / 1e6
        ks = stats.kstest(ia, "expon", args=(0, 1 / case["rate"]))
        ok = r[r["done_us"] > 0]
        lat = (ok["done_us"] - ok["sent_us"]) / 1e3
        q = wrk2_quantiles((d / "wrk2.txt").read_text())
        row = {"case": case["name"], "rate": case["rate"], "scheduled": len(r),
               "expected": case["rate"] * dur, "z_count": (len(r) - case["rate"] * dur) / np.sqrt(case["rate"] * dur),
               "ia_mean_ms": ia.mean() * 1e3, "ia_cv": ia.std() / ia.mean(), "ks_D": ks.statistic, "ks_p": ks.pvalue,
               "unfinished": int((r["done_us"] == 0).sum()),
               "send_lag_mean_ms": ((r["sent_us"] - r["sched_us"]) / 1e3).mean(),
               "send_lag_p99_ms": np.percentile((r["sent_us"] - r["sched_us"]) / 1e3, 99),
               "mean_ms": lat.mean(), "p50_ms": np.percentile(lat, 50), "p99_ms": np.percentile(lat, 99),
               "wrk2_p50_ms": q.get(50.0), "wrk2_p99_ms": q.get(99.0)}
        if case["name"].startswith("mix"):
            row["share_ge_50ms"] = float((lat >= 50).mean())
        if case["name"].startswith("md1"):
            D = 2.0
            rho = case["rate"] * D / 1000
            row["rho"] = rho
            row["pk_mean_ms"] = D + rho * D / (2 * (1 - rho))
            md1.append(row)
        rows.append(row)
    t = pd.DataFrame(rows)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    t.to_csv(out / "wrk2check.csv", index=False)
    with pd.option_context("display.width", 250, "display.max_columns", 40):
        print(t.round(3).to_string(index=False))
    if md1:
        m = pd.DataFrame(md1)
        fig, ax = plt.subplots(figsize=(6.4, 4.2))
        ax.plot(m["rho"], m["pk_mean_ms"], marker="o", color=SERIES[0], label="M/D/1 theory (Pollaczek–Khinchine)")
        # the stub also parses/answers in the same event loop: effective service time D' and a
        # constant c (network, wrk2 timer); fit both by least squares on the four points
        best = None
        for d2 in np.arange(2.0, 2.4, 0.005):
            rho2 = m["rate"] * d2 / 1000
            pk2 = d2 + rho2 * d2 / (2 * (1 - rho2))
            c = float((m["mean_ms"] - pk2).mean())
            err = float(((m["mean_ms"] - pk2 - c) ** 2).sum())
            if best is None or err < best[0]:
                best = (err, d2, c, pk2 + c)
        _, d2, c, fit = best
        m["fit_ms"] = fit
        m.to_csv(out / "wrk2check_md1.csv", index=False)
        print(f"M/D/1 fit: D' = {d2:.3f} ms, constant = {c:.3f} ms; residuals {np.round(m['mean_ms'] - fit, 3).tolist()}")
        ax.plot(m["rho"], fit, marker="o", color=SERIES[2], ls="--",
                label=f"M/D/1 with D' = {d2:.2f} ms + {c:.2f} ms constant (fit)")
        ax.plot(m["rho"], m["mean_ms"], marker="s", color=SERIES[1], label="measured mean (wrk2 log, from send)")
        ax.set_xlabel("utilisation ρ = λD")
        ax.set_ylabel("mean time in system, ms")
        ax.legend(loc="upper left")
        finish(fig, out / "wrk2check_md1.png", "wrk2 against a FIFO server with D = 2 ms",
               "measured includes a constant network/event-loop overhead of the stub")


if __name__ == "__main__":
    main()
