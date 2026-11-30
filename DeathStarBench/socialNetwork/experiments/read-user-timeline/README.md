# Empty user-timeline workload example

This example runs the repository's wrk2 on the host against the eight-container
read-user-timeline deployment. It tests HTTP 200 responses without validating
response bodies or inserting users or posts. It does not identify a bottleneck
or reproduce particular paper results.

Each server container has a 1 CPU quota, 1 GiB RAM limit, and no swap allowance.
These are quotas, not dedicated CPU cores. The host workload generator is not
subject to those container limits. Tracing uses the original probabilistic sampling: 20% for Nginx root spans
and 10% for C++ root spans. Downstream spans inherit their parent sampling
decision, so these percentages are not multiplied at each hop. Jaeger retains
at most 10,000 traces in memory. Trace exports are small diagnostic samples,
not request accounting.

## Build

From the repository root:

```bash
git submodule update --init --recursive DeathStarBench/wrk2/deps/luajit
make -C DeathStarBench/wrk2 -j2
cd DeathStarBench/socialNetwork
DOCKER_BUILDKIT=0 docker compose -f docker-compose.read-user-timeline.yml build user-timeline-service
```

The host build requires a C toolchain, make, OpenSSL development libraries, and
zlib development libraries. The workload script uses no LuaSocket dependency.
The two C++ services share the same locally built application image. The other
images are inherited unchanged from the base Compose configuration.

## Run

From `DeathStarBench/socialNetwork`:

```bash
python3 experiments/read-user-timeline/run.py --reset
```

`--reset` removes containers and volumes in the `socialnetwork` Compose project,
including services from its full deployment. It then starts only the eight
services in the restricted configuration. The runner verifies the actual Docker
limits and empty MongoDB collections and Redis before sending workload.

Defaults:

- Rates: 100, 252, 500, 1,000, 2,000, and 4,000 requests/second.
- Four generator threads and 64 total persistent connections.
- Fixed request spacing and a fixed user ID of 0, with start=0 and stop=10.
- Forty seconds per rate, including approximately ten seconds of calibration
  and thirty seconds represented in the latency histogram.
- Ten seconds of cooldown between rates; there is no separate cooldown after
  the last rate. Trace export and health checks may add a little time.

```bash
python3 experiments/read-user-timeline/run.py --reset \
  --rates 100 252 500 1000 2000 4000 \
  --threads 4 --connections 64 --duration 40 --pause 10
```

Rates and connection counts must be divisible by the thread count. This avoids
the fork's integer division changing the intended total rate. The request URL is
`http://localhost:8080/wrk2-api/user-timeline/read?user_id=0&start=0&stop=10`.

Each run produces `results/<UTC timestamp>/summary.csv` and per-rate directories
with the exact command, raw wrk2 output, HTTP counters, latency percentiles,
container health, trace samples, and one-second cgroup metrics. Metadata records
image IDs, the source commit, LuaJIT revision, resolved Compose configuration,
and database emptiness before and after the sequence. Copies of the runner and
Lua script are saved with the results. Results are ignored by Git.

The runner continues across HTTP or socket errors so the requested rate sequence
is preserved; those errors remain visible in the summary. It stops for generator
failure, its external watchdog, or a container restart/OOM. A completed sequence
is not automatically a successful HTTP-status check: inspect `status_check_passed`
and the error columns.

## Measurement interpretation

- HTTP status counters cover completed responses over the entire process run,
  including calibration. Only HTTP 200 counts as success.
- Achieved requests/second uses all completed responses and the reported runtime.
- The latency histogram resets after calibration. Its sample count therefore
  differs from the HTTP counters. Calibration occurs after approximately
  `10 seconds + connections per thread in milliseconds`.
- This fork records actual-send-to-response latency. It is not labeled as
  upstream wrk2's coordinated-omission-corrected latency.
- `outstanding_at_stop` is sent minus completed requests. The fork does not drain
  outstanding requests at the deadline, so this is not a permanent failure count.
- `timeout_events` is the fork's periodic timeout counter, not a count of unique
  lost requests. Socket errors and non-200 responses are recorded separately.
- Cgroup CPU counters are cumulative microseconds. Their deltas divided by
  elapsed wall time give CPU usage; throttling counters show quota enforcement.
  Memory is recorded in bytes, together with memory/OOM events. Generator CPU
  ticks and RSS are recorded separately from the containers.
- There is no per-request logging and no response-body assertion. The Lua status
  callback itself has overhead and stays enabled consistently across all rates.

The empty request still visits Nginx, User Timeline, User Timeline Redis,
User Timeline MongoDB, and Post Storage. Post Storage returns before consulting
its MongoDB or Memcached, but both are present for service initialization.

## Cleanup

```bash
docker compose -p socialnetwork -f docker-compose.read-user-timeline.yml down --volumes
```

The runner leaves the stack running after the sequence, with the databases empty.
Jaeger is available at http://localhost:16686.
