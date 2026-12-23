#!/usr/bin/env bash
# Puts this KG's node style on a running samyama server, without reloading the
# snapshot, and confirms the server now serves it.
#
#   icons/import_icons.sh --url http://localhost:8080 [--graph default] [--style icons/<kg>.sgicons]
#
# PUT /api/icons replaces the graph's style; the server refuses a style with any
# invalid entry and changes nothing. Then GET /api/icons must return the same
# entries, and the server's report must list no unstyled or unknown labels.
#
# A snapshot packaged by scripts/package_snapshot.sh already carries the style
# in its header, so importing that snapshot needs no separate step. The style
# lives on the loaded graph: after a server restart, run this again (or import
# the packaged snapshot again).
#
# Needs curl and python3. Exit status: 0 when the style is in place, 1 otherwise.
set -euo pipefail

usage() { sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }

HERE=$(cd "$(dirname "$0")" && pwd)
URL=""; GRAPH=default
STYLE=$(ls "$HERE"/*.sgicons 2>/dev/null | grep -v '\.draft\.' | head -1 || true)
while [[ $# -gt 0 ]]; do
  case $1 in
    --url) URL=${2:?--url needs a URL}; shift ;;
    --graph) GRAPH=${2:?--graph needs a name}; shift ;;
    --style) STYLE=${2:?--style needs a file}; shift ;;
    -h|--help) usage ;;
    *) usage ;;
  esac
  shift
done
[[ -n $URL ]] || usage
URL=${URL%/}
[[ -f $STYLE ]] || { echo "no style at ${STYLE:-icons/<kg>.sgicons}" >&2; exit 1; }

TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
Q="graph=$(python3 -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1]))' "$GRAPH")"

echo "== PUT $(basename "$STYLE") -> $URL/api/icons ($GRAPH)"
CODE=$(curl -sS -o "$TMP/put.json" -w '%{http_code}' -X PUT -H 'content-type: application/json' \
  --data-binary "@$STYLE" "$URL/api/icons?$Q")
curl -sS -f -o "$TMP/get.json" "$URL/api/icons?$Q"

python3 - "$CODE" "$TMP/put.json" "$TMP/get.json" "$STYLE" <<'PY'
import json, sys
code, put, got, style = sys.argv[1], json.load(open(sys.argv[2])), json.load(open(sys.argv[3])), json.load(open(sys.argv[4]))
if code != "200":
    for p in put.get("problems", [put.get("error")]):
        print(f"  refused: {p}", file=sys.stderr)
    sys.exit(f"the server refused the style (HTTP {code}); nothing was changed")
r = put.get("icons") or {}
bad = ([f"unstyled label {l}" for l in r.get("unstyled", [])] +
       [f"label {l} is not in the loaded graph" for l in r.get("unknown_labels", [])] +
       [f"relationship type {t} is not in the loaded graph" for t in r.get("unknown_edge_types", [])] +
       [f"warning: {w}" for w in r.get("warnings", [])])
def strip(d):  # the server leaves out fields that are not set
    return {k: {f: v for f, v in e.items() if v is not None} for k, e in (d or {}).items()}
if strip(got.get("nodes")) != strip(style.get("nodes")) or strip(got.get("edges")) != strip(style.get("edges")):
    bad.append("GET /api/icons does not return the style that was put")
print(f"styled {r.get('styled')} labels; source {got.get('source')}")
for b in bad:
    print(f"  {b}", file=sys.stderr)
sys.exit(1 if bad else 0)
PY
echo "OK"
