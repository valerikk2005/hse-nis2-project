# wrk2 from DeathStarBench (the `dsb` build context is the DSB checkout) with lua-socket for its
# social-network scripts, plus python3-aiohttp for scripts/init_social_graph.py and iproute2 for
# scripts/netem.sh.
#
# wrk2 is patched to take time from CLOCK_MONOTONIC instead of gettimeofday(): a step of the
# wall clock (NTP, VM time sync) otherwise adds its size to the latency of requests in flight
# and can trip wrk2's `now > actual_latency_start` assertion.
#
# A second patch writes one line per request when WRK_REQLOG=<prefix> is set
# (<prefix>.<thread>.csv: thread, seq, connection, scheduled / sent / done time in
# CLOCK_MONOTONIC us, HTTP status; done=0 for requests still in flight at the end).
# Note: this wrk2 (DSB fork) measures latency from the actual send, not from the scheduled
# time, and sends on schedule without waiting for the previous response (HTTP pipelining).
FROM ubuntu:22.04 AS builder
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
       build-essential ca-certificates libssl-dev patch zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*
COPY --from=dsb wrk2 /src/wrk2
COPY wrk2-monotonic-clock.patch wrk2-request-log.patch /src/
RUN patch -d /src/wrk2 -p1 < /src/wrk2-monotonic-clock.patch \
    && patch -d /src/wrk2 -p1 < /src/wrk2-request-log.patch \
    && make -C /src/wrk2 -j"$(nproc)"

FROM ubuntu:22.04
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
       ca-certificates curl iproute2 libssl3 lua-socket python3-minimal python3-aiohttp zstd \
    && rm -rf /var/lib/apt/lists/*
COPY --from=builder /src/wrk2/wrk /usr/local/bin/wrk
ENV LUA_PATH="/usr/share/lua/5.1/?.lua;/usr/share/lua/5.1/?/init.lua;;" \
    LUA_CPATH="/usr/lib/x86_64-linux-gnu/lua/5.1/?.so;;"
