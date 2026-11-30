SHELL := /bin/bash
COMPOSE := docker compose -f deploy/docker-compose.yml
PLAN ?= main

.PHONY: fetch build up init smoke prefill demo campaign process figures down

fetch:            ## DeathStarBench at the pinned commit -> third_party/
	./scripts/fetch_dsb.sh

build: fetch      ## loadgen image (patched wrk2)
	$(COMPOSE) --profile tools build loadgen

up: build         ## application + observability
	@[ -f runtime/nginx-jaeger-config.json ] || ./scripts/sampling.sh 0.2
	$(COMPOSE) up -d --wait

init:             ## register users and follows of socfb-Reed98
	./scripts/init_graph.sh socfb-Reed98

smoke:            ## one request and 30 s of wrk2 at 50 req/s
	curl -sf -X POST http://localhost:8080/wrk2-api/post/compose \
	  -d 'username=username_1&user_id=1&text=hello @username_2 http://example.com&media_ids=["1"]&media_types=["png"]&post_type=0'
	$(COMPOSE) run --rm -T loadgen wrk -D exp -t 2 -c 32 -d 30s --timeout 10s -L \
	  -s /dsb/wrk2/scripts/social-network/compose-post.lua \
	  http://nginx-thrift:8080/wrk2-api/post/compose -R 50 | sed -n '/Latency Distribution/,/^$$/p;/Requests\/sec/p'

prefill:          ## 10 text posts per user, content check, snapshot "prefill10" (once, after init)
	$(COMPOSE) run --rm -T loadgen python3 /loadgen/prefill.py --posts-per-user 10
	$(COMPOSE) run --rm -T loadgen python3 /loadgen/check_feeds.py --seed 2
	./scripts/state.sh save prefill10

demo:             ## the checkpoint-2 end-to-end scenario (~4 min) -> results/demo
	./experiments/demo.sh

campaign:         ## one campaign from a plan: make campaign PLAN=main (causal, conns, dbgrowth, fanout, nosave)
	python3 experiments/campaign.py experiments/plans/$(PLAN).json

process:          ## per-run processing of every saved run (needs spans.json.gz, cached in processed/)
	ls -d results/{main,causal,conns,dbgrowth,fanout,nosave}/*/ | xargs -P 4 -n 4 python3 analysis/report.py process

figures:          ## tables and figures of docs/experiments.md
	python3 analysis/report.py table results/main/*/ --out docs/img/main.csv
	python3 analysis/figures.py --runs 'results/main/*' --out docs/img --prefix main_
	python3 analysis/wrk2check.py results/wrk2check --out docs/img
	python3 analysis/extra_figures.py

down:             ## stop everything, keep images
	$(COMPOSE) --profile tools down -v
