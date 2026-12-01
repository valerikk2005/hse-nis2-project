import csv, http.server, json, os, subprocess, tempfile, threading, time
from pathlib import Path

WRK = Path(__file__).resolve().parents[3] / "wrk2/wrk"
seen = []


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        seen.append((self.headers.get("X-Bench-Id"), time.time_ns() // 1000))
        time.sleep(0.02)
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
with tempfile.TemporaryDirectory() as d:
    env = dict(os.environ, BENCH_EVENTS_DIR=d, BENCH_DRAIN_SECONDS="3")
    cmd = [str(WRK), "-t1", "-c1", "-d2s", "-R20", "-r", f"http://127.0.0.1:{server.server_port}/"]
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, proc.stderr
    rows = list(csv.reader((Path(d) / "client-0.csv").open()))
    sends = {f"{r[1]}-{r[2]}-{r[3]}": int(r[4]) for r in rows if r[0] == "S"}
    replies = {f"{r[1]}-{r[2]}-{r[3]}": int(r[4]) for r in rows if r[0] == "R"}
    assert set(sends) == set(replies) == {k for k, t in seen}
    assert all(replies[k] >= t >= sends[k] for k, t in seen)
    assert all(replies[k] - sends[k] >= 19000 for k in replies)
    print(
        json.dumps(
            {
                "test": "request correlation and 20ms delayed server",
                "sent": len(sends),
                "completed": len(replies),
                "matched": len(seen),
                "passed": True,
            }
        )
    )
server.shutdown()
