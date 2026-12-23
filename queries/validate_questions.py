#!/usr/bin/env python3
"""Run every question on a samyama server, prune the ones that fail, and report why.

queries/build.sh calls this; it is not usually run by hand.

    python3 queries/validate_questions.py <snapshot.sgsnap> --questions IN --out OUT --report REPORT
                                          [--count N] [--url http://host:port]

Each query runs through POST /api/query with read_only: true and its parameters
bound to their sample values (on a temporary server with the snapshot loaded,
or on --url). A question is dropped when:

  - its query errors, or its parameters do not match the $names in the query;
  - it returns no rows, or only empty values (an unanswerable question is the
    reverse: it must return no rows, and is dropped if the data answers it);
  - it is marked "check": "ranking" and every row has the same value;
  - it runs longer than --slow-ms;
  - (with --count) it gives the same answer as a question already kept.

With --count, the kept questions are cut to N: the unanswerable ones first
(about 8%, at least 3), then easy, medium and hard in a 30/45/25 split, taken
in turn from each template group so no one kind crowds out the rest. Without
--count every passing question is kept, in its order.

OUT keeps each question's fields as they were, without "group". REPORT lists
every question with its status, rows, time and the reason it was dropped.

Exit status: 0 when OUT was written, 1 when the server could not be used.
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
from samyama_server import Server  # noqa: E402

SLOW_MS = 20000


def flat(recs):
    """True when every numeric column holds one value in all rows: the ranking ranks nothing."""
    cols = [c for c in zip(*recs) if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in c)]
    return len(recs) < 2 or not cols or all(len(set(c)) < 2 for c in cols)


def empty(recs):
    return not recs or all(all(v in (None, 0, "", []) for v in r) for r in recs)


def param_problem(q):
    used = set(re.findall(r"\$([A-Za-z_][A-Za-z0-9_]*)", q["cypher"]))
    declared = {p["name"] for p in q.get("params", [])}
    if used - declared:
        return f"$ without a declared parameter: {', '.join(sorted(used - declared))}"
    if declared - used:
        return f"declared parameter not used in the query: {', '.join(sorted(declared - used))}"
    missing = [p["name"] for p in q.get("params", []) if p.get("sample") is None]
    if missing:
        return f"parameter without a sample value: {', '.join(missing)}"
    return None


def run(srv, questions, slow_ms, dedupe):
    report, answers = [], set()
    for q in questions:
        entry = {"id": q["id"], "difficulty": q["difficulty"], "unanswerable": bool(q.get("unanswerable"))}
        why = param_problem(q)
        recs, ms = None, 0
        if not why:
            params = {p["name"]: p["sample"] for p in q.get("params", [])}
            recs, err, ms = srv.query(q["cypher"], params, read_only=True)
            entry["ms"] = ms
            if err:
                why = f"error: {err[:160]}"
            else:
                entry["rows"] = len(recs)
                if q.get("unanswerable"):
                    if not empty(recs):
                        why = "marked unanswerable but the data answers it"
                elif empty(recs):
                    why = "no rows"
                elif q.get("check") == "ranking" and flat(recs):
                    why = "ranking where every row has the same value"
                elif ms > slow_ms:
                    why = f"slow ({ms / 1000:.1f} s, limit {slow_ms / 1000:.0f} s)"
                elif dedupe:
                    key = json.dumps(recs, sort_keys=True)
                    if key in answers:
                        why = "same answer as another question"
                    answers.add(key)
        entry["status"] = "dropped" if why else "passed"
        if why:
            entry["reason"] = why
        report.append(entry)
    return report


def select(questions, report, count):
    status = {r["id"]: r["status"] for r in report}
    kept = [q for q in questions if status[q["id"]] == "passed"]
    if not count:
        return kept
    unans = [q for q in kept if q.get("unanswerable")]
    n_un = min(len(unans), max(3, round(count * 0.08)))
    rest = count - n_un
    want = {"easy": round(rest * 0.3), "medium": round(rest * 0.45)}
    want["hard"] = rest - want["easy"] - want["medium"]
    chosen = unans[:n_un]
    for d in ("easy", "medium", "hard"):
        buckets = {}
        for q in kept:
            if q["difficulty"] == d and not q.get("unanswerable"):
                buckets.setdefault(q.get("group", q["id"]).split(":")[0], []).append(q)
        picked = []
        while len(picked) < want[d] and any(buckets.values()):
            for k in sorted(buckets):
                if buckets[k] and len(picked) < want[d]:
                    picked.append(buckets[k].pop(0))
        chosen += picked
    short = count - len(chosen)
    if short > 0:  # top up from whatever is left
        chosen += [q for q in kept if q not in chosen and not q.get("unanswerable")][:short]
    ids = {q["id"] for q in chosen}
    for r in report:
        if r["status"] == "passed" and r["id"] not in ids:
            r["status"], r["reason"] = "not selected", f"passed, but --count {count} was reached"
    order = {"easy": 0, "medium": 1, "hard": 2}
    return sorted(chosen, key=lambda q: order[q["difficulty"]])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("snapshot")
    ap.add_argument("--questions", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--count", type=int, default=0, help="cut the passing questions to this many (default: keep all)")
    ap.add_argument("--slow-ms", type=int, default=SLOW_MS)
    ap.add_argument("--url", help="a running server that already has this snapshot loaded")
    ap.add_argument("--graph", default="default")
    args = ap.parse_args()

    questions = json.load(open(args.questions))
    ids = [q["id"] for q in questions]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        sys.exit(f"{args.questions}: ids used twice: {', '.join(dup)}")

    srv = Server(args.url, graph=args.graph)
    try:
        if not args.url:
            srv.load(args.snapshot)
        report = run(srv, questions, args.slow_ms, dedupe=bool(args.count))
    finally:
        srv.close()

    kept = select(questions, report, args.count)
    out = [{k: v for k, v in q.items() if k != "group"} for q in kept]
    with open(args.out, "w") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
        f.write("\n")

    dropped = [r for r in report if r["status"] == "dropped"]
    summary = {"snapshot": os.path.basename(args.snapshot), "questions": os.path.basename(args.questions),
               "ran": len(report), "passed": sum(r["status"] != "dropped" for r in report),
               "dropped": len(dropped), "kept": len(out),
               "unanswerable_kept": sum(1 for q in out if q.get("unanswerable")),
               "slowest_ms": max((r.get("ms", 0) for r in report), default=0)}
    with open(args.report, "w") as f:
        json.dump({"summary": summary, "questions": report}, f, indent=2, ensure_ascii=False)
        f.write("\n")

    for r in dropped:
        print(f"  dropped {r['id']}: {r['reason']}", file=sys.stderr)
    print(f"questions: ran {summary['ran']}, dropped {summary['dropped']}, kept {summary['kept']} "
          f"({summary['unanswerable_kept']} unanswerable); slowest {summary['slowest_ms']} ms", file=sys.stderr)


if __name__ == "__main__":
    main()
