#!/usr/bin/env bash
# Packages a copy of the snapshot with this KG's node style and query catalog in
# its header, using the samyama engine. Python never writes a snapshot header.
#
#   scripts/package_snapshot.sh <snapshot.sgsnap> --out DIR [--release]
#
# Writes DIR/<kg>.sgsnap and DIR/<kg>.sgqueries; the input snapshot is not touched.
#   1. samyama snapshot-icons --from icons/<kg>.sgicons     the style, whole, into the header
#   2. samyama catalog-build --link [--release]             rebuilds the catalog from
#                                                           queries/questions.json and writes its
#                                                           file name and sha256 into the header
#   3. samyama verify                                        every entry reproduces on the packaged snapshot
#   4. samyama catalog-gate --kg08 --snapshot (--release)   the publish gate, with the header link checked
#
# The catalog stays a separate file: DIR/<kg>.sgsnap and DIR/<kg>.sgqueries must
# be published and imported together (queries/import_queries.sh --snapshot).
# DIR/<kg>.sgqueries is the one to ship; it is compared with the committed one.
#
# SAMYAMA names the samyama binary (default: samyama on PATH); v1.20 or later.
set -euo pipefail

usage() { sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[[ $# -ge 1 && $1 != -h && $1 != --help ]] || usage

ROOT=$(cd "$(dirname "$0")/.." && pwd)
SAMYAMA=${SAMYAMA:-samyama}
SNAP=$1; shift
OUT=""; RELEASE=()
while [[ $# -gt 0 ]]; do
  case $1 in
    --out) OUT=${2:?--out needs a directory}; shift ;;
    --release) RELEASE=(--release) ;;
    *) usage ;;
  esac
  shift
done
[[ -n $OUT ]] || usage
command -v "$SAMYAMA" >/dev/null || { echo "samyama binary not found; set SAMYAMA=/path/to/samyama" >&2; exit 1; }
[[ -f $SNAP ]] || { echo "no snapshot at $SNAP" >&2; exit 1; }

CATALOG=$(ls "$ROOT"/queries/*.sgqueries 2>/dev/null | head -1 || true)
[[ -n $CATALOG ]] || { echo "no .sgqueries in queries/" >&2; exit 1; }
KG=$(basename "$CATALOG" .sgqueries)
QUESTIONS=$ROOT/queries/questions.json
STYLE=$ROOT/icons/$KG.sgicons
[[ -f $QUESTIONS ]] || { echo "no $QUESTIONS" >&2; exit 1; }
[[ -f $STYLE ]] || { echo "no $STYLE" >&2; exit 1; }

mkdir -p "$OUT"
F=$(cd "$OUT" && pwd)/$KG.sgsnap
[[ $(cd "$(dirname "$SNAP")" && pwd)/$(basename "$SNAP") != "$F" ]] || { echo "--out would overwrite the input snapshot" >&2; exit 1; }
sha() { if command -v sha256sum >/dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d' ' -f1; }

echo "== $KG -> $OUT"
cp "$SNAP" "$F"
"$SAMYAMA" snapshot-icons "$F" --from "$STYLE"
"$SAMYAMA" catalog-build "$F" --queries "$QUESTIONS" --out "$OUT/$KG.sgqueries" --link ${RELEASE[@]+"${RELEASE[@]}"}
"$SAMYAMA" verify "$F" --queries "$OUT/$KG.sgqueries"
if [[ ${#RELEASE[@]} -gt 0 ]]; then
  "$SAMYAMA" catalog-gate "$OUT/$KG.sgqueries" --kg08 --snapshot "$F"
else
  echo "catalog-gate: skipped (not --release; a private catalog is not gated)"
fi

if cmp -s "$OUT/$KG.sgqueries" "$CATALOG"; then
  echo "catalog: identical to committed queries/$KG.sgqueries"
else
  echo "catalog: differs from committed queries/$KG.sgqueries (expected without --release, or after questions.json changed)"
fi
echo "snapshot: $F"
echo "  sha256  $(sha "$F")"
echo "catalog:  $OUT/$KG.sgqueries"
echo "  sha256  $(sha "$OUT/$KG.sgqueries")"
echo "Publish and import them together: queries/import_queries.sh --url URL --snapshot $F"
echo "OK"
