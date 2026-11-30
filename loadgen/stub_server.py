#!/usr/bin/env python3
"""Reference HTTP server with a known response time, to check the patched wrk2 and the analysis.

  python3 stub_server.py --mode sleep --delay-ms 10                      every response after 10 ms
  python3 stub_server.py --mode mix --delay-ms 5 --slow-ms 50 --slow-p 0.01  5 ms, 1 % at 50 ms
  python3 stub_server.py --mode md1 --service-ms 2                       one FIFO worker, 2 ms CPU each

"sleep"/"mix": every request is delayed independently (no queueing) -> measured latency should
equal the configured delay plus a small constant. "md1": requests are served one at a time in
arrival order with a fixed busy-wait service time D, so with Poisson arrivals at rate λ the
mean wait in queue is the Pollaczek-Khinchine value ρD / (2(1-ρ)), ρ = λD.
Handles HTTP/1.1 keep-alive with pipelining (wrk2 sends without waiting for responses).
"""
import argparse
import asyncio
import random
import time

RESP = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nContent-Type: text/plain\r\n\r\nok"


async def read_request(reader):
    head = await reader.readuntil(b"\r\n\r\n")
    n = 0
    for line in head.split(b"\r\n"):
        if line.lower().startswith(b"content-length:"):
            n = int(line.split(b":")[1])
    if n:
        await reader.readexactly(n)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=9999)
    p.add_argument("--mode", choices=["sleep", "mix", "md1"], default="sleep")
    p.add_argument("--delay-ms", type=float, default=10)
    p.add_argument("--slow-ms", type=float, default=50)
    p.add_argument("--slow-p", type=float, default=0.01)
    p.add_argument("--service-ms", type=float, default=2)
    a = p.parse_args()
    rnd = random.Random(1)
    queue = asyncio.Queue()

    async def worker():
        while True:
            fut = await queue.get()
            end = time.perf_counter() + a.service_ms / 1000
            while time.perf_counter() < end:  # busy: the event loop is blocked, like a CPU-bound handler
                pass
            fut.set_result(None)

    async def handle(reader, writer):
        pending = asyncio.Queue()  # responses of one connection go out in request order

        async def sender():
            while True:
                fut = await pending.get()
                if fut is None:
                    return
                await fut
                writer.write(RESP)
                await writer.drain()

        s = asyncio.create_task(sender())
        try:
            while True:
                await read_request(reader)
                loop = asyncio.get_running_loop()
                fut = loop.create_future()
                if a.mode == "md1":
                    queue.put_nowait(fut)
                else:
                    d = a.slow_ms if (a.mode == "mix" and rnd.random() < a.slow_p) else a.delay_ms
                    loop.call_later(d / 1000, fut.set_result, None)
                pending.put_nowait(fut)
        except (asyncio.IncompleteReadError, ConnectionResetError):
            pass
        finally:
            pending.put_nowait(None)
            await s
            writer.close()

    async def run():
        if a.mode == "md1":
            asyncio.create_task(worker())
        server = await asyncio.start_server(handle, "0.0.0.0", a.port, backlog=1024)
        async with server:
            await server.serve_forever()

    asyncio.run(run())


if __name__ == "__main__":
    main()
