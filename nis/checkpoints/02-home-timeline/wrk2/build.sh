#!/usr/bin/env bash
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
source_dir=${1:?Specify the wrk2 directory in DeathStarBench}
build_dir=${2:?Specify a new build directory}
mkdir "$build_dir"
cp -R "$source_dir/." "$build_dir/"
patch -d "$build_dir" -p1 < "$here/timing.patch"
make -C "$build_dir" -j2
