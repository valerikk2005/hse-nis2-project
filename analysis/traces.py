"""Spans of one run (OTLP JSON lines from the collector's file exporter) -> tables.

Used by analysis/report.py; also runnable on one run for a quick look:
  python3 analysis/traces.py results/pilot/knee-r00400

Definitions (see docs/experiments.md, "Queue"):
  For an RPC from caller C to service S there is a client span in C and, as its child, a
  server span in S. The client span opens before C takes a connection from its pool
  (ClientPool::Pop), the server span opens when a thread of S has read the request.
    Q_wait(S, t)  calls of S whose client span has started and whose server span has not:
                  waiting for a pooled connection, network, S's thread to wake up and get CPU,
                  request parsing.
    N_busy(S, t)  server spans of S open at t.
    N_dep(S, t)   of those, the ones with at least one child client span open at t
                  (S waits for its own dependencies, incl. its databases).
    N_own(S, t)   = N_busy - N_dep: S's own work, incl. waiting for CPU inside the handler.
  A database has no server span; "in DB" (client span open) includes network and the DB's
  own queue.
Counts are estimated as count / sampling ratio (head sampling at nginx: unbiased by latency).
"""
import gzip
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

DB_KINDS = (("mongo", "mongodb"), ("redis", "redis"), ("mmc", "memcached"), ("memcached", "memcached"))


def load_spans(run):
    rows = []
    with gzip.open(Path(run) / "spans.json.gz", "rt") as f:
        for line in f:
            d = json.loads(line)
            for rs in d["resourceSpans"]:
                svc = next(a["value"]["stringValue"] for a in rs["resource"]["attributes"] if a["key"] == "service.name")
                for ss in rs["scopeSpans"]:
                    for s in ss["spans"]:
                        wid = ""
                        for a in s.get("attributes", []):
                            if a["key"] == "wrk_id":
                                wid = a["value"].get("stringValue", "")
                        rows.append((s["traceId"], s["spanId"], s.get("parentSpanId", ""), svc, s["name"],
                                     int(s["startTimeUnixNano"]) // 1000, int(s["endTimeUnixNano"]) // 1000, wid))
    df = pd.DataFrame(rows, columns=["trace", "span", "parent", "service", "name", "start", "end", "wrk_id"])
    return df.drop_duplicates("span")


def db_container(service, name):
    """DB container behind a client span without a server child (DSB naming)."""
    prefix = {"user-mention-service": "user", "url-shorten-service": "url-shorten"}.get(
        service, service.removesuffix("-service"))
    for key, kind in DB_KINDS:
        if key in name:
            return f"{prefix}-{kind}"
    return None


def annotate(df):
    """Adds callee (service a client span calls, or its DB) and the server child of a client span."""
    by_span = df.set_index("span")
    child_server = {}
    kids = df[df["parent"] != ""]
    # a server child is a child span in another service
    par_svc = by_span["service"].reindex(kids["parent"]).to_numpy()
    cross = kids[kids["service"].to_numpy() != par_svc]
    for p, s, svc in zip(cross["parent"], cross["span"], cross["service"]):
        child_server[p] = (s, svc)
    df = df.copy()
    df["server_child"] = df["span"].map(lambda s: child_server.get(s, (None, None))[0])
    df["callee"] = df["span"].map(lambda s: child_server.get(s, (None, None))[1])
    is_client = df["name"].str.endswith("_client")
    nodb = is_client & df["callee"].isna()
    df.loc[nodb, "callee"] = [db_container(s, n) for s, n in zip(df.loc[nodb, "service"], df.loc[nodb, "name"])]
    df["kind"] = np.where(is_client & df["server_child"].notna(), "rpc_client",
                 np.where(is_client & df["callee"].notna(), "db_client",
                 np.where(df["name"].str.endswith("_server"), "server", "other")))
    return df


def complete_traces(df, expected=29):
    n = df.groupby("trace").size()
    return set(n[n == expected].index)


# ------------------------------------------------------------------ queue (sweep line)

def count_series(starts, ends, grid):
    """Number of intervals [start, end) open at each grid time."""
    s = np.sort(np.asarray(starts))
    e = np.sort(np.asarray(ends))
    return np.searchsorted(s, grid, side="right") - np.searchsorted(e, grid, side="right")


def union_open(intervals_by_parent, parents, grid):
    """For each grid time, number of parents with >= 1 of their child intervals open."""
    # merge each parent's children into disjoint intervals, then count like plain intervals
    st, en = [], []
    for p in parents:
        iv = sorted(intervals_by_parent.get(p, ()))
        cur = None
        for a, b in iv:
            if cur and a <= cur[1]:
                cur[1] = max(cur[1], b)
            else:
                if cur:
                    st.append(cur[0]); en.append(cur[1])
                cur = [a, b]
        if cur:
            st.append(cur[0]); en.append(cur[1])
    return count_series(st, en, grid)


def queue_series(df, w0, w1, sampling, step_us=1000):
    """Per service: Q_wait, N_busy, N_dep, N_own (and in-DB for DB containers) on a 1 ms grid
    inside [w0, w1) (Unix us), scaled by 1/sampling. Returns (grid, {(service, metric): array})."""
    grid = np.arange(w0, w1, step_us)
    out = {}
    scale = 1.0 / sampling
    rpc = df[df["kind"] == "rpc_client"]
    srv = df.set_index("span")
    for callee, g in rpc.groupby("callee"):
        sstart = srv.loc[g["server_child"], "start"].to_numpy()
        out[(callee, "Q_wait")] = count_series(g["start"].to_numpy(), np.maximum(sstart, g["start"].to_numpy()), grid) * scale
    children = defaultdict(list)
    for p, a, b in zip(df.loc[df["kind"].isin(["rpc_client", "db_client"]), "parent"],
                       df.loc[df["kind"].isin(["rpc_client", "db_client"]), "start"],
                       df.loc[df["kind"].isin(["rpc_client", "db_client"]), "end"]):
        children[p].append((a, b))
    servers = df[df["kind"] == "server"]
    for svc, g in servers.groupby("service"):
        busy = count_series(g["start"], g["end"], grid)
        dep = union_open(children, g["span"], grid)
        out[(svc, "N_busy")] = busy * scale
        out[(svc, "N_dep")] = dep * scale
        out[(svc, "N_own")] = (busy - dep) * scale
    # nginx: its location span plays the server, compose_post_client its dependency
    ng = df[(df["service"] == "nginx-web-server") & (df["name"] == "/wrk2-api/post/compose") & (df["parent"] != "")]
    if len(ng):
        busy = count_series(ng["start"], ng["end"], grid)
        dep = union_open(children, ng["span"], grid)
        out[("nginx-thrift", "N_busy")] = busy * scale
        out[("nginx-thrift", "N_dep")] = dep * scale
        out[("nginx-thrift", "N_own")] = (busy - dep) * scale
    for db, g in df[df["kind"] == "db_client"].groupby("callee"):
        out[(db, "in_db")] = count_series(g["start"], g["end"], grid) * scale
    return grid, out


def entry_series(req, acc, w0, w1, step_us=1000):
    """Exact (all requests) entry-side counts on a 1 ms grid from the wrk2 and nginx logs:
    Q_client  scheduled, not yet sent (inside wrk2);
    Q_conn    sent, nginx has not started it (socket buffer / pipelined behind earlier
              requests of the same connection / nginx event loop);
    N_nginx   nginx working on it;
    Q_back    nginx done, response not yet read by wrk2."""
    grid = np.arange(w0, w1, step_us)
    j = join_entry(req, acc)
    done = np.where(j["done_us"] > 0, j["done_us"], np.iinfo(np.int64).max)
    ng_s = j["ng_start"].fillna(np.iinfo(np.int64).max).astype(np.int64)
    ng_e = j["ng_end"].fillna(np.iinfo(np.int64).max).astype(np.int64)
    return grid, {
        "Q_client": count_series(j["sched_us"], j["sent_us"], grid),
        "Q_conn": count_series(j["sent_us"], np.maximum(ng_s, j["sent_us"]), grid),
        "N_nginx": count_series(np.minimum(ng_s, ng_e), ng_e, grid),
        "Q_back": count_series(np.minimum(ng_e, done), done, grid),
        "in_system": count_series(j["sent_us"], done, grid),
    }


def load_requests(run):
    req = pd.read_csv(Path(run) / "requests.csv.gz")
    # wrk2 calls request() once in thread 0's Lua state before the run (script_verify_request),
    # so that thread's Lua counter (the X-Request-Id) is one ahead of the C counter in the log.
    lua_seq = req["seq"] + (req["tid"] == 0).astype(int)
    req["id"] = req["tid"].astype(str) + "-" + lua_seq.astype(str)
    return req


def load_access(run):
    rows = []
    with gzip.open(Path(run) / "access.log.gz", "rt") as f:
        for line in f:
            p = line.split()
            if len(p) >= 7 and p[6] == "/wrk2-api/post/compose":
                end = int(round(float(p[0]) * 1e6))
                rows.append((p[5], end - int(round(float(p[1]) * 1e6)), end, int(p[2]), int(p[3]), int(p[4])))
    return pd.DataFrame(rows, columns=["id", "ng_start", "ng_end", "ng_status", "ng_conn", "ng_nreq"])


def join_entry(req, acc):
    return req.merge(acc, on="id", how="left")


# ------------------------------------------------------------------ critical path

def critical_path(spans):
    """Critical path of one trace (DataFrame rows of one trace) as {component: us}, plus the
    slack of each phase-1 branch of compose_post_server.

    Walk back from the end of a span: among its children that ended before the cursor, the
    one that ended last is on the path; the gap between its end and the cursor is the parent's
    own time; continue from that child's start; recurse into the child. Parallel siblings that
    ended earlier are not on the path. The segments add up to the root's duration exactly.
    Own time of an RPC client span (pool, network, server thread wake-up) is booked as
    "<callee> (rpc)", time in a DB client span as the DB container.
    """
    by_id = {r.span: r for r in spans.itertuples()}
    kids = defaultdict(list)
    roots = []
    for r in by_id.values():
        (kids[r.parent] if r.parent in by_id else roots).append(r)
    if not roots:
        return None
    root = max(roots, key=lambda r: r.end - r.start)
    out = defaultdict(float)

    def label(r):
        if r.kind == "rpc_client":
            return f"{r.callee} (rpc)"
        if r.kind == "db_client":
            return r.callee
        return "nginx-thrift" if r.service == "nginx-web-server" else r.service

    def walk(r, bound):
        t = min(bound, r.end)
        me = label(r)
        # an RPC client span's own time is split: before its server child starts ("in": pool,
        # network, callee thread wake-up and CPU) and after the child ends ("back": response,
        # caller thread wake-up and CPU)
        me_back = me.replace("(rpc)", "(rpc back)")
        me_in = me.replace("(rpc)", "(rpc in)")
        for c in sorted(kids[r.span], key=lambda c: c.end, reverse=True):
            if c.start >= t:
                continue
            c_end = min(c.end, t)
            out[me_back] += t - c_end
            walk(c, c_end)
            t = max(c.start, r.start)
            if t <= r.start:
                break
        out[me_in] += max(t - r.start, 0)

    walk(root, root.end)
    res = dict(out)
    res["total"] = root.end - root.start
    # phase 1 of ComposePost: which branch blocked, and the others' slack
    cps = [r for r in by_id.values() if r.name == "compose_post_server"]
    if cps:
        ph1 = [c for c in kids[cps[0].span] if c.name in (
            "compose_text_client", "compose_creator_client", "compose_media_client", "compose_unique_id_client")]
        if len(ph1) == 4:
            last = max(ph1, key=lambda c: c.end)
            res["phase1_blocking"] = last.name.removeprefix("compose_").removesuffix("_client")
            for c in ph1:
                res[f"slack_{c.name.removeprefix('compose_').removesuffix('_client')}"] = last.end - c.end
    return res


def critical_paths(df, traces):
    rows = []
    sub = df[df["trace"].isin(traces)]
    for tr, g in sub.groupby("trace"):
        cp = critical_path(g)
        if cp:
            root = g[g["parent"] == ""]
            cp["trace"] = tr
            cp["root_start"] = int(root["start"].min()) if len(root) else int(g["start"].min())
            wid = g.loc[g["wrk_id"] != "", "wrk_id"]
            cp["wrk_id"] = wid.iloc[0] if len(wid) else ""
            rows.append(cp)
    return pd.DataFrame(rows)


if __name__ == "__main__":
    run = Path(sys.argv[1])
    meta = json.loads((run / "meta.json").read_text())
    w0, w1 = (int(x * 1e6) for x in meta["window"])
    df = annotate(load_spans(run))
    full = complete_traces(df)
    print(f"spans {len(df)}, traces {df['trace'].nunique()}, complete {len(full)}, "
          f"with wrk_id {(df['wrk_id'] != '').sum()}")
    grid, q = queue_series(df, w0, w1, meta["args"]["sampling"] or 1)
    for (svc, m), v in sorted(q.items()):
        print(f"  {svc:26} {m:7} mean {v.mean():6.3f}  p99 {np.percentile(v, 99):6.1f}")
    cp = critical_paths(df, full)
    print(cp.drop(columns=["trace", "root_start", "wrk_id"]).describe().T[["mean", "50%"]].round(0).to_string())
