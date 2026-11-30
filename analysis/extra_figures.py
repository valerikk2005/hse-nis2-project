#!/usr/bin/env python3
"""The figures and tables of docs/experiments.md that figures.py main() does not draw:
single-request traces, queue time series, the causal-check table and figure, the demo figures.

  python3 analysis/extra_figures.py            # after `analysis/report.py process` of the runs

Needs the processed/ caches of the runs (cp.csv for the causal table, spans.json.gz for the
traces): see nis/results.md for where the raw spans are kept.
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analysis"))
import figures as F  # noqa: E402


def main():
    out = ROOT / "docs" / "img"
    main_run = str(ROOT / "results/main/r01000-s101")
    F.fig_trace(main_run, out, "trace_median", "One request at 1000 req/s: the median trace", 0.5)
    F.fig_trace(main_run, out, "trace_p99", "One request at 1000 req/s: a p99 trace", 0.99)
    for r in (700, 1000, 1200, 1300):
        F.fig_queue_ts(str(ROOT / f"results/main/r{r:05d}-s101"), out, f"queue_ts_r{r:05d}",
                       f"Requests in queue at each moment, {r} req/s (seed 101)")

    t = F.causal_table(F.load(str(ROOT / "results/causal/*")))
    t.to_csv(out / "causal_table.csv", index=False)
    F.fig_causal(t, out, "causal_p99", "Causal check: p99 by configuration")

    demo = ROOT / "results/demo"
    run = str(demo / "r00300-s101")
    F.fig_trace(run, demo, "trace_p99", "One request at 300 req/s (p99 trace)", 0.99)
    F.fig_queue_ts(run, demo, "queue_ts", "Requests waiting to enter each service, 300 req/s")
    shutil.copy(demo / "trace_p99.png", out / "demo_trace_p99.png")
    shutil.copy(demo / "queue_ts.png", out / "demo_queue_ts.png")


if __name__ == "__main__":
    main()
