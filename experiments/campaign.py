#!/usr/bin/env python3
"""Runs a list of experiments/run.py runs from a JSON plan, in the plan's order.

  python3 experiments/campaign.py experiments/plans/main.json

Plan: {"name": "main", "defaults": {...run.py options...}, "runs": [{"out": "...", "rate": 400, ...}]}
Keys are run.py option names with '_' for '-'; "cpuset" is a list of "SERVICE=CPUS".
A run whose directory already has meta.json is skipped, a partial one is removed and redone,
so the campaign can be restarted after an interruption. Create results/<name>/STOP to stop
after the current run. Progress: results/<name>/campaign.log and quick.jsonl.
"""
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    plan = json.loads(Path(sys.argv[1]).read_text())
    base = ROOT / "results" / plan["name"]
    base.mkdir(parents=True, exist_ok=True)
    log = open(base / "campaign.log", "a")

    def say(msg):
        line = f"[{time.strftime('%H:%M:%S', time.gmtime())}] {msg}"
        print(line, flush=True)
        log.write(line + "\n")
        log.flush()

    runs = plan["runs"]
    say(f"campaign {plan['name']}: {len(runs)} runs")
    for i, r in enumerate(runs, 1):
        if (base / "STOP").exists():
            say("STOP file found, stopping")
            break
        opts = {**plan.get("defaults", {}), **r}
        out = ROOT / opts.pop("out")
        if (out / "meta.json").exists():
            continue
        if out.exists():
            shutil.rmtree(out)
        cmd = ["taskset", "-c", "7", sys.executable, str(ROOT / "experiments" / "run.py"), "--out", str(out)]
        for k, v in opts.items():
            if k == "cpuset":
                for c in v:
                    cmd += ["--cpuset", c]
            elif v is True:
                cmd += [f"--{k.replace('_', '-')}"]
            else:
                cmd += [f"--{k.replace('_', '-')}", str(v)]
        say(f"{i}/{len(runs)} {out.relative_to(ROOT)}")
        t = time.time()
        rc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT).returncode
        if rc:
            say(f"run failed rc={rc}; continuing")
            continue
        q = subprocess.run([sys.executable, str(ROOT / "analysis" / "quick.py"), str(out)],
                           capture_output=True, text=True).stdout.strip()
        with open(base / "quick.jsonl", "a") as f:
            f.write(q + "\n")
        say(f"  {time.time() - t:.0f} s  {q}")
    say("campaign done")


if __name__ == "__main__":
    main()
