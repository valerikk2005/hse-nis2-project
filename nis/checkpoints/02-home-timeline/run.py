#!/usr/bin/env python3
"""Seed and measure a populated DeathStarBench subscriber home timeline."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import json
import math
from pathlib import Path
import platform
import secrets
from statistics import mean
import threading
from time import perf_counter_ns, sleep, time_ns
from urllib.parse import urlencode, urlsplit


HOME = "/wrk2-api/home-timeline/read"
USER = "/wrk2-api/user-timeline/read"
POST_COUNT = 10
FOLLOWER_COUNT = 4
NS_PER_SECOND = 1_000_000_000
NS_PER_MS = 1_000_000


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class SocialNetwork:
    def __init__(self, base_url, timeout):
        self.url = urlsplit(base_url)
        if self.url.scheme not in {"http", "https"} or not self.url.hostname:
            raise ValueError("--url must be an HTTP(S) URL")
        self.timeout = timeout
        self.worker = threading.local()

    def request(self, route, form=None):
        connection = getattr(self.worker, "connection", None)
        if connection is None:
            protocol = HTTPSConnection if self.url.scheme == "https" else HTTPConnection
            connection = protocol(self.url.hostname, self.url.port, timeout=self.timeout)
            self.worker.connection = connection
        path = self.url.path.rstrip("/") + route
        try:
            if form is None:
                connection.request("GET", path)
            else:
                connection.request("POST", path, urlencode(form), {
                    "Content-Type": "application/x-www-form-urlencoded",
                })
            response = connection.getresponse()
            return response.status, response.read()
        except (OSError, HTTPException):
            connection.close()
            raise


def timeline_url(route, user_id):
    return f"{route}?{urlencode({'user_id': user_id, 'start': 0, 'stop': POST_COUNT})}"


def parse_timeline(payload):
    posts = json.loads(payload)
    # OpenResty cjson serializes an empty Lua table as {}.
    if posts == {}:
        return []
    if not isinstance(posts, list):
        raise ValueError("expected a JSON array of posts")
    return posts


def seed(api, out):
    first_id = 1_000_000 + secrets.randbelow(100_000_000)
    author, *followers, control = range(first_id, first_id + FOLLOWER_COUNT + 2)
    username = f"kt2home_{author}"
    expected_texts = [f"kt2-home-{author}-{index:02d}".ljust(256, "x")
                      for index in range(POST_COUNT)]

    def checked_request(route, form=None):
        status, body = api.request(route, form)
        with (out / "setup.jsonl").open("a", encoding="utf-8") as log:
            event = {"method": "POST" if form is not None else "GET", "path": route,
                     "status": status, "response": body.decode("utf-8", errors="replace")}
            print(json.dumps(event, ensure_ascii=False), file=log)
        if status != 200:
            raise RuntimeError(f"{route}: HTTP {status}: {body[:200]!r}")
        return body

    for user in [author, *followers, control]:
        checked_request("/wrk2-api/user/register", {
            "first_name": "Checkpoint", "last_name": "Timeline", "user_id": user,
            "username": f"kt2home_{user}", "password": "synthetic-test-user",
        })
    for follower in followers:
        checked_request("/wrk2-api/user/follow", {"user_id": follower, "followee_id": author})
    for text in expected_texts:
        checked_request("/wrk2-api/post/compose", {
            "user_id": author, "username": username, "text": text, "post_type": 0,
            "media_ids": "[]", "media_types": "[]",
        })

    author_posts = parse_timeline(checked_request(timeline_url(USER, author)))
    expected = {post["post_id"]: post["text"] for post in author_posts}
    if len(author_posts) != POST_COUNT or set(expected.values()) != set(expected_texts):
        raise RuntimeError("author timeline does not contain all seeded posts")
    for follower in followers:
        posts = parse_timeline(checked_request(timeline_url(HOME, follower)))
        if len(posts) != POST_COUNT or {post["post_id"]: post["text"] for post in posts} != expected:
            raise RuntimeError(f"incorrect post IDs or text in home timeline of {follower}")
        if any(post["creator"]["user_id"] != str(author) for post in posts):
            raise RuntimeError(f"incorrect creator in home timeline of {follower}")
    if parse_timeline(checked_request(timeline_url(HOME, control))):
        raise RuntimeError("a non-follower unexpectedly has posts in the home timeline")

    write_json(out / "fixture.json", {
        "author_id": author, "follower_ids": followers, "non_follower_id": control,
        "expected_posts": expected, "author_matches": True, "followers_match": True,
        "non_follower_empty": True,
    })
    return followers, expected


def read_one(api, expected, user_id, planned, origin, phase, seq):
    started = perf_counter_ns()
    status = size = None
    error = None
    try:
        status, payload = api.request(timeline_url(HOME, user_id))
        finished = perf_counter_ns()
        size = len(payload)
        if status != 200:
            error = f"HTTP {status}: {payload[:200].decode(errors='replace')}"
        else:
            posts = parse_timeline(payload)
            if len(posts) != POST_COUNT or {post["post_id"]: post["text"] for post in posts} != expected:
                error = "unexpected post IDs or text"
    except (OSError, HTTPException, ValueError, TypeError, KeyError) as exc:
        finished = perf_counter_ns()
        error = f"{type(exc).__name__}: {exc}"
    return {"phase": phase, "seq": seq, "user_id": user_id, "http_status": status,
            "body_bytes": size, "error": error, "planned_ns": planned - origin,
            "started_ns": started - origin, "finished_ns": finished - origin}


def run_phase(pool, api, followers, expected, rate, seconds, phase):
    start = perf_counter_ns()
    start_unix_us = time_ns() // 1_000
    futures = []
    for index in range(rate * seconds):
        planned = start + index * NS_PER_SECOND // rate
        remaining_ns = planned - perf_counter_ns()
        if remaining_ns > 0:
            sleep(remaining_ns / NS_PER_SECOND)
        user = followers[index % len(followers)]
        futures.append(pool.submit(read_one, api, expected, user, planned, start, phase, index))
    return [future.result() for future in futures], start_unix_us


def stats_ms(values):
    if not values:
        return None
    values = sorted(values)
    return {"mean": round(mean(values) / NS_PER_MS, 4),
            **{f"p{p}": round(values[math.ceil(p * len(values) / 100) - 1] / NS_PER_MS, 4)
               for p in (50, 95, 99)}}


def summarize(samples, rate, seconds, warmup, start_unix_us):
    successes = [row for row in samples if row["error"] is None]
    in_window = sum(row["finished_ns"] < seconds * NS_PER_SECOND for row in successes)
    return {
        "target_rps": rate, "duration_s": seconds, "window_start_unix_us": start_unix_us,
        "planned": len(samples),
        "started_in_window": sum(row["started_ns"] < seconds * NS_PER_SECOND for row in samples),
        "http_200": sum(row["http_status"] == 200 for row in samples),
        "success": len(successes), "errors": len(samples) - len(successes),
        "warmup_errors": sum(row["error"] is not None for row in warmup),
        "success_rps_scheduled_cohort": round(len(successes) / seconds, 3),
        "success_rps_in_window": round(in_window / seconds, 3),
        "successful_completed_after_window": len(successes) - in_window,
        "http_latency_ms": stats_ms([row["finished_ns"] - row["started_ns"] for row in successes]),
        "scheduled_latency_ms": stats_ms([row["finished_ns"] - row["planned_ns"] for row in successes]),
        "dispatch_delay_ms": stats_ms([row["started_ns"] - row["planned_ns"] for row in samples]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:18080")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--rates", type=int, nargs="+", default=[50, 150, 300])
    parser.add_argument("--duration", type=int, default=20)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--workers", type=int, default=32)
    parser.add_argument("--timeout", type=float, default=3)
    args = parser.parse_args()
    if any(rate < 1 for rate in args.rates) or len(set(args.rates)) != len(args.rates):
        parser.error("--rates must be positive and distinct")
    if min(args.duration, args.workers, args.timeout) <= 0 or args.warmup < 0:
        parser.error("duration, workers and timeout must be positive, warmup must be nonnegative")

    args.out.mkdir(parents=True, exist_ok=False)
    write_json(args.out / "config.json", {
        **vars(args), "out": str(args.out), "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "client_platform": platform.platform(), "python": platform.python_version(),
        "posts_per_timeline": POST_COUNT, "follower_count": FOLLOWER_COUNT,
    })
    api = SocialNetwork(args.url, args.timeout)
    followers, expected = seed(api, args.out)
    print(f"Verified {POST_COUNT} posts in author and {len(followers)} subscriber timelines.", flush=True)
    summaries = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for rate in args.rates:
            warmup, _ = run_phase(pool, api, followers, expected, rate, args.warmup, "warmup")
            samples, start_unix_us = run_phase(pool, api, followers, expected, rate, args.duration, "measurement")
            with (args.out / f"requests-{rate}.jsonl").open("w", encoding="utf-8") as log:
                for row in (*warmup, *samples):
                    print(json.dumps(row, separators=(",", ":")), file=log)
            result = summarize(samples, rate, args.duration, warmup, start_unix_us)
            summaries.append(result)
            write_json(args.out / "summary.json", summaries)
            print(json.dumps(result, ensure_ascii=False), flush=True)
    return int(any(row["errors"] or row["warmup_errors"] for row in summaries))


if __name__ == "__main__":
    raise SystemExit(main())
