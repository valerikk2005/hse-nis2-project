import argparse, json, os, subprocess, sys, time
from pathlib import Path

root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument("--out", default=str(root / "data/demo"))
args = parser.parse_args()
out = Path(args.out).resolve()
out.mkdir(parents=True, exist_ok=True)
if (out / "run/health.json").exists():
    raise SystemExit("Use a new --out directory to preserve the existing demonstration")
cmd = [
    sys.executable,
    "-u",
    str(root / "harness.py"),
    "--out",
    str(out / "run"),
    "--populated",
    "--rates",
    "256",
    "--duration",
    "20",
]
with (out / "demo.cast").open("w") as f:
    f.write(
        json.dumps(
            {
                "version": 2,
                "width": 120,
                "height": 30,
                "timestamp": int(time.time()),
                "env": {"TERM": "xterm-256color", "SHELL": "/bin/bash"},
                "title": "КТ2: подготовка постов, проверка лент и измерение read-user-timeline",
            }
        )
        + "\n"
    )
    start = time.monotonic()
    f.write(json.dumps([0, "o", " ".join(cmd) + "\r\n"]) + "\n")
    f.flush()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in proc.stdout:
        print(line, end="", flush=True)
        f.write(json.dumps([time.monotonic() - start, "o", line.replace("\n", "\r\n")]) + "\n")
        f.flush()
    code = proc.wait()
    f.write(json.dumps([time.monotonic() - start, "o", f"Exit status: {code}\r\n"]) + "\n")
    if code:
        raise SystemExit(code)
print(out / "demo.cast")
