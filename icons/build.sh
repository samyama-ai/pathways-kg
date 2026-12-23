#!/usr/bin/env bash
# Checks this KG's node style (.sgicons) against a snapshot: only the style, not the queries.
#
#   icons/build.sh <snapshot.sgsnap>                                    check icons/<kg>.sgicons
#   icons/build.sh <snapshot.sgsnap> --draft icons/<kg>.draft.sgicons   check a draft instead
#   ... --write          promote the checked draft to icons/<kg>.sgicons
#   ... --url URL        check on a running server that has this snapshot loaded
#                        (its style is replaced); default: a temporary server
#   ... --no-server      the Python checks only, no samyama binary needed
#
# The checks (icons/check_style.py): samyama.icons/1 format, #RRGGBB colours,
# lucide icons Samyama Insight carries, an entry for every label in the
# snapshot and none for labels it lacks, captions that are real properties,
# then PUT /api/icons on a server, which refuses any invalid entry.
#
# SAMYAMA names the samyama binary (default: samyama on PATH); v1.20 or later.
set -euo pipefail

usage() { sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[[ $# -ge 1 && $1 != -h && $1 != --help ]] || usage

HERE=$(cd "$(dirname "$0")" && pwd)
SNAP=$1; shift
DRAFT=""; WRITE=0; ARGS=()
while [[ $# -gt 0 ]]; do
  case $1 in
    --draft) DRAFT=${2:?--draft needs a file}; shift ;;
    --write) WRITE=1 ;;
    --url) ARGS+=(--url "${2:?--url needs a URL}"); shift ;;
    --no-server) ARGS+=(--no-server) ;;
    *) usage ;;
  esac
  shift
done

[[ -f $SNAP ]] || { echo "no snapshot at $SNAP" >&2; exit 1; }
if [[ " ${ARGS[*]-} " != *" --no-server "* && " ${ARGS[*]-} " != *" --url "* ]]; then
  export SAMYAMA=${SAMYAMA:-samyama}
  command -v "$SAMYAMA" >/dev/null || { echo "samyama binary not found; set SAMYAMA=/path/to/samyama or pass --no-server" >&2; exit 1; }
fi

STYLE=$(ls "$HERE"/*.sgicons 2>/dev/null | grep -v '\.draft\.' | head -1 || true)
if [[ -n $STYLE ]]; then
  KG=$(basename "$STYLE" .sgicons)
else
  KG=$(basename "$(ls "$HERE"/../queries/*.sgqueries 2>/dev/null | head -1)" .sgqueries)
  [[ -n $KG ]] || { echo "no .sgicons in $HERE and no .sgqueries in queries/ to name the KG" >&2; exit 1; }
  STYLE=$HERE/$KG.sgicons
fi
INPUT=${DRAFT:-$STYLE}
[[ -f $INPUT ]] || { echo "no style at $INPUT" >&2; exit 1; }
[[ $WRITE -eq 0 || -n $DRAFT ]] || { echo "--write promotes a draft: pass --draft" >&2; exit 2; }

echo "== $KG: $(basename "$INPUT")"
python3 "$HERE/check_style.py" "$SNAP" "$INPUT" ${ARGS[@]+"${ARGS[@]}"}

if [[ -n $DRAFT ]]; then
  if [[ -f $STYLE ]] && cmp -s "$INPUT" "$STYLE"; then
    echo "style: draft is identical to $KG.sgicons"
  elif [[ $WRITE -eq 1 ]]; then
    cp "$INPUT" "$STYLE"; echo "style: promoted the draft to icons/$KG.sgicons"
  else
    echo "style: draft differs from $KG.sgicons; review it, then rerun with --write to promote it"
  fi
fi
echo "OK"
