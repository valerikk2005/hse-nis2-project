#!/usr/bin/env python3
"""Writes the JSON plans of the main campaigns, given K = the highest stable rate of the pilot.

  python3 experiments/make_plans.py --k 1200 --sampling 0.2 --out experiments/plans

Plans (each run restores the prefilled snapshot first):
  main      baseline: 9 rates (fractions of K) x 3 seeds, 60 s warm-up, 300 s window
  conns     25 and 400 connections at 0.5, 0.9, 1.1 K (100 is in main), 120 s window
  dbgrowth  0.5 K right after a 1.1 K run on the grown database, vs the fresh one in main
  causal    CPU sets: baseline / +core 2 for each candidate / +core 2 for a control service /
            +core 2 for the whole pool, at 0.9, 1.0, 1.1 K x 3 seeds, 180 s window
  fanout    authors drawn proportionally to their follower count, 0.5, 0.9, 1.0 K x 2 seeds
Order: shuffled within each repeat (fixed shuffle seed), so that slow drift of the VM does
not line up with the rate or the configuration.
"""
import argparse
import json
import random
from pathlib import Path

POOL = "0,1,4,5"
POOL_PLUS = "0,1,4,5,2,6"  # + physical core 2 (vCPU 2 and its hyperthread 6), idle otherwise
SEEDS = [101, 202, 303]


def r(k, f):
    return int(round(k * f / 10.0) * 10)


def shuffled(items, seed):
    items = list(items)
    random.Random(seed).shuffle(items)
    return items


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--k", type=int, required=True, help="reference rate for the auxiliary plans")
    p.add_argument("--rates", required=True, help="rates of the main series")
    p.add_argument("--causal-rates", required=True)
    p.add_argument("--warmup", type=int, default=30)
    p.add_argument("--window", type=int, default=120)
    p.add_argument("--sampling", type=float, default=0.2)
    p.add_argument("--candidates", default="compose-post-service")
    p.add_argument("--control", default="unique-id-service")
    p.add_argument("--out", default="experiments/plans")
    a = p.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    k = a.k
    common = {"sampling": a.sampling, "conns": 100, "app_cpus": POOL}

    timing = {"warmup": a.warmup, "window": a.window, "drain": 15}
    rates = [int(x) for x in a.rates.split(",")]
    runs = []
    for i, seed in enumerate(SEEDS):
        for rate in shuffled(rates, 1000 + i):
            runs.append({"out": f"results/main/r{rate:05d}-s{seed}", "rate": rate, "seed": seed})
    json.dump({"name": "main", "defaults": {**common, **timing}, "runs": runs},
              open(out / "main.json", "w"), indent=1)

    runs = []
    for i, seed in enumerate(SEEDS[:1]):
        for conns in (25, 400):
            for f in (0.5, 1.1):
                runs.append({"out": f"results/conns/c{conns:04d}-r{r(k, f):05d}-s{seed}", "rate": r(k, f),
                             "seed": seed, "conns": conns})
    json.dump({"name": "conns", "defaults": {**common, **timing},
               "runs": shuffled(runs, 7)}, open(out / "conns.json", "w"), indent=1)

    runs = []
    for seed in SEEDS[:1]:
        runs.append({"out": f"results/dbgrowth/grow-r{r(k, 1.1):05d}-s{seed}", "rate": r(k, 1.1), "seed": seed})
        runs.append({"out": f"results/dbgrowth/grown-r{r(k, 0.5):05d}-s{seed}", "rate": r(k, 0.5), "seed": seed,
                     "snapshot": ""})
    json.dump({"name": "dbgrowth", "defaults": {**common, **timing}, "runs": runs},
              open(out / "dbgrowth.json", "w"), indent=1)

    configs = {"A-baseline": []}
    for c in a.candidates.split(","):
        configs[f"B-{c.removesuffix('-service')}"] = [f"{c}={POOL_PLUS}"]
    configs[f"C-control-{a.control.removesuffix('-service')}"] = [f"{a.control}={POOL_PLUS}"]
    configs["D-pool"] = []
    runs = []
    for i, seed in enumerate(SEEDS):
        cells = [(cfg, rate) for cfg in configs for rate in [int(x) for x in a.causal_rates.split(",")]]
        for cfg, rate in shuffled(cells, 2000 + i):
            run = {"out": f"results/causal/{cfg}-r{rate:05d}-s{seed}", "rate": rate, "seed": seed,
                   "tag": cfg, "cpuset": configs[cfg]}
            if cfg == "D-pool":
                run["app_cpus"] = POOL_PLUS
            runs.append(run)
    json.dump({"name": "causal", "defaults": {**common, **timing}, "runs": runs},
              open(out / "causal.json", "w"), indent=1)

    runs = []
    for i, seed in enumerate(SEEDS[:2]):
        for f in shuffled((0.5, 1.0), 3000 + i):
            runs.append({"out": f"results/fanout/r{r(k, f):05d}-s{seed}", "rate": r(k, f), "seed": seed,
                         "author_dist": "degree", "tag": "fanout"})
    json.dump({"name": "fanout", "defaults": {**common, **timing}, "runs": runs},
              open(out / "fanout.json", "w"), indent=1)
    for n in ("main", "conns", "dbgrowth", "causal", "fanout"):
        print(n, len(json.load(open(out / f"{n}.json"))["runs"]), "runs")


if __name__ == "__main__":
    main()
