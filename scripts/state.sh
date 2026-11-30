#!/usr/bin/env bash
# Saves / restores the state of the application's stores, so that every run starts from the
# same prefilled database instead of loading the graph and the posts again.
#
#   scripts/state.sh save    <name>   stop the app, tar every store volume to runtime/snapshots/<name>/
#   scripts/state.sh restore <name>   stop the app, put the volumes back, start the app, wait for nginx
#   scripts/state.sh counts           posts, user-timeline docs, home-timeline keys/entries (JSON)
#
# MongoDB and Redis keep their data in named volumes (deploy/docker-compose.yml); Redis is
# told to SAVE before it stops. Memcached has no state: after a restore every cache is cold,
# the same in every run, and the warm-up of the run fills it.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root/deploy"
observability="otel-collector jaeger cadvisor prometheus grafana loadgen"
stores="url-shorten-mongodb user-mongodb post-storage-mongodb user-timeline-mongodb social-graph-mongodb
        user-timeline-redis home-timeline-redis social-graph-redis"

app=()
for s in $(docker compose config --services); do
  [[ " $observability " == *" $s "* ]] || app+=("$s")
done

wait_ready() {
  # nginx answers and the whole read path works
  for _ in $(seq 1 120); do
    if curl -sf -o /dev/null "http://localhost:8080/wrk2-api/user-timeline/read?user_id=1&start=0&stop=1"; then
      return 0
    fi
    sleep 0.5
  done
  echo "state.sh: application not ready" >&2
  exit 1
}

counts() {
  local posts ut hkeys hsum
  posts=$(docker compose exec -T post-storage-mongodb mongo --quiet post --eval 'db.post.count()')
  ut=$(docker compose exec -T user-timeline-mongodb mongo --quiet user-timeline --eval \
       'var n=0; db.getCollection("user-timeline").find().forEach(function(d){n+=d.posts.length}); n')
  hkeys=$(docker compose exec -T home-timeline-redis redis-cli dbsize)
  hsum=$(docker compose exec -T home-timeline-redis redis-cli --raw eval \
       'local n=0 for _,k in ipairs(redis.call("keys","*")) do n=n+redis.call("zcard",k) end return n' 0)
  printf '{"posts": %s, "user_timeline_entries": %s, "home_timeline_keys": %s, "home_timeline_entries": %s}\n' \
    "${posts//[^0-9]/}" "${ut//[^0-9]/}" "${hkeys//[^0-9]/}" "${hsum//[^0-9]/}"
}

cmd=${1:?usage: state.sh save|restore <name> | counts}
case $cmd in
  save)
    name=${2:?name}
    dst="$root/runtime/snapshots/$name"
    mkdir -p "$dst"
    for r in user-timeline-redis home-timeline-redis social-graph-redis; do
      docker compose exec -T "$r" redis-cli save >/dev/null
    done
    counts > "$dst/counts.json"
    docker compose --progress quiet stop "${app[@]}"
    for s in $stores; do
      docker run --rm -v "socialnet_${s}-data:/v:ro" -v "$dst:/s" socialnet-loadgen:local \
        tar -C /v -cf "/s/$s.tar" .
    done
    docker compose --progress quiet start "${app[@]}"
    wait_ready
    echo "saved $(cat "$dst/counts.json") to $dst"
    ;;
  restore)
    name=${2:?name}
    src="$root/runtime/snapshots/$name"
    [[ -f "$src/counts.json" ]] || { echo "no snapshot $src" >&2; exit 1; }
    docker compose --progress quiet stop "${app[@]}"
    for s in $stores; do
      docker run --rm -v "socialnet_${s}-data:/v" -v "$src:/s:ro" socialnet-loadgen:local \
        bash -c "find /v -mindepth 1 -delete && tar -C /v -xf /s/$s.tar"
    done
    docker compose --progress quiet start "${app[@]}"
    wait_ready
    ;;
  counts)
    counts
    ;;
  *)
    echo "unknown command $cmd" >&2
    exit 1
    ;;
esac
