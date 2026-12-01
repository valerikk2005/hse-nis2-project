#!/usr/bin/env python3
"""Save Jaeger traces for the read phase and estimate RPC time before handler entry."""

import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
from time import monotonic, sleep, time_ns
from urllib.parse import urlencode
from urllib.request import urlopen

from run import HOME, stats_ms, write_json


CLIENT = "read_home_timeline_client"
SERVER = "read_home_timeline_server"
REDIS = "read_home_timeline_redis_find_client"
STORAGE = "post_storage_read_posts_server"


def paired_spans(trace):
    spans = {span["operationName"]: span for span in trace["spans"]}
    if not all(name in spans for name in (CLIENT, SERVER, REDIS, STORAGE)):
        return None
    client, server = spans[CLIENT], spans[SERVER]
    if not any(HOME in name for name in spans):
        return None
    if not any(ref["refType"] == "CHILD_OF" and ref["spanID"] == client["spanID"]
               for ref in server["references"]):
        return None
    return client, server


def query_traces(jaeger, start, end, limit):
    query = urlencode({"service": "home-timeline-service", "operation": SERVER,
                       "start": start, "end": end, "limit": limit})
    with urlopen(f"{jaeger.rstrip('/')}/api/traces?{query}", timeout=10) as response:
        return json.load(response)


def fetch_traces(jaeger, start, end, limit):
    deadline = monotonic() + 30
    while True:
        data = query_traces(jaeger, start, end, limit)
        if any(paired_spans(trace) for trace in data["data"]):
            return data
        if monotonic() >= deadline:
            raise RuntimeError(f"Jaeger returned no complete home-timeline traces from {start} to {end}")
        sleep(2)


def fetch_window(jaeger, start, end):
    # Allow reporters to flush before reading each time slice once.
    sleep(max(0, (end + 12_000_000 - time_ns() // 1_000) / 1_000_000))
    slice_us = 5_000_000
    limit = 1000
    traces = {}
    for left in range(start, end, slice_us):
        right = min(left + slice_us, end)
        batch = query_traces(jaeger, left, right, limit)["data"]
        if len(batch) >= limit:
            raise RuntimeError(f"Jaeger search reached its limit in slice {left}–{right}")
        traces.update((trace["traceID"], trace) for trace in batch)
    return {"data": list(traces.values())}


def observed_occupancy(pairs, start, end):
    events = Counter()
    total_wait_us = 0
    for client, server in pairs:
        left, right = max(client["startTime"], start), min(server["startTime"], end)
        if right > left:
            events[left] += 1
            events[right] -= 1
            total_wait_us += right - left
    current = peak = 0
    for timestamp in sorted(events):
        current += events[timestamp]
        peak = max(peak, current)
    return total_wait_us / (end - start), peak


def analyze(data, rate, out, window=None, sample_fraction=None):
    complete = []
    pairs = []
    out_of_bounds = 0
    for trace in data["data"]:
        pair = paired_spans(trace)
        if pair is None:
            continue
        client, server = pair
        if window is not None and not window[0] <= server["startTime"] < window[1]:
            continue
        gap_us = server["startTime"] - client["startTime"]
        if not 0 <= gap_us <= client["duration"]:
            out_of_bounds += 1
            continue
        complete.append((gap_us, trace))
        pairs.append(pair)
    if not complete:
        raise RuntimeError("no complete traces with consistent client and server timestamps")

    complete.sort(key=lambda row: row[0])
    gap_us, example = complete[len(complete) // 2]
    spans = sorted(example["spans"], key=lambda span: span["startTime"])
    origin = spans[0]["startTime"]
    result = {
        "target_rps": rate, "jaeger_returned": len(data["data"]),
        "valid_pairs": len(complete), "out_of_bounds": out_of_bounds,
        "rpc_entry_proxy_ms": stats_ms([gap * 1000 for gap, _ in complete]),
        "example_trace_id": example["traceID"], "example_rpc_entry_proxy_us": gap_us,
        "example_spans": [
            {"service": example["processes"][span["processID"]]["serviceName"],
             "operation": span["operationName"], "start_us": span["startTime"] - origin,
             "duration_us": span["duration"]}
            for span in spans
        ],
    }
    if window is not None:
        observed_mean, observed_peak = observed_occupancy(pairs, *window)
        result["rpc_entry_occupancy"] = {
            "observed_mean_requests": round(observed_mean, 6),
            "observed_peak_requests": observed_peak,
        }
        if sample_fraction is not None:
            result["rpc_entry_occupancy"].update({
                "sample_fraction": sample_fraction,
                "estimated_mean_requests": round(observed_mean / sample_fraction, 6),
            })
    write_json(out, result)
    print(json.dumps(result, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--jaeger", default="http://127.0.0.1:16687")
    parser.add_argument("--rate", type=int)
    parser.add_argument("--full-window", action="store_true", help="export all returned traces in time slices")
    parser.add_argument("--sample-fraction", type=float, help="configured sampling probability for occupancy")
    args = parser.parse_args()
    fraction = args.sample_fraction
    if fraction is not None and (not args.full_window or not 0 < fraction <= 1):
        parser.error("--sample-fraction requires --full-window and a value in (0, 1]")
    summary = json.loads((args.results / "summary.json").read_text(encoding="utf-8"))
    steps = [summary] if isinstance(summary, dict) else summary
    by_rate = {step["target_rps"]: step for step in steps}
    rate = args.rate if args.rate is not None else max(by_rate)
    if rate not in by_rate:
        parser.error(f"no recorded step for --rate {rate}")
    start = by_rate[rate]["window_start_unix_us"]
    end = start + by_rate[rate]["duration_s"] * 1_000_000
    raw = args.results / (f"jaeger-{rate}.json.gz" if args.full_window else f"jaeger-{rate}.json")
    opener = gzip.open if args.full_window else open
    if raw.exists():
        with opener(raw, "rt", encoding="utf-8") as source:
            data = json.load(source)
    else:
        data = (fetch_window(args.jaeger, start, end) if args.full_window
                else fetch_traces(args.jaeger, start, end, limit=40))
        with opener(raw, "wt", encoding="utf-8") as target:
            json.dump(data, target, separators=(",", ":"))
            target.write("\n")
    window = (start, end) if args.full_window else None
    analyze(data, rate, args.results / f"trace-summary-{rate}.json", window, fraction)


if __name__ == "__main__":
    main()
