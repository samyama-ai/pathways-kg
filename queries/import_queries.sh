#!/usr/bin/env bash
# Loads this KG's query catalog on a running samyama server and checks it there.
#
#   Scenario A, the snapshot is already loaded: import the catalog alone.
#     queries/import_queries.sh --url http://localhost:8080 [--graph default] [--catalog queries/<kg>.sgqueries]
#
#   Scenario B, a new deployment: import a packaged snapshot and its linked catalog together.
#     queries/import_queries.sh --url http://localhost:8080 --snapshot DIR/<kg>.sgsnap [--catalog DIR/<kg>.sgqueries]
#
# A uses POST /api/queries/import; B uses POST /api/snapshot/import with the
# catalog as its `queries` part, and the server refuses a catalog whose sha256
# is not the one the snapshot header links (scripts/package_snapshot.sh writes
# both). The import adds the snapshot to whatever the graph holds, so B refuses
# a server that already has nodes: loading twice doubles every count. With
# --snapshot the catalog defaults to the .sgqueries beside the snapshot.
#
# Then, in both: GET /api/queries must list every entry with the catalog's
# sha256; GET /api/queries/{id} must return each entry's Cypher; and
# POST /api/queries/{id}/run, with each entry's sample parameters, must return
# the row count the catalog recorded. A mismatch there means the loaded graph
# is not the one the catalog was built from.
#
# The server keeps catalogs in memory: a restart drops them. Run this again
# after every restart.
#
# Needs curl and python3. Exit status: 0 when the catalog is loaded and checks, 1 otherwise.
set -euo pipefail

usage() { sed -n '2,26p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }

HERE=$(cd "$(dirname "$0")" && pwd)
URL=""; GRAPH=default; CATALOG=""; SNAP=""
while [[ $# -gt 0 ]]; do
  case $1 in
    --url) URL=${2:?--url needs a URL}; shift ;;
    --graph) GRAPH=${2:?--graph needs a name}; shift ;;
    --catalog) CATALOG=${2:?--catalog needs a file}; shift ;;
    --snapshot) SNAP=${2:?--snapshot needs a file}; shift ;;
    -h|--help) usage ;;
    *) usage ;;
  esac
  shift
done
[[ -n $URL ]] || usage
URL=${URL%/}
if [[ -z $CATALOG ]]; then
  if [[ -n $SNAP ]]; then CATALOG=${SNAP%.sgsnap}.sgqueries
  else CATALOG=$(ls "$HERE"/*.sgqueries 2>/dev/null | head -1 || true); fi
fi
[[ -f $CATALOG ]] || { echo "no catalog at ${CATALOG:-queries/<kg>.sgqueries}" >&2; exit 1; }
[[ -z $SNAP || -f $SNAP ]] || { echo "no snapshot at $SNAP" >&2; exit 1; }
[[ -z $SNAP || $GRAPH == default ]] || { echo "--snapshot imports into the default graph; drop --graph" >&2; exit 2; }

TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT

if [[ -n $SNAP ]]; then
  NODES=$(curl -sS -f "$URL/api/status" | python3 -c 'import json,sys;print(json.load(sys.stdin)["storage"]["nodes"])')
  [[ $NODES == 0 ]] || { echo "the server already holds $NODES nodes; importing the snapshot would add to them. Use an empty server, or Scenario A (no --snapshot) if this snapshot is already loaded." >&2; exit 1; }
  echo "== B: POST $(basename "$SNAP") + $(basename "$CATALOG") -> $URL/api/snapshot/import"
  CODE=$(curl -sS -o "$TMP/import.json" -w '%{http_code}' \
    -F "file=@$SNAP" -F "queries=@$CATALOG" "$URL/api/snapshot/import")
else
  echo "== A: POST $(basename "$CATALOG") -> $URL/api/queries/import ($GRAPH)"
  CODE=$(curl -sS -o "$TMP/import.json" -w '%{http_code}' \
    -F "file=@$CATALOG" --form-string "graph=$GRAPH" "$URL/api/queries/import")
fi
if [[ $CODE != 200 ]]; then
  echo "import refused (HTTP $CODE):" >&2; cat "$TMP/import.json" >&2; echo >&2; exit 1
fi

python3 - "$URL" "$GRAPH" "$CATALOG" <<'PY'
import hashlib, json, sys, urllib.error, urllib.parse, urllib.request
url, graph, path = sys.argv[1], sys.argv[2], sys.argv[3]
raw = open(path, "rb").read()
cat, sha = json.loads(raw), hashlib.sha256(raw).hexdigest()
entries = cat["entries"]

def call(method, p, body=None):
    req = urllib.request.Request(url + p, method=method, headers={"content-type": "application/json"},
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except json.JSONDecodeError:
            return e.code, {}

g = urllib.parse.urlencode({"graph": graph})
bad = []
status, lst = call("GET", f"/api/queries?{g}")
if status != 200:
    sys.exit(f"GET /api/queries: HTTP {status} {lst}")
if lst.get("total") != len(entries):
    bad.append(f"GET /api/queries lists {lst.get('total')} entries; the catalog has {len(entries)}")
if lst.get("sha256") != sha:
    bad.append(f"the server's catalog sha256 {lst.get('sha256')} is not this file's {sha}")
for e in entries:
    qid = urllib.parse.quote(e["id"], safe="")
    status, got = call("GET", f"/api/queries/{qid}?{g}")
    if status != 200 or got.get("cypher") != e["cypher"]:
        bad.append(f"{e['id']}: GET /api/queries/{{id}} gave HTTP {status} or different Cypher")
        continue
    params = {p["name"]: p["sample"] for p in e.get("params") or []}
    status, run = call("POST", f"/api/queries/{qid}/run", {"params": params, "graph": graph})
    if status != 200:
        bad.append(f"{e['id']}: run refused (HTTP {status}): {run.get('error')}")
    elif run.get("row_count") != e["rows"]:
        bad.append(f"{e['id']}: run returned {run.get('row_count')} rows; the catalog recorded {e['rows']}")
print(f"catalog: {len(entries)} entries listed, fetched and run; sha256 {sha[:16]}…")
for b in bad:
    print(f"  {b}", file=sys.stderr)
if bad:
    sys.exit(f"{len(bad)} problem(s): is the loaded graph the one this catalog was built from?")
PY
echo "OK"
