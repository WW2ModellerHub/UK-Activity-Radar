#!/usr/bin/env bash
# Makes live-server.tar.gz, everything the server needs:  package.sh OUT.tar.gz
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=$(realpath "${1:-live-server.tar.gz}")
W=$(mktemp -d); trap 'rm -rf "${W:?}"' EXIT
mkdir -p "$W/live-server/music"
cp live-server/{live.sh,check.sh,tune.sh,install.sh,README.md} "$W/live-server/"
git archive HEAD prototypes/above-you | tar x -C "$W"
mv "$W/prototypes/above-you" "$W/live-server/above-you"
tar czf "$OUT" -C "$W" live-server
