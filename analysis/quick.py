#!/usr/bin/env python3
"""Quick per-run summary from the per-request log (no plots), one line per run directory.

  python3 analysis/quick.py results/pilot/*/

Counts requests *scheduled* in the measurement window; latency = done - sent (what wrk2
reports) and done - sched (from the scheduled send time); unfinished requests count as
censored at the end of the run.
"""
import gzip
import json
import sys
from pathlib import Path

import numpy as np


def load(run):
    meta = json.loads((run / "meta.json").read_text())
    w0, w1 = (x * 1e6 for x in meta["window"])
    rows = np.loadtxt(gzip.open(run / "requests.csv.gz", "rt"), delimiter=",", skiprows=1, dtype=np.int64, ndmin=2)
    sched, sent, done, status = rows[:, 3], rows[:, 4], rows[:, 5], rows[:, 6]
    m = (sched >= w0) & (sched < w1)
    return meta, sched[m], sent[m], done[m], status[m], (w1 - w0) / 1e6


def summary(run):
    meta, sched, sent, done, status, win = load(run)
    ok = (done > 0) & (status >= 200) & (status < 400)
    unfinished = int((done == 0).sum())
    lat = (done[ok] - sent[ok]) / 1e3
    lat_s = (done[ok] - sched[ok]) / 1e3
    rate = meta["args"]["rate"]
    q = lambda x, p: float(np.percentile(x, p)) if len(x) else float("nan")  # noqa: E731
    # backlog trend: scheduled-but-unfinished at 1 s marks across the window
    t = np.arange(sched.min(), sched.max(), 1e6) if len(sched) else np.array([])
    end = np.where(done > 0, done, np.iinfo(np.int64).max)
    backlog = [int(((sched <= x) & (end > x)).sum()) for x in t[::5]]
    slope = float(np.polyfit(np.arange(len(backlog)) * 5, backlog, 1)[0]) if len(backlog) > 3 else 0.0
    return {
        "run": run.name, "rate": rate, "scheduled": len(sched), "ok": int(ok.sum()),
        "non2xx": int(((done > 0) & ~ok).sum()), "unfinished": unfinished,
        "ok_rps": round(ok.sum() / win, 1), "mean": round(float(lat.mean()), 2) if len(lat) else None,
        "p50": round(q(lat, 50), 2), "p99": round(q(lat, 99), 2), "p99_sched": round(q(lat_s, 99), 2),
        "send_lag_p99": round(q((sent - sched) / 1e3, 99), 3), "backlog_slope": round(slope, 2),
        # stable: (almost) every scheduled request answered, the generator kept to the rate
        # (Poisson count within 4 sd of rate * window), and the backlog does not grow
        "gen_ok": bool(abs(len(sched) - rate * win) <= 4 * np.sqrt(rate * win)),
        "stable": bool(ok.sum() >= 0.98 * len(sched) and unfinished == 0 and slope < 0.5
                       and abs(len(sched) - rate * win) <= 4 * np.sqrt(rate * win)),
    }


if __name__ == "__main__":
    for d in sys.argv[1:]:
        try:
            print(json.dumps(summary(Path(d))), flush=True)
        except Exception as e:  # noqa: BLE001
            print(json.dumps({"run": d, "error": str(e)}))
