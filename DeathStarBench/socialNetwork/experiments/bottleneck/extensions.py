import argparse, json, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument("--data-root", default=str(HERE / "data"))
parser.add_argument("--write-config-only", action="store_true")
args = parser.parse_args()
OUT = Path(args.data_root).resolve()
OUT.mkdir(parents=True, exist_ok=True)
cases = [
    ("mongo2", ["--variant", "mongo2", "--rates", "1792"]),
    ("period10", ["--variant", "period10", "--rates", "1792"]),
    ("memory2", ["--variant", "memory2", "--rates", "1792"]),
    ("logging-off", ["--variant", "loggingoff", "--rates", "1792"]),
]
for rep, order in enumerate([["base", "post2"], ["post2", "base"], ["base", "post2"]], 1):
    for v in order:
        cases.append(
            (
                f"filled-r{rep}-{v}",
                ["--variant", v, "--repeat", str(rep), "--rates", "768", "--populated"],
            )
        )
cases.append(("filled-user2-control", ["--variant", "user2", "--rates", "768", "--populated"]))
(OUT / "extensions-config.json").write_text(json.dumps(cases, indent=2))
if args.write_config_only:
    raise SystemExit(0)
for name, args in cases:
    out = OUT / name
    if (out / "health.json").exists():
        continue
    print("CASE", name, flush=True)
    subprocess.run([sys.executable, str(HERE / "harness.py"), "--out", str(out), *args], check=True)
    print("CASE_DONE", name, flush=True)
