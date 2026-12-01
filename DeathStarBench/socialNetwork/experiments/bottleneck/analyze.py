import argparse, csv, gzip, json
from pathlib import Path
import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "figure.dpi": 150})


def loadmetrics(stage):
    p = stage / "metrics.jsonl.gz"
    return [json.loads(x) for x in gzip.open(p, "rt")]


def resource(stage, s):
    rows = [r for r in loadmetrics(stage) if s["lo"] <= r["wall_us"] <= s["hi"]]
    if len(rows) < 2:
        return {}
    a, b = rows[0], rows[-1]
    dt = b["mono"] - a["mono"]
    out = {}
    for name in a["services"]:
        x = a["services"][name]
        y = b["services"][name]
        c0 = x["cpu"]
        c1 = y["cpu"]
        out[name] = {
            "cores": (c1["usage_usec"] - c0["usage_usec"]) / 1e6 / dt,
            "throttled_fraction": (c1["nr_throttled"] - c0["nr_throttled"])
            / max(1, c1["nr_periods"] - c0["nr_periods"]),
            "memory_mib": max(r["services"][name]["memory"] for r in rows) / 2**20,
            "tcp_recv_peak": max(r["services"][name].get("tcp_recv_bytes", 0) for r in rows),
        }
    c0 = np.array(list(map(int, a["host_cpu"].split()[1:9])))
    c1 = np.array(list(map(int, b["host_cpu"].split()[1:9])))
    delta = c1 - c0
    out["host_busy_percent"] = 100 * (delta.sum() - delta[3] - delta[4]) / delta.sum()
    try:

        def ticks(r):
            t = r["generator_stat"].split(") ", 1)[1].split()
            return int(t[11]) + int(t[12])

        out["generator_cores"] = (ticks(b) - ticks(a)) / 100 / dt
    except (KeyError, ValueError):
        out["generator_cores"] = None
    return out


def intervals_union(items, lo, hi):
    items = sorted((max(a, lo), min(b, hi)) for a, b in items if b > lo and a < hi)
    total = 0
    end = lo
    for a, b in items:
        total += max(0, b - max(end, a))
        end = max(end, b)
    return total


def breakdown(stage, s):
    records = {}
    client = {}
    for file in stage.glob("client-*.csv.gz"):
        for kind, tid, cid, seq, t, v in csv.reader(gzip.open(file, "rt")):
            client.setdefault(f"{tid}-{cid}-{seq}", {})[kind] = int(t)
    frontend = {}
    for row in csv.reader(gzip.open(stage / "nginx.csv.gz", "rt")):
        if len(row) == 8:
            frontend[row[0]] = (
                int(float(row[1]) * 1e6) - int(float(row[2]) * 1e6),
                int(float(row[1]) * 1e6),
            )
    for name in ["user-timeline-service", "post-storage-service"]:
        p = stage / (name + ".csv.gz")
        if p.exists():
            for id, op, start, end, cpu in csv.reader(gzip.open(p, "rt")):
                records.setdefault(id, {})[op] = (int(start), int(end))
    rows = []
    for id, ops in records.items():
        if "user_handler" not in ops:
            continue
        a, b = ops["user_handler"]
        if not s["lo"] <= a < s["hi"]:
            continue
        dep = intervals_union(
            [
                v
                for k, v in ops.items()
                if k in ["redis", "mongo", "mongo_pool", "post_rpc", "post_pool"]
            ],
            a,
            b,
        )
        if id not in client or "R" not in client[id]:
            continue
        rows.append(
            {
                "id": id,
                "handler_us": b - a,
                "dependency_union_us": dep,
                "residual_us": max(0, b - a - dep),
                "operations": ops,
                "client": client[id],
                "nginx": frontend.get(id),
                "client_duration_us": client[id]["R"] - client[id]["S"],
            }
        )
    return sorted(rows, key=lambda x: x["client_duration_us"], reverse=True)


def trace_example(stage, out):
    traces = json.loads((stage / "traces.json").read_text()).get("data") or []
    traces = [
        t
        for t in traces
        if {"nginx-web-server", "user-timeline-service", "post-storage-service"}
        <= {p["serviceName"] for p in t["processes"].values()}
        and all(
            ref["spanID"] in {s["spanID"] for s in t["spans"]}
            for s in t["spans"]
            for ref in s.get("references", [])
        )
    ]
    if not traces:
        return
    trace = max(traces, key=lambda t: max(s["duration"] for s in t["spans"]))
    spans = sorted(trace["spans"], key=lambda s: (s["startTime"], -s["duration"]))
    origin = min(s["startTime"] for s in spans)
    labels = []
    bench_id = None
    fig, ax = plt.subplots(figsize=(11, 5))
    for i, span in enumerate(spans):
        name = trace["processes"][span["processID"]]["serviceName"]
        labels.append(name + "\n" + span["operationName"])
        ax.barh(i, span["duration"] / 1000, left=(span["startTime"] - origin) / 1000)
        for tag in span["tags"]:
            if tag["key"] == "bench.id":
                bench_id = tag["value"]
    ax.set_yticks(range(len(labels)), labels, fontsize=8)
    ax.invert_yaxis()
    ax.set_xlabel("мс от начала первого span; ожидание до Nginx сюда не входит")
    ax.set_title("Реальная трасса Jaeger: " + trace["traceID"])
    ax.grid(axis="x", alpha=0.3)
    fig.tight_layout()
    fig.savefig(out / "jaeger-example.png")
    plt.close(fig)
    (out / "jaeger-example.json").write_text(
        json.dumps(
            {
                "case": stage.parent.name,
                "rate": stage.name,
                "traceID": trace["traceID"],
                "benchID": bench_id,
                "span_count": len(spans),
                "trace": trace,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(HERE / "data"))
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    root = Path(args.data)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    results = []
    for p in sorted(root.glob("*/*/summary.json")):
        s = json.loads(p.read_text())
        if not isinstance(s, dict) or "rate" not in s:
            continue
        s["case"] = p.parent.parent.name
        s["path"] = str(p.parent)
        s["resources"] = resource(p.parent, s)
        results.append(s)
    (out / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))
    keys = [
        "case",
        "variant",
        "populated",
        "repeat",
        "rate",
        "duration",
        "sent",
        "completed",
        "outstanding",
        "cohort_missing",
        "mean_ms",
        "p50_ms",
        "p95_ms",
        "p99_ms",
        "scheduled_p99_ms",
        "send_lag_p99_ms",
        "window_rps",
        "queue_peak",
        "pre_nginx_p99_ms",
    ]
    with (out / "results.csv").open("w") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows({k: r.get(k) for k in keys} for r in results)
    mainrows = [r for r in results if r["case"].startswith("empty-r")]
    colors = {"base": "#d1495b", "user2": "#00798c", "nginx3": "#edae49"}
    labels = {
        "base": "Исходная: User Timeline 1 CPU",
        "user2": "User Timeline 2 CPU",
        "nginx3": "Контроль: Nginx 3 CPU",
    }
    if mainrows:
        fig, axs = plt.subplots(1, 3, figsize=(14, 4))
        for v in colors:
            data = [r for r in mainrows if r["variant"] == v]
            rates = sorted({r["rate"] for r in data})
            for ax, key, title in zip(
                axs,
                ["p99_ms", "window_rps", "queue_peak"],
                ["p99, мс", "Завершено в окне, запросов/с", "Оценка очереди до Nginx, максимум"],
            ):
                groups = [np.array([r[key] for r in data if r["rate"] == rate]) for rate in rates]
                if not groups:
                    continue
                y = np.array([np.median(g) for g in groups])
                low = np.array([g.min() for g in groups])
                high = np.array([g.max() for g in groups])
                ax.errorbar(
                    rates,
                    y,
                    yerr=[y - low, high - y],
                    marker="o",
                    capsize=4,
                    label=labels[v],
                    color=colors[v],
                )
                ax.set_title(title)
                ax.set_xlabel("Заданная интенсивность, запросов/с")
                ax.grid(alpha=0.3)
        axs[0].set_yscale("log")
        axs[2].set_yscale("symlog", linthresh=2)
        axs[0].legend(fontsize=7)
        fig.tight_layout()
        fig.savefig(out / "causal.png")
        plt.close(fig)
        fig, axs = plt.subplots(1, 2, figsize=(11, 4))
        for v in colors:
            data = [r for r in mainrows if r["variant"] == v]
            rates = sorted({r["rate"] for r in data})
            for ax, key in zip(axs, ["cores", "throttled_fraction"]):
                ax.plot(
                    rates,
                    [
                        np.median(
                            [
                                r["resources"]["user-timeline-service"][key]
                                for r in data
                                if r["rate"] == rate
                            ]
                        )
                        for rate in rates
                    ],
                    "-o",
                    label=labels[v],
                    color=colors[v],
                )
        axs[0].set_title("CPU User Timeline, ядра")
        axs[1].set_title("Доля периодов с CPU throttling")
        for ax in axs:
            ax.set_xlabel("Запросов/с")
            ax.grid(alpha=0.3)
        axs[0].legend(fontsize=7)
        fig.tight_layout()
        fig.savefig(out / "cpu.png")
        plt.close(fig)
        base = [r for r in mainrows if r["variant"] == "base"]
        fig, ax = plt.subplots(figsize=(7, 4))
        for key, label in [
            ("mean_ms", "Среднее"),
            ("p50_ms", "Медиана"),
            ("p95_ms", "p95"),
            ("p99_ms", "p99"),
        ]:
            rates = sorted({r["rate"] for r in base})
            vals = np.array(
                [np.median([r[key] for r in base if r["rate"] == rate]) for rate in rates]
            )
            ax.plot(rates, vals / vals[0], "-o", label=label)
        ax.set_yscale("log")
        ax.set_ylabel("Рост относительно низкой нагрузки, раз")
        ax.set_xlabel("Запросов/с")
        ax.legend()
        ax.grid(alpha=0.3)
        fig.tight_layout()
        fig.savefig(out / "relative.png")
        plt.close(fig)
        selected = max((r for r in base if r["repeat"] == 1), key=lambda r: r["rate"])
        q = json.loads((Path(selected["path"]) / "queue.json").read_text())
        m = loadmetrics(Path(selected["path"]))
        fig, axs = plt.subplots(2, 1, figsize=(8, 5))
        axs[0].plot(
            [x["second"] for x in q],
            [x["client_outstanding"] for x in q],
            label="Отправлено, ответ ещё не получен",
        )
        axs[0].plot(
            [x["second"] for x in q],
            [x["before_nginx_estimate"] for x in q],
            label="До начала обработки Nginx",
        )
        axs[0].legend()
        axs[0].set_ylabel("Запросы")
        axs[0].set_title(f'Исходная конфигурация, {selected["rate"]} запросов/с')
        for name in ["nginx-thrift", "user-timeline-service", "user-timeline-mongodb"]:
            axs[1].plot(
                [(x["wall_us"] - (selected["lo"] - 10000000)) / 1e6 for x in m],
                [x["services"][name].get("tcp_recv_bytes", 0) / 1024 for x in m],
                label=name,
            )
        axs[1].set_ylabel("TCP Recv-Q, КиБ")
        axs[1].legend()
        axs[1].set_xlabel("Секунды от начала подачи")
        for ax in axs:
            ax.axvline(10, ls="--", color="gray")
            ax.axvline(selected["duration"], ls="--", color="gray")
            ax.grid(alpha=0.3)
        fig.tight_layout()
        fig.savefig(out / "queue.png")
        plt.close(fig)
        details = breakdown(Path(selected["path"]), selected)
        trace_example(Path(selected["path"]), out)
        (out / "critical-path-examples.json").write_text(json.dumps(details[:20], indent=2))
        if details:
            d = details[0]
            origin = d["client"]["S"]
            fig, axs = plt.subplots(2, 1, figsize=(8, 5))
            axs[0].barh("Клиент: отправка → ответ", d["client_duration_us"] / 1000, left=0)
            if d["nginx"]:
                a, b = d["nginx"]
                axs[0].barh("Nginx: обработка", (b - a) / 1000, left=(a - origin) / 1000)
                axs[0].barh("До Nginx (оценка)", max(0, a - origin) / 1000, left=0)
            axs[0].set_xlabel("мс от фактической отправки")
            axs[0].set_title("Один медленный запрос: " + d["id"])
            origin = d["operations"]["user_handler"][0]
            for name, (a, b) in d["operations"].items():
                axs[1].barh(name, (b - a) / 1000, left=(a - origin) / 1000)
            axs[1].set_xlabel("мс от входа User Timeline (увеличенный масштаб)")
            fig.tight_layout()
            fig.savefig(out / "critical.png")
            plt.close(fig)
    if mainrows:
        high = [r for r in mainrows if r["variant"] == "base" and r["rate"] == 1792]
        if high:
            names = list(high[0]["resources"].keys())
            names = [n for n in names if isinstance(high[0]["resources"][n], dict)]
            fig, axs = plt.subplots(1, 2, figsize=(13, 5))
            axs[0].bar(
                names, [np.median([r["resources"][n]["cores"] for r in high]) for n in names]
            )
            axs[0].set_ylabel("Использовано CPU, ядра")
            axs[1].bar(names, [max(r["resources"][n]["memory_mib"] for r in high) for n in names])
            axs[1].set_ylabel("Максимум memory.current, МиБ")
            for ax in axs:
                ax.tick_params(axis="x", rotation=65)
                ax.grid(axis="y", alpha=0.3)
            fig.suptitle("Ресурсы контейнеров: baseline, 1792 запросов/с")
            fig.tight_layout()
            fig.savefig(out / "resources.png")
            plt.close(fig)
        fig, ax = plt.subplots(figsize=(8, 4))
        base = [r for r in mainrows if r["variant"] == "base"]
        rates = sorted({r["rate"] for r in base})
        for key, label in [
            ("mean_ms", "Среднее"),
            ("p50_ms", "p50"),
            ("p95_ms", "p95"),
            ("p99_ms", "p99"),
        ]:
            ax.plot(
                rates,
                [np.median([r[key] for r in base if r["rate"] == rate]) for rate in rates],
                "-o",
                label=label,
            )
        ax.set_yscale("log")
        ax.set_ylabel("Задержка, мс")
        ax.set_xlabel("Запросов/с")
        ax.grid(alpha=0.3)
        ax.legend()
        fig.tight_layout()
        fig.savefig(out / "latency.png")
        plt.close(fig)
    if mainrows:
        for key, title, name in [
            ("p99_ms", "p99, мс", "latency"),
            ("window_rps", "Завершено в окне, запросов/с", "throughput"),
            ("queue_peak", "Оценка очереди до Nginx, максимум", "queue"),
        ]:
            fig, ax = plt.subplots(figsize=(8, 4))
            for v in colors:
                data = [r for r in mainrows if r["variant"] == v]
                rates = sorted({r["rate"] for r in data})
                groups = [np.array([r[key] for r in data if r["rate"] == rate]) for rate in rates]
                y = np.array([np.median(g) for g in groups])
                low = np.array([g.min() for g in groups])
                high = np.array([g.max() for g in groups])
                ax.errorbar(
                    rates,
                    y,
                    yerr=[y - low, high - y],
                    marker="o",
                    capsize=4,
                    label=labels[v],
                    color=colors[v],
                )
            if key == "p99_ms":
                ax.set_yscale("log")
            if key == "queue_peak":
                ax.set_yscale("symlog", linthresh=2)
            ax.set_ylabel(title)
            ax.set_xlabel("Заданная интенсивность, запросов/с")
            ax.grid(alpha=0.3)
            ax.legend(fontsize=9)
            fig.tight_layout()
            fig.savefig(out / f"causal-{name}.png")
            plt.close(fig)
    populated = [r for r in results if r["populated"]]
    if populated:
        fig, ax = plt.subplots(figsize=(8, 4))
        for case in sorted({r["case"] for r in populated}):
            rows = sorted([r for r in populated if r["case"] == case], key=lambda r: r["rate"])
            ax.plot([r["rate"] for r in rows], [r["p99_ms"] for r in rows], "-o", label=case)
        ax.set_yscale("log")
        ax.set_xlabel("Запросов/с")
        ax.set_ylabel("p99, мс")
        ax.legend(fontsize=7)
        ax.grid(alpha=0.3)
        fig.tight_layout()
        fig.savefig(out / "populated.png")
        plt.close(fig)
    filled = [r for r in results if r["case"].startswith("filled-r")]
    if filled:
        fig, axs = plt.subplots(1, 2, figsize=(10, 4))
        variants = ["base", "post2"]
        names = ["Post Storage 0,5 CPU", "Post Storage 2 CPU"]
        for ax, key, label in [
            (axs[0], "p99_ms", "p99, мс"),
            (axs[1], "queue_peak", "Оценка очереди, максимум"),
        ]:
            groups = [np.array([r[key] for r in filled if r["variant"] == v]) for v in variants]
            if all(len(g) for g in groups):
                vals = np.array([np.median(g) for g in groups])
                ax.bar(names, vals, color=["#d1495b", "#00798c"])
                ax.errorbar(
                    names,
                    vals,
                    yerr=[
                        vals - np.array([g.min() for g in groups]),
                        np.array([g.max() for g in groups]) - vals,
                    ],
                    fmt="none",
                    capsize=5,
                    color="black",
                )
            ax.set_ylabel(label)
            ax.grid(axis="y", alpha=0.3)
        fig.suptitle("Заполненная горячая лента: 768 запросов/с")
        fig.tight_layout()
        fig.savefig(out / "filled-causal.png")
        plt.close(fig)
    long = [r for r in results if r["case"] == "window120"]
    if long and mainrows:
        short = next(
            r for r in mainrows if r["variant"] == "base" and r["repeat"] == 1 and r["rate"] == 1792
        )
        fig, ax = plt.subplots(figsize=(8, 4))
        for r, label in [(short, "Подача 40 с"), (long[0], "Подача 120 с")]:
            q = json.loads((Path(r["path"]) / "queue.json").read_text())
            ax.plot([x["second"] for x in q], [x["before_nginx_estimate"] for x in q], label=label)
        ax.set_xlabel("Секунды от начала подачи")
        ax.set_ylabel("Оценка ожидающих до Nginx")
        ax.legend()
        ax.grid(alpha=0.3)
        fig.tight_layout()
        fig.savefig(out / "window.png")
        plt.close(fig)
    print("Results:", len(results), "output:", out)


if __name__ == "__main__":
    main()
