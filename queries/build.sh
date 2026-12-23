#!/usr/bin/env bash
# Runs this KG's questions on a samyama server, prunes the ones that fail, and
# builds and checks the query catalog (.sgqueries) from what is left.
#
#   queries/build.sh <snapshot.sgsnap>                                 check questions.json and the catalog
#   queries/build.sh <snapshot.sgsnap> --draft queries/questions.draft.json [--count 50]
#                                                                      prune a draft and pick the final set
#   ... --write          replace questions.json and <kg>.sgqueries with the result
#   ... --url URL        use a running server that has this snapshot loaded
#                        (default: a temporary server, started and stopped here)
#
# Writes queries/validation_report.json (not committed) with every question's
# status, rows, time and the reason it was dropped. Without --write nothing
# committed changes, and the run fails if the result differs from what is
# committed. The node style is checked by icons/build.sh, not here.
#
# SAMYAMA names the samyama binary (default: samyama on PATH); v1.20 or later.
set -euo pipefail

usage() { sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[[ $# -ge 1 && $1 != -h && $1 != --help ]] || usage

HERE=$(cd "$(dirname "$0")" && pwd)
SAMYAMA=${SAMYAMA:-samyama}
SNAP=$1; shift
DRAFT=""; COUNT=""; WRITE=0; URL=""
while [[ $# -gt 0 ]]; do
  case $1 in
    --draft) DRAFT=${2:?--draft needs a file}; shift ;;
    --count) COUNT=${2:?--count needs a number}; shift ;;
    --write) WRITE=1 ;;
    --url) URL=${2:?--url needs a URL}; shift ;;
    *) usage ;;
  esac
  shift
done

command -v "$SAMYAMA" >/dev/null || { echo "samyama binary not found; set SAMYAMA=/path/to/samyama" >&2; exit 1; }
export SAMYAMA
[[ -f $SNAP ]] || { echo "no snapshot at $SNAP" >&2; exit 1; }

CATALOG=$(ls "$HERE"/*.sgqueries 2>/dev/null | head -1)
[[ -n $CATALOG ]] || { echo "no .sgqueries in $HERE" >&2; exit 1; }
KG=$(basename "$CATALOG" .sgqueries)
QUESTIONS=$HERE/questions.json
INPUT=${DRAFT:-$QUESTIONS}
[[ -f $INPUT ]] || { echo "no questions at $INPUT" >&2; exit 1; }

TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
echo "== $KG: $(basename "$INPUT")"

# 1. Run every question read-only on a server; prune; pick --count of them.
ARGS=(--questions "$INPUT" --out "$TMP/questions.json" --report "$HERE/validation_report.json")
[[ -n $COUNT ]] && ARGS+=(--count "$COUNT")
[[ -n $URL ]] && ARGS+=(--url "$URL")
python3 "$HERE/validate_questions.py" "$SNAP" "${ARGS[@]}"

# 2. Build the catalog from the kept questions. catalog-build runs them again
#    in-process and records each one's rows and answer hash.
cp "$SNAP" "$TMP/$KG.sgsnap"
"$SAMYAMA" catalog-build "$TMP/$KG.sgsnap" --queries "$TMP/questions.json" --out "$TMP/$KG.sgqueries" --release

# 3. Gate and verify the built catalog. (scripts/package_snapshot.sh gates it again
#    with --snapshot, once the packaged snapshot links it.)
"$SAMYAMA" catalog-gate "$TMP/$KG.sgqueries" --kg08
"$SAMYAMA" verify "$SNAP" --queries "$TMP/$KG.sgqueries"

# 4. Compare with what is committed.
same_questions() {
  python3 -c 'import json,sys; sys.exit(json.load(open(sys.argv[1])) != json.load(open(sys.argv[2])))' "$1" "$2"
}
CHANGED=0
if [[ -f $QUESTIONS ]] && same_questions "$TMP/questions.json" "$QUESTIONS"; then
  echo "questions: same as committed questions.json"
else
  echo "questions: differ from committed questions.json"; CHANGED=1
fi
if cmp -s "$TMP/$KG.sgqueries" "$CATALOG"; then
  echo "catalog: identical to committed $KG.sgqueries"
else
  echo "catalog: differs from committed $KG.sgqueries"; CHANGED=1
fi

if [[ $CHANGED -eq 1 ]]; then
  if [[ $WRITE -eq 1 ]]; then
    cp "$TMP/questions.json" "$QUESTIONS"
    cp "$TMP/$KG.sgqueries" "$CATALOG"
    echo "wrote questions.json and $KG.sgqueries"
  else
    echo "rerun with --write to replace them (see validation_report.json)" >&2; exit 1
  fi
fi
echo "OK"
