#!/usr/bin/env python3
"""Prefills the timelines: N text-only posts per user of the loaded graph, in a fixed order.

Runs inside the loadgen container (python3 + aiohttp):
  docker compose run --rm -T loadgen python3 /loadgen/prefill.py --posts-per-user 10

Posts are the same kind as in the load (loadgen/compose-text.lua): 256 ASCII letters/digits,
no media, URLs or mentions. The text is derived from a fixed seed, so two prefills give the
same content; post ids and timestamps differ, which is why the experiments restore a saved
snapshot (scripts/state.sh) instead of prefilling before each run.
"""
import argparse
import asyncio
import random
import string
import sys

import aiohttp


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://nginx-thrift:8080")
    p.add_argument("--users", type=int, default=962)
    p.add_argument("--posts-per-user", type=int, default=10)
    p.add_argument("--concurrency", type=int, default=32)
    p.add_argument("--seed", type=int, default=7)
    a = p.parse_args()

    rnd = random.Random(a.seed)
    alphabet = string.ascii_letters + string.digits
    jobs = [(u, "".join(rnd.choices(alphabet, k=256)))
            for _ in range(a.posts_per_user) for u in range(a.users)]
    queue = asyncio.Queue()
    for j in jobs:
        queue.put_nowait(j)
    failures = []

    async def worker(session):
        while True:
            try:
                user, text = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            data = {"username": f"username_{user}", "user_id": str(user), "text": text, "post_type": "0"}
            async with session.post(f"{a.url}/wrk2-api/post/compose", data=data) as r:
                body = await r.text()
                if r.status != 200:
                    failures.append((user, r.status, body.strip()[:200]))

    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=a.concurrency)) as s:
        await asyncio.gather(*(worker(s) for _ in range(a.concurrency)))

    print(f"posts: {len(jobs)}, failed: {len(failures)}")
    for f in failures[:10]:
        print("  failed:", f)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    asyncio.run(main())
