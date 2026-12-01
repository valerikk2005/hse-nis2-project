import argparse, json, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument("--data-root", default=str(HERE / "data"))
parser.add_argument("--write-config-only", action="store_true")
args = parser.parse_args()
OUT = Path(args.data_root).resolve()
OUT.mkdir(parents=True, exist_ok=True)
cases = [("pilot-v3", ["--rates", "256", "1536", "3072", "--duration", "30"])]
orders = [["base", "user2", "nginx3"], ["user2", "nginx3", "base"], ["nginx3", "base", "user2"]]
for rep, order in enumerate(orders, 1):
    for variant in order:
        cases.append(
            (
                f"empty-r{rep}-{variant}",
                ["--variant", variant, "--repeat", str(rep), "--rates", "256", "1280", "1792"],
            )
        )
cases += [
    ("return-base", ["--rates", "1280", "1792"]),
    ("connections16", ["--rates", "1792", "--connections", "16"]),
    ("connections128", ["--rates", "1792", "--connections", "128"]),
    ("trace-zero", ["--rates", "1280", "1792", "--trace", "0", "--trace-mode", "probabilistic"]),
    ("trace-const-zero", ["--rates", "1280", "1792", "--trace", "0", "--trace-mode", "const"]),
    ("trace-off", ["--rates", "1280", "1792", "--trace", "0"]),
    ("window120", ["--rates", "1792", "--duration", "120"]),
    ("generator-control", ["--rates", "8192", "--static"]),
    ("populated-pilot", ["--rates", "256", "1280", "1792", "--populated"]),
]
(OUT / "suite-config.json").write_text(json.dumps(cases, indent=2))
if args.write_config_only:
    raise SystemExit(0)
for name, extra in cases:
    out = OUT / name
    if (out / "health.json").exists():
        continue
    print("CASE", name, flush=True)
    cmd = [sys.executable, str(HERE / "harness.py"), "--out", str(out), *extra]
    subprocess.run(cmd, check=True)
    print("CASE_DONE", name, flush=True)
