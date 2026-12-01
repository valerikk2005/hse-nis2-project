#!/usr/bin/env python3
"""Check request accounting and latency on an HTTP server with known behavior."""

import argparse
import asyncio
from pathlib import Path

from campaign import run_step, write_json


async def respond(reader, writer):
    try:
        while True:
            header = await reader.readuntil(b"\r\n\r\n")
            path = header.split(b" ", 2)[1]
            if path == b"/hang":
                await asyncio.sleep(10)
            await asyncio.sleep(0.010)
            status = b"503 Service Unavailable" if path == b"/error" else b"200 OK"
            writer.write(b"HTTP/1.1 " + status + b"\r\nContent-Length: 2\r\n\r\n{}")
            await writer.drain()
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        writer.close()


async def validate(wrk, out):
    out.mkdir(parents=True, exist_ok=False)
    server = await asyncio.start_server(respond, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    async with server:
        good = await asyncio.to_thread(run_step, wrk, out / "delay", base + "/delay", 200, 3, 10, 2, 101)
        bad = await asyncio.to_thread(run_step, wrk, out / "error", base + "/error", 100, 1, 3, 1, 101)
        hung = await asyncio.to_thread(run_step, wrk, out / "hang", base + "/hang", 100, 1, 3, 1, 101)
    assert good["planned"] == good["sent"] == good["success"]
    assert 180 <= good["success_rps_scheduled_cohort"] <= 220
    assert 9.5 <= good["latency_ms"]["p50"] <= 16
    assert bad["non_2xx"] == bad["planned"] and bad["success"] == 0
    assert hung["unfinished"] == hung["sent"] > 0 and hung["success"] == 0
    write_json(out / "checks.json", {"known_delay_ms": 10, "delay": good,
                                    "http_503": bad, "no_response_in_drain": hung})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wrk", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(validate(args.wrk.resolve(), args.out.resolve()))


if __name__ == "__main__":
    main()
