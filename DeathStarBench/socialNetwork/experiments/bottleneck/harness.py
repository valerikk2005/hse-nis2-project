import argparse, csv, gzip, json, os, re, subprocess, time, urllib.request, urllib.parse
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
SOCIAL = HERE.parent.parent
REPO = SOCIAL.parent.parent
SERVICES = [
    "jaeger-agent",
    "nginx-thrift",
    "user-timeline-service",
    "user-timeline-mongodb",
    "user-timeline-redis",
    "post-storage-service",
    "post-storage-mongodb",
    "post-storage-memcached",
]
BASECPU = {
    "nginx-thrift": 2,
    "user-timeline-service": 1,
    "user-timeline-mongodb": 1,
    "user-timeline-redis": 0.5,
    "post-storage-service": 0.5,
    "post-storage-mongodb": 0.25,
    "post-storage-memcached": 0.25,
    "jaeger-agent": 0.5,
}


def call(cmd, **kw):
    return subprocess.check_output(cmd, text=True, **kw).strip()


def compose(file, *args):
    return ["docker", "compose", "-p", "socialnetwork", "-f", str(file), *args]


def request(path, data=None):
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    with urllib.request.urlopen("http://localhost:8080" + path, body, timeout=60) as r:
        return r.read().decode()


def profile(root, variant, trace=0.2, full=False, trace_mode="auto"):
    root.mkdir(parents=True, exist_ok=True)
    bench = root / "events"
    bench.mkdir(exist_ok=True)
    bench.chmod(0o777)
    for name in ["nginx.csv", "user-timeline-service.csv", "post-storage-service.csv"]:
        path = bench / name
        if not path.exists():
            path.touch()
            path.chmod(0o666)
    conf = (SOCIAL / "nginx-web-server/conf/nginx.conf").read_text()
    conf = conf.replace("worker_processes  auto;", "worker_processes  2;")
    conf = conf.replace(
        "http {",
        """http {
  log_format bench '$http_x_bench_id,$msec,$request_time,$status,$request_length,$bytes_sent,$connection,$connection_requests';
  opentracing_tag bench.id $http_x_bench_id;
""",
        1,
    ).replace("access_log  off;", "access_log /bench/nginx.csv bench buffer=64k flush=1s;")
    conf = conf.replace(
        "  server {", '  server {\n    location = /bench-static { return 200 "ok\\n"; }', 1
    )
    (root / "nginx.conf").write_text(conf)
    js = json.loads((SOCIAL / "nginx-web-server/jaeger-config.json").read_text())
    mode = trace_mode if trace_mode != "auto" else ("disabled" if trace == 0 else "probabilistic")
    js["sampler"] = {
        "type": "const" if mode in ["const", "disabled"] else "probabilistic",
        "param": trace,
    }
    js["disabled"] = mode == "disabled"
    (root / "jaeger.json").write_text(json.dumps(js))
    yaml = (SOCIAL / "config/jaeger-config.yml").read_text()
    if mode == "disabled":
        yaml = yaml.replace("disabled: false", "disabled: true")
    (root / "jaeger.yml").write_text(yaml)
    cfg = {"services": {}}
    for name in SERVICES:
        cpu = BASECPU[name]
        if variant == "user2" and name == "user-timeline-service":
            cpu = 2
        if variant == "userhalf" and name == "user-timeline-service":
            cpu = 0.5
        if variant == "nginx3" and name == "nginx-thrift":
            cpu = 3
        if variant == "post2" and name == "post-storage-service":
            cpu = 2
        if variant == "mongo2" and name == "user-timeline-mongodb":
            cpu = 2
        srv = {
            "cpus": cpu,
            "cpuset": "4-11",
            "mem_limit": "1g" if "mongodb" in name or name == "jaeger-agent" else "512m",
            "memswap_limit": "1g" if "mongodb" in name or name == "jaeger-agent" else "512m",
        }
        if not full:
            srv["extends"] = {"file": str(SOCIAL / "docker-compose.yml"), "service": name}
        if name in ["nginx-thrift", "user-timeline-service", "post-storage-service"]:
            srv["volumes"] = [str(bench) + ":/bench"]
        if name == "nginx-thrift":
            srv["volumes"] += [
                str(root / "nginx.conf") + ":/usr/local/openresty/nginx/conf/nginx.conf",
                str(root / "jaeger.json") + ":/usr/local/openresty/nginx/jaeger-config.json",
            ]
        if name in ["user-timeline-service", "post-storage-service"]:
            srv["environment"] = {"BENCH_METRICS_FILE": "/bench/" + name + ".csv"}
            if mode == "disabled":
                srv["volumes"].append(
                    str(root / "jaeger.yml")
                    + ":/social-network-microservices/config/jaeger-config.yml"
                )
        if variant == "period10" and name == "user-timeline-service":
            srv.pop("cpus")
            srv["cpu_period"] = 10000
            srv["cpu_quota"] = 10000
        if variant == "memory2" and name == "user-timeline-service":
            srv["mem_limit"] = "2g"
            srv["memswap_limit"] = "2g"
        if variant == "loggingoff" and name in ["user-timeline-service", "post-storage-service"]:
            srv["environment"]["BENCH_METRICS_FILE"] = ""
        if name == "jaeger-agent":
            srv["command"] = ["--memory.max-traces=20000"]
        cfg["services"][name] = srv
    (root / "compose.json").write_text(json.dumps(cfg, indent=2))
    return root / "compose.json"


def ready():
    for _ in range(90):
        try:
            request("/wrk2-api/user-timeline/read?user_id=0&start=0&stop=10")
            return
        except Exception:
            time.sleep(1)
    raise RuntimeError("Services did not become ready")


def seed(file, dest):
    for uid, name in [(0, "research_author"), (1, "research_follower")]:
        request(
            "/wrk2-api/user/register",
            dict(
                user_id=uid, username=name, first_name=name, last_name="Test", password="research"
            ),
        )
    request("/wrk2-api/user/follow", dict(user_id=1, followee_id=0))
    for i in range(100):
        request(
            "/wrk2-api/post/compose",
            dict(
                user_id=0,
                username="research_author",
                post_type=0,
                text=f"reproducible-post-{i:03d} " + "x" * 256,
            ),
        )
    author = json.loads(request("/wrk2-api/user-timeline/read?user_id=0&start=0&stop=10"))
    follower = json.loads(request("/wrk2-api/home-timeline/read?user_id=1&start=0&stop=10"))
    assert len(author) == 10 and len(follower) == 10 and author == follower
    assert author[0]["text"].startswith("reproducible-post-099")
    (dest / "correctness.json").write_text(
        json.dumps(
            {"posts_created": 100, "author": author, "follower": follower},
            ensure_ascii=False,
            indent=2,
        )
    )
    print(
        "CORRECTNESS: 100 posts; author and follower timelines match; latest post text verified",
        flush=True,
    )
    time.sleep(12)
    q = urllib.parse.urlencode({"service": "compose-post-service", "limit": 3})
    (dest / "compose-traces.json").write_bytes(
        urllib.request.urlopen("http://localhost:16686/api/traces?" + q, timeout=20).read()
    )


def stats(cs):
    result = {
        "wall_us": time.time_ns() // 1000,
        "mono": time.monotonic(),
        "host_cpu": Path("/proc/stat").read_text().splitlines()[0],
        "host_mem": Path("/proc/meminfo").read_text(),
        "host_pressure": {
            k: Path("/proc/pressure/" + k).read_text() for k in ["cpu", "memory", "io"]
        },
        "services": {},
    }
    for c in cs:
        pid = c["State"]["Pid"]
        cg = Path("/sys/fs/cgroup") / Path(f"/proc/{pid}/cgroup").read_text().strip().split("::")[
            1
        ].lstrip("/")
        name = c["Config"]["Labels"]["com.docker.compose.service"]
        d = {
            "cpu": {
                a: int(b)
                for a, b in (x.split() for x in (cg / "cpu.stat").read_text().splitlines())
            },
            "memory": int((cg / "memory.current").read_text()),
            "events": (cg / "memory.events").read_text(),
            "pressure": (cg / "cpu.pressure").read_text(),
            "io": (cg / "io.stat").read_text(),
        }
        try:
            sockets = Path(f"/proc/{pid}/net/tcp").read_text().splitlines()[1:]
            d["tcp_recv_bytes"] = sum(int(x.split()[4].split(":")[1], 16) for x in sockets)
            d["tcp_send_bytes"] = sum(int(x.split()[4].split(":")[0], 16) for x in sockets)
        except OSError:
            pass
        result["services"][name] = d
    return result


def summarize(stage, duration):
    sent = {}
    received = {}
    scheduled = {}
    status = {}
    for p in stage.glob("client-*.csv"):
        for row in csv.reader(p.open()):
            kind, tid, cid, seq, stamp, value = row
            id = f"{tid}-{cid}-{seq}"
            if kind == "S":
                sent[id] = int(stamp)
                scheduled[id] = int(value)
            else:
                received[id] = int(stamp)
                status[id] = int(value)
    first = min(scheduled.values())
    lo = first + 10000000
    hi = first + duration * 1000000
    cohort = [k for k, t in scheduled.items() if lo <= t < hi]
    complete = [k for k in cohort if k in received]
    cohort_set = set(cohort)
    latency = np.array([(received[k] - sent[k]) / 1000 for k in complete])
    corrected = np.array([(received[k] - scheduled[k]) / 1000 for k in complete])
    result = {
        "sent": len(sent),
        "completed": len(received),
        "measurement_sent": len(cohort),
        "measurement_completed": len(complete),
        "outstanding": len(sent) - len(received),
        "cohort_missing": len(cohort) - len(complete),
        "http_errors": sum(status[k] != 200 for k in received),
        "mean_ms": float(latency.mean()),
        "p50_ms": float(np.quantile(latency, 0.5)),
        "p95_ms": float(np.quantile(latency, 0.95)),
        "p99_ms": float(np.quantile(latency, 0.99)),
        "scheduled_p99_ms": float(np.quantile(corrected, 0.99)),
        "send_lag_p99_ms": float(
            np.quantile([(sent[k] - scheduled[k]) / 1000 for k in cohort], 0.99)
        ),
        "window_rps": sum(lo <= v < hi for v in received.values()) / (duration - 10),
        "cohort_success_rps": sum(status[k] == 200 for k in complete) / (duration - 10),
        "lo": lo,
        "hi": hi,
    }
    nginx = {}
    for row in csv.reader((stage / "nginx.csv").open()):
        if len(row) == 8 and row[0] in sent:
            nginx[row[0]] = (
                int(float(row[1]) * 1e6) - int(float(row[2]) * 1e6),
                int(float(row[1]) * 1e6),
            )
    gaps = [max(0, (nginx[k][0] - sent[k]) / 1000) for k in complete if k in nginx]
    result["pre_nginx_p99_ms"] = float(np.quantile(gaps, 0.99)) if gaps else None
    result["nginx_matched"] = len(gaps)
    timeline = []
    for sec in range(duration + 11):
        t = first + sec * 1000000
        before = sum(s <= t and (k not in nginx or nginx[k][0] > t) for k, s in sent.items())
        outstanding = sum(
            s <= t and (k not in received or received[k] > t) for k, s in sent.items()
        )
        timeline.append(
            {"second": sec, "client_outstanding": outstanding, "before_nginx_estimate": before}
        )
    (stage / "queue.json").write_text(json.dumps(timeline))
    for name in ["user-timeline-service", "post-storage-service"]:
        p = stage / (name + ".csv")
        groups = {}
        if p.exists():
            for id, op, start, end, cpu in csv.reader(p.open()):
                if id in cohort_set:
                    groups.setdefault(op, []).append((int(end) - int(start), int(cpu)))
        for op, values in groups.items():
            a = np.array(values)
            result[op + "_p99_ms"] = float(np.quantile(a[:, 0] / 1000, 0.99))
            result[op + "_mean_ms"] = float(a[:, 0].mean() / 1000)
            result[op + "_cpu_mean_ms"] = float(a[:, 1].mean() / 1000)
    result["queue_peak"] = max(x["before_nginx_estimate"] for x in timeline)
    return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True)
    p.add_argument("--variant", default="base")
    p.add_argument("--rates", type=int, nargs="+", default=[256, 1024, 2048, 4096])
    p.add_argument("--duration", type=int, default=40)
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--connections", type=int, default=64)
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--trace", type=float, default=0.2)
    p.add_argument(
        "--trace-mode", choices=["auto", "probabilistic", "const", "disabled"], default="auto"
    )
    p.add_argument("--populated", action="store_true")
    p.add_argument("--no-reset", action="store_true")
    p.add_argument("--static", action="store_true")
    args = p.parse_args()
    root = Path(args.out).resolve()
    root.mkdir(parents=True, exist_ok=True)
    file = profile(root, args.variant, args.trace, trace_mode=args.trace_mode)
    with (root / "compose.log").open("w") as log:
        if not args.no_reset:
            subprocess.run(
                compose(file, "down", "--volumes", "--remove-orphans"),
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
        if args.populated:
            overlay = profile(root, args.variant, args.trace, True, trace_mode=args.trace_mode)
            subprocess.run(
                [
                    "docker",
                    "compose",
                    "-p",
                    "socialnetwork",
                    "-f",
                    str(SOCIAL / "docker-compose.yml"),
                    "-f",
                    str(overlay),
                    "up",
                    "-d",
                    "--no-build",
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
            ready()
            time.sleep(5)
            seed(file, root)
            file = profile(root, args.variant, args.trace, trace_mode=args.trace_mode)
        subprocess.run(
            compose(file, "up", "-d", "--no-build", "--remove-orphans"),
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
        )
    ready()
    time.sleep(2)
    cs = json.loads(call(["docker", "inspect", *call(compose(file, "ps", "-q")).split()]))
    (root / "manifest.json").write_text(
        json.dumps(
            {
                "args": vars(args),
                "containers": [
                    {
                        "name": c["Name"],
                        "image": c["Image"],
                        "host": c["HostConfig"],
                        "pid": c["State"]["Pid"],
                    }
                    for c in cs
                ],
                "commit": call(["git", "rev-parse", "HEAD"]),
                "machine": call(["lscpu"]),
                "diff": call(["git", "diff"]),
            },
            indent=2,
        )
    )
    results = []
    for rate in args.rates:
        stage = root / f"{rate}"
        stage.mkdir()
        events = root / "events"
        for f in events.glob("*.csv"):
            f.write_text("")
        cmd = [
            "taskset",
            "-c",
            "0-3",
            str(SOCIAL.parent / "wrk2/wrk"),
            f"-t{args.threads}",
            f"-c{args.connections}",
            f"-d{args.duration}s",
            f"-R{rate}",
            "-D",
            "fixed",
            "-L",
            "-r",
            "http://localhost:8080/wrk2-api/user-timeline/read?user_id=0&start=0&stop=10",
        ]
        if args.static:
            cmd[-1] = "http://localhost:8080/bench-static"
        env = dict(os.environ, BENCH_EVENTS_DIR=str(stage), BENCH_DRAIN_SECONDS="10")
        (stage / "command.json").write_text(json.dumps(cmd))
        print("START", args.variant, "populated", args.populated, rate, flush=True)
        with (stage / "wrk.log").open("w") as log, (stage / "metrics.jsonl").open("w") as metrics:
            proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env)
            deadline = time.monotonic() + args.duration + 25
            while proc.poll() is None:
                sample = stats(cs)
                try:
                    sample["generator_stat"] = Path(f"/proc/{proc.pid}/stat").read_text()
                except FileNotFoundError:
                    pass
                metrics.write(json.dumps(sample) + "\n")
                metrics.flush()
                if time.monotonic() > deadline:
                    proc.kill()
                    raise RuntimeError("Generator watchdog")
                time.sleep(1)
            assert proc.returncode == 0
        time.sleep(2)
        for f in events.glob("*.csv"):
            (stage / f.name).write_bytes(f.read_bytes())
        result = summarize(stage, args.duration)
        result.update(
            rate=rate,
            variant=args.variant,
            populated=args.populated,
            repeat=args.repeat,
            connections=args.connections,
            trace=args.trace,
            duration=args.duration,
            static=args.static,
        )
        (stage / "summary.json").write_text(json.dumps(result, indent=2))
        results.append(result)
        (root / "summary.json").write_text(json.dumps(results, indent=2))
        print("END", json.dumps(result), flush=True)
        try:
            q = urllib.parse.urlencode(
                {
                    "service": "nginx-web-server",
                    "start": result["lo"],
                    "end": result["hi"],
                    "limit": 100,
                }
            )
            (stage / "traces.json").write_bytes(
                urllib.request.urlopen("http://localhost:16686/api/traces?" + q, timeout=30).read()
            )
        except Exception as e:
            (stage / "trace-error.txt").write_text(str(e))
        for f in list(stage.glob("*.csv")) + list(stage.glob("*.jsonl")):
            with gzip.open(str(f) + ".gz", "wb") as out:
                out.write(f.read_bytes())
            f.unlink()
        time.sleep(8)
    health = json.loads(call(["docker", "inspect", *call(compose(file, "ps", "-aq")).split()]))
    (root / "health.json").write_text(
        json.dumps(
            [
                {"name": c["Name"], "state": c["State"], "restarts": c["RestartCount"]}
                for c in health
            ],
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
