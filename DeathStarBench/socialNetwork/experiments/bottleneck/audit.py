import argparse, csv, gzip, json
from pathlib import Path
import numpy as np

parser = argparse.ArgumentParser()
parser.add_argument("root", nargs="?", type=Path, default=Path(__file__).resolve().parent / "data")
parser.add_argument("--out", type=Path)
args = parser.parse_args()
root = args.root
results = []
for p in sorted(root.glob("*/*/summary.json")):
    stage = p.parent
    s = json.loads(p.read_text())
    if not isinstance(s, dict) or "rate" not in s:
        continue
    sent = {}
    received = {}
    scheduled = {}
    statuses = {}
    server_status = {}
    for f in stage.glob("client-*.csv.gz"):
        for kind, tid, cid, seq, t, v in csv.reader(gzip.open(f, "rt")):
            key = f"{tid}-{cid}-{seq}"
            target = sent if kind == "S" else received
            assert key not in target, (stage, "duplicate", kind, key)
            target[key] = int(t)
            if kind == "S":
                scheduled[key] = int(v)
            else:
                statuses[key] = int(v)
    assert len(sent) == s["sent"] and len(received) == s["completed"]
    assert set(received) <= set(sent)
    assert all(received[k] >= sent[k] for k in received)
    assert len(sent) - len(received) == s["outstanding"]
    assert sum(v != 200 for v in statuses.values()) == s["http_errors"]
    cohort = [k for k, t in scheduled.items() if s["lo"] <= t < s["hi"]]
    complete = [k for k in cohort if k in received]
    assert len(cohort) == s["measurement_sent"]
    assert len(complete) == s["measurement_completed"]
    assert len(cohort) - len(complete) == s["cohort_missing"]
    latency = np.array([(received[k] - sent[k]) / 1000 for k in complete])
    for key, q in [("p50_ms", 0.5), ("p95_ms", 0.95), ("p99_ms", 0.99)]:
        assert np.isclose(np.quantile(latency, q), s[key], rtol=0, atol=1e-8), (stage, key)
    assert np.isclose(latency.mean(), s["mean_ms"], rtol=0, atol=1e-8)
    nginx_ids = set()
    for row in csv.reader(gzip.open(stage / "nginx.csv.gz", "rt")):
        if len(row) == 8 and row[0] in sent:
            assert row[0] not in nginx_ids, (stage, "duplicate nginx ID", row[0])
            nginx_ids.add(row[0])
            server_status[row[3]] = server_status.get(row[3], 0) + 1
    assert set(received) <= nginx_ids, (stage, "missing nginx records for client responses")
    log = (stage / "wrk.log").read_text()
    assert "Socket errors:" not in log, (stage, "socket errors invalidate FIFO correlation")
    resources = [json.loads(line) for line in gzip.open(stage / "metrics.jsonl.gz", "rt")]
    memory_events = {}
    for r in resources:
        for service in r["services"].values():
            events = dict(x.split() for x in service["events"].splitlines())
            assert int(events.get("oom_kill", 0)) == 0
            for name, value in events.items():
                memory_events[name] = max(memory_events.get(name, 0), int(value))
    trace_count = 0
    samplers = set()
    if (stage / "traces.json").exists():
        traces = json.loads((stage / "traces.json").read_text()).get("data") or []
        trace_count = len(traces)
        for trace in traces:
            for span in trace["spans"]:
                if not span.get("references"):
                    tags = {t["key"]: t["value"] for t in span["tags"]}
                    samplers.add((str(tags.get("sampler.type")), str(tags.get("sampler.param"))))
    results.append(
        {
            "case": stage.parent.name,
            "rate": s["rate"],
            "sent": len(sent),
            "completed": len(received),
            "outstanding": s["outstanding"],
            "http_errors": s["http_errors"],
            "server_status": server_status,
            "memory_events_max": memory_events,
            "exported_traces": trace_count,
            "observed_root_samplers": sorted(samplers),
            "passed": True,
        }
    )
for p in root.glob("*/health.json"):
    for c in json.loads(p.read_text()):
        assert c["state"]["Running"] and not c["state"]["OOMKilled"] and c["restarts"] == 0, p
out = args.out or root.parent / "audit.json"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(results, indent=2))
print(
    "Validated",
    len(results),
    "stages: IDs, counts, HTTP statuses, raw latency quantiles, nginx matches, no socket errors/OOM/restarts",
)
