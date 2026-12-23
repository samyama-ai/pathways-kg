#!/usr/bin/env bash
# Loads this KG's query catalog and node style on a running samyama server in
# one command, without reloading the snapshot, and checks both.
#
#   scripts/import_all.sh --url http://localhost:8080 [--graph default]
#
# Runs queries/import_queries.sh (POST /api/queries/import, then every entry
# run and its row count compared), then icons/import_icons.sh (PUT /api/icons,
# then GET to confirm). Stops at the first failure.
#
# The snapshot must already be loaded. For a new deployment, import the
# packaged snapshot instead, which carries the style in its header:
#   queries/import_queries.sh --url URL --snapshot DIR/<kg>.sgsnap
#
# The server keeps catalogs in memory: run this again after every restart.
set -euo pipefail

usage() { sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }

ROOT=$(cd "$(dirname "$0")/.." && pwd)
URL=""; GRAPH=default
while [[ $# -gt 0 ]]; do
  case $1 in
    --url) URL=${2:?--url needs a URL}; shift ;;
    --graph) GRAPH=${2:?--graph needs a name}; shift ;;
    *) usage ;;
  esac
  shift
done
[[ -n $URL ]] || usage

"$ROOT/queries/import_queries.sh" --url "$URL" --graph "$GRAPH"
"$ROOT/icons/import_icons.sh" --url "$URL" --graph "$GRAPH"
echo "queries and icons loaded and checked"
