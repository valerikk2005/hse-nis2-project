#!/usr/bin/env python3
"""Run repeatable Poisson-load measurements with the instrumented DSB wrk2."""

import argparse
from bisect import bisect_left
import csv
import gzip
import json
import math
import os
from pathlib import Path
import random
from resource import RUSAGE_CHILDREN, getrusage
import shutil
from statistics import linear_regression, mean, median
import subprocess
import sys
from time import sleep

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import HOME, SocialNetwork, parse_timeline, seed, timeline_url, write_json


MICROSECOND = 1_000_000


def latency_ms(samples):
    if not samples:
        return None
    ordered = sorted(samples)
    values = {f"p{p}": ordered[math.ceil(p * len(ordered) / 100) - 1] / 1000
              for p in (50, 95, 99)}
    return {"mean": round(mean(ordered) / 1000, 4),
            **{name: round(value, 4) for name, value in values.items()}}


def analyze(folder, rate, warmup, duration):
    lines = (folder / "wrk2.log").read_text().splitlines()
    _, origin_text, wall_text = next(line for line in lines if line.startswith("KT2_WINDOW ")).split()
    origin, wall = int(origin_text), int(wall_text)
    left = origin + warmup * MICROSECOND
    right = left + duration * MICROSECOND
    cohort = {}
    for path in sorted(folder.glob("timing.*.csv*")):
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", newline="") as handle:
            for kind, connection, sequence, planned, timestamp, status in csv.reader(handle):
                key = (int(connection), int(sequence))
                planned, timestamp, status = int(planned), int(timestamp), int(status)
                if kind in {"S", "U"} and left <= planned < right:
                    if key in cohort or (kind == "S" and timestamp < planned):
                        raise ValueError(f"duplicate or invalid send event {key} in {path}")
                    cohort[key] = (planned, timestamp, 0, 0)
                if kind == "R" and key in cohort:
                    planned, sent, finished, _ = cohort[key]
                    if finished or not sent or timestamp < sent or not 100 <= status <= 599:
                        raise ValueError(f"invalid response event {key} in {path}")
                    cohort[key] = (planned, sent, timestamp, status)
    if not cohort:
        raise ValueError(f"no recorded requests in {folder}")

    rows = list(cohort.values())
    sent = [row for row in rows if row[1]]
    completed = [row for row in sent if row[2]]
    success = [row for row in completed if 200 <= row[3] < 300]
    planned_times = sorted(row[0] for row in rows)
    done_times = sorted(row[2] for row in completed)
    pending = []
    for second in range(1, duration + 1):
        boundary = left + second * MICROSECOND
        pending.append(bisect_left(planned_times, boundary) - bisect_left(done_times, boundary))
    slope = linear_regression(range(1, duration + 1), pending).slope if duration > 1 else 0
    sustained = (len(success) >= 0.98 * len(rows) and len(completed) == len(rows)
                 and abs(len(rows) - rate * duration) <= 4 * math.sqrt(rate * duration)
                 and slope < 0.5)
    midpoint = (left + right) // 2
    return {
        "target_rps": rate, "duration_s": duration, "window_start_unix_us": wall + warmup * MICROSECOND,
        "planned": len(rows), "sent": len(sent), "completed": len(completed),
        "success": len(success), "non_2xx": len(completed) - len(success),
        "unsent": len(rows) - len(sent), "unfinished": len(sent) - len(completed),
        "success_rps_scheduled_cohort": round(len(success) / duration, 4),
        "success_rps_in_window": round(sum(row[2] < right for row in success) / duration, 4),
        "latency_ms": latency_ms([end - start for _, start, end, _ in success]),
        "dispatch_delay_ms": latency_ms([start - planned for planned, start, _, _ in sent]),
        "first_half_ms": latency_ms([end - start for planned, start, end, _ in success if planned < midpoint]),
        "second_half_ms": latency_ms([end - start for planned, start, end, _ in success if planned >= midpoint]),
        "pending_at_window_end": pending[-1], "pending_slope_per_s": round(slope, 4),
        "sustained": sustained,
    }


def run_step(wrk, folder, url, rate, warmup, duration, drain, seed_value, extra=(), cpu=(), followers=()):
    folder.mkdir()
    args = [*cpu, str(wrk), "-t", "2", "-c", "100", "-D", "exp", "-L", "-r",
            "-d", f"{warmup + duration + drain}s", "-R", str(rate), *extra, url]
    env = {**os.environ, "KT2_LOG_PREFIX": str(folder / "timing"),
           "KT2_SEED": str(seed_value), "KT2_DRAIN_SEC": str(drain),
           "KT2_FOLLOWERS": ",".join(map(str, followers))}
    write_json(folder / "config.json", {"command": args, "warmup_s": warmup,
              "duration_s": duration, "drain_s": drain, "seed": seed_value, "target_rps": rate})
    before = getrusage(RUSAGE_CHILDREN)
    with (folder / "wrk2.log").open("w") as log:
        subprocess.run(args, env=env, stdout=log, stderr=subprocess.STDOUT, check=True,
                       timeout=warmup + duration + drain + 20)
    after = getrusage(RUSAGE_CHILDREN)
    row = analyze(folder, rate, warmup, duration)
    row.update({"seed": seed_value,
                "wrk2_cpu_s": round(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 3)})
    write_json(folder / "summary.json", row)
    for file in sorted(folder.glob("timing.*.csv")):
        with file.open("rb") as source, gzip.open(str(file) + ".gz", "wb", compresslevel=3) as target:
            shutil.copyfileobj(source, target)
        file.unlink()
    print(json.dumps({"run": folder.name, **row}), flush=True)
    return row


def check_fixture(api, followers, expected):
    for user in followers:
        status, payload = api.request(timeline_url(HOME, user))
        posts = parse_timeline(payload) if status == 200 else []
        if len(posts) != len(expected) or {post["post_id"]: post["text"] for post in posts} != expected:
            raise RuntimeError(f"subscriber timeline {user} changed during a read-only series")


def container_cgroups(project):
    ids = subprocess.check_output(
        ["docker", "ps", "--filter", f"label=com.docker.compose.project={project}", "-q"], text=True,
    ).splitlines()
    if not ids:
        raise RuntimeError(f"no running services for {project}")
    services = {}
    for container in json.loads(subprocess.check_output(["docker", "inspect", *ids], text=True)):
        name = container["Config"]["Labels"]["com.docker.compose.service"]
        pid = container["State"]["Pid"]
        cgroup = next(line[3:] for line in Path(f"/proc/{pid}/cgroup").read_text().splitlines()
                      if line.startswith("0::"))
        services[name] = {"image": container["Image"], "cpuset": container["HostConfig"]["CpusetCpus"],
                          "cpu_stat": str(Path("/sys/fs/cgroup") / cgroup.lstrip("/") / "cpu.stat")}
    return services


def cpu_snapshot(services):
    return {name: {key: int(value) for key, value in
                   (line.split() for line in Path(service["cpu_stat"]).read_text().splitlines())}
            for name, service in services.items()}


def summarize_rates(results, out):
    rates = sorted({row["target_rps"] for row in results})
    reference = {row["seed"]: row["latency_ms"]["p99"] / row["latency_ms"]["mean"]
                 for row in results if row["target_rps"] == rates[0] and row["latency_ms"]}
    grouped = []
    for rate in rates:
        rows = [row for row in results if row["target_rps"] == rate]
        tail = [row["latency_ms"]["p99"] for row in rows if row["latency_ms"]]
        factors = [(row["latency_ms"]["p99"] / row["latency_ms"]["mean"]) / reference[row["seed"]]
                   for row in rows if row["sustained"] and row["latency_ms"] and row["seed"] in reference]
        grouped.append({"rate": rate, "repeats": len(rows), "sustained": sum(row["sustained"] for row in rows),
                        "median_success_rps": median(row["success_rps_in_window"] for row in rows),
                        "median_p99_ms": median(tail) if tail else None,
                        "p99_range_ms": [min(tail), max(tail)] if tail else None,
                        "stable_tail_factor_range": [min(factors), max(factors)] if factors else None})
    write_json(out / "by-rate.json", grouped)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wrk", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--rates", type=int, nargs="+", required=True)
    parser.add_argument("--seeds", type=int, nargs="+", default=[101, 202, 303])
    parser.add_argument("--warmup", type=int, default=30)
    parser.add_argument("--duration", type=int, default=120)
    parser.add_argument("--drain", type=int, default=15)
    parser.add_argument("--cooldown", type=int, default=10)
    parser.add_argument("--cpu", help="Linux CPU list for taskset")
    parser.add_argument("--observe-compose", help="read cgroup v2 CPU counters for this Compose project")
    args = parser.parse_args()
    if len(set(args.rates)) != len(args.rates) or any(rate < 2 or rate % 2 for rate in args.rates):
        parser.error("--rates must be distinct positive even integers")
    if len(set(args.seeds)) != len(args.seeds) or min(args.seeds) < 0:
        parser.error("--seeds must be distinct nonnegative integers")
    if min(args.warmup, args.drain, args.cooldown) < 0 or args.duration < 1:
        parser.error("invalid phase duration")

    args.out.mkdir(parents=True, exist_ok=False)
    url = "http://127.0.0.1:18080"
    api = SocialNetwork(url, timeout=5)
    followers, expected = seed(api, args.out)
    print(f"Verified {len(expected)} posts in author and {len(followers)} subscriber timelines.", flush=True)
    script = Path(__file__).with_name("read-home.lua").resolve()
    options = ("-s", str(script))
    jobs = [(rate, seed_value) for rate in args.rates for seed_value in args.seeds]
    if len(args.seeds) > 1:
        random.Random(2102).shuffle(jobs)
    write_json(args.out / "plan.json", {"runs": jobs, "warmup_s": args.warmup,
               "duration_s": args.duration, "drain_s": args.drain, "cooldown_s": args.cooldown,
               "wrk2_cpus": args.cpu})
    cpu = ("taskset", "-c", args.cpu) if args.cpu else ()
    services = container_cgroups(args.observe_compose) if args.observe_compose else {}
    if services:
        write_json(args.out / "services.json", services)
    results = []
    for index, (rate, seed_value) in enumerate(jobs):
        if index:
            sleep(args.cooldown)
        folder = args.out.resolve() / f"r{rate}-s{seed_value}"
        print(f"Starting {folder.name}: {args.warmup}s warmup, {args.duration}s measurement, {args.drain}s drain.",
              flush=True)
        before = cpu_snapshot(services)
        row = run_step(args.wrk.resolve(), folder, url + HOME, rate, args.warmup,
                       args.duration, args.drain, seed_value, options, cpu, followers)
        if services:
            after = cpu_snapshot(services)
            write_json(folder / "cpu.json", {"before": before, "after": after})
        results.append(row)
        write_json(args.out / "summary.json", results)
    check_fixture(SocialNetwork(url, timeout=5), followers, expected)
    summarize_rates(results, args.out)


if __name__ == "__main__":
    main()
