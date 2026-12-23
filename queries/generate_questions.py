#!/usr/bin/env python3
"""Draft questions for a knowledge graph from its snapshot: Python only, no LLM,
no samyama binary, no server.

It reads the snapshot with scripts/sgsnap.py (labels, relationship patterns,
properties and sample values), fills a fixed set of question templates, and
writes every candidate to queries/questions.draft.json. A few questions are
unanswerable on purpose (a property the label does not have): catalog-gate
--kg08 asks for them, and each must return no rows.

    python3 queries/generate_questions.py <snapshot.sgsnap> [--out queries/questions.draft.json]
                                          [--style icons/<kg>.sgicons] [--existing queries/questions.json]

Nothing here runs a query. Parameter values are chosen from the data (the node
with the most links of the kind the question follows), and a template is used
only when the snapshot has what it needs, but whether each query returns a
useful answer is checked by queries/build.sh, which runs them on a server,
prunes the ones that fail and picks the final set:

    queries/build.sh <snapshot.sgsnap> --draft queries/questions.draft.json [--count 50] [--write]

Fields beside the catalog's own: "check": "ranking" marks a top-N question that
build.sh drops when every row has the same value, and "group" is the template
family build.sh spreads its picks across. build.sh removes "group" from
questions.json; catalog-build ignores both.

Standard library only.
"""
import argparse
import heapq
import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.dont_write_bytecode = True   # no __pycache__ in the KG repo
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from sgsnap import Snapshot, SnapshotError  # noqa: E402

PROFILE_SAMPLE = 20000  # nodes per label read to profile properties
MAX_CATEGORIES = 40     # a property with more distinct values is not a category
ANCHOR_TOP = 20         # nodes per anchor considered for a parameter value
MAX_TWO_HOP = 12        # two-hop candidates, taken from the most-used relationship pairs


def looks_like_card(v):
    """13-19 digits passing the Luhn check: catalog-gate refuses these as card numbers."""
    d = re.sub(r"[ -]", "", str(v))
    if not re.fullmatch(r"\d{13,19}", d):
        return False
    total = 0
    for i, ch in enumerate(reversed(d)):
        n = int(ch) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def q_ident(name):
    return name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) else f"`{name}`"


# ---------------------------------------------------------------- schema

def kind_of(vals):
    if all(isinstance(v, bool) for v in vals):
        return "bool"
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
        return "number"
    if all(isinstance(v, str) for v in vals):
        return "string"
    return "other"


def profile(snap, style):
    """{label: {count, props, key, name, categories, numbers}} from the sampled nodes."""
    captions = {l: v.get("caption") for l, v in (style or {}).get("nodes", {}).items()}
    schema = {}
    for label in sorted(snap.labels):
        sample = [p for _, p in snap.samples.get(label, [])]
        n = max(len(sample), 1)
        props = {}
        for p in sorted({k for s in sample for k in s}):
            vals = [s[p] for s in sample if s.get(p) not in (None, "", [])]
            if not vals:
                continue
            kind = kind_of(vals)
            info = {"kind": kind, "fill": len(vals) / n, "filled": len(vals),
                    "avg_len": sum(len(str(v)) for v in vals) / len(vals)}
            if kind in ("string", "number", "bool"):
                info["distinct"] = len(set(vals))
                info["top"] = Counter(vals).most_common(1)[0][0]
            props[p] = info
        info = {"count": snap.labels[label], "sampled": len(sample), "props": props}
        info["key"] = pick_key(props, len(sample))
        info["name"] = pick_name(props, captions.get(label), info["key"])
        info["categories"] = [p for p, i in props.items()
                              if i["kind"] in ("string", "bool") and 2 <= i.get("distinct", 0) <= MAX_CATEGORIES
                              and i["fill"] >= 0.5 and p not in (info["key"], info["name"])]
        info["numbers"] = [p for p, i in props.items()
                           if i["kind"] == "number" and i.get("distinct", 0) > 5 and i["fill"] >= 0.5
                           and not re.search(r"(^|_)id$|_?code$", p) and p != info["key"]]
        schema[label] = info
    edges = sorted(((a, t, b, c) for (a, t, b), c in snap.patterns.items()),
                   key=lambda x: (-x[3], x[0], x[1], x[2]))
    return edges, schema


def pick_key(props, n):
    """A property that identifies one node: (nearly) always set and unique in the sample."""
    best = None
    for p, i in props.items():
        if i["filled"] < 0.99 * n or i.get("distinct", 0) < 0.99 * i["filled"]:
            continue
        if i["kind"] not in ("string", "number") or i["avg_len"] > 80:
            continue
        score = (2 if re.search(r"(^|_)id$|code$|_key$", p, re.I) else 1 if p in ("name", "title") else 0, -len(p))
        if best is None or score > best[0]:
            best = (score, p)
    return best[1] if best else None


def distinct_enough(i):
    return i.get("distinct", 0) >= 0.5 * max(i["filled"], 1)


def pick_name(props, caption, key):
    if caption in props and distinct_enough(props[caption]):
        return caption
    for p in ("name", "title", "term", "label", "description", "measure"):
        i = props.get(p)
        if i and i["kind"] == "string" and i["fill"] >= 0.8 and i["avg_len"] <= 120 and distinct_enough(i):
            return p
    return key


# ---------------------------------------------------------------- parameter values

class Anchors:
    """Real values for a question's parameter, taken from the nodes that give it an answer.

    The first pass of the snapshot counted every node's links; the most-linked
    nodes of each label and of each pattern are candidates, and a second pass
    reads their properties and out-neighbours. Each method returns the property
    value of the best-scoring candidate (ties broken by value), or None.
    """

    def __init__(self, snap, schema, edges):
        self.snap = snap
        by_label = {}
        for nid, label in snap.label_of.items():
            if label in schema:
                by_label.setdefault(label, []).append(nid)
        self.top_label = {l: heapq.nlargest(ANCHOR_TOP, ids, key=lambda i: (snap.degree[i], -i))
                          for l, ids in by_label.items()}
        self.top_pattern = {}
        for a, t, b, _ in edges:
            deg = snap.out_degree[(a, t, b)]
            self.top_pattern[(a, t, b)] = heapq.nlargest(ANCHOR_TOP, deg, key=lambda i: (deg[i], -i))
        ids = {i for v in self.top_label.values() for i in v} | {i for v in self.top_pattern.values() for i in v}
        self.props, self.adj = snap.fetch(ids, {p: set(v) for p, v in self.top_pattern.items()})

    def _best(self, ids, prop, score):
        ranked = []
        for i in ids:
            v = self.props.get(i, {}).get(prop)
            s = score(i)
            if v in (None, "", []) or isinstance(v, (list, dict, bool)) or looks_like_card(v) or s <= 0:
                continue
            ranked.append((-s, str(v), v))
        return min(ranked)[2] if ranked else None

    def node(self, label, prop):
        return self._best(self.top_label.get(label, []), prop, lambda i: self.snap.degree[i])

    def one_hop(self, pattern, prop):
        deg = self.snap.out_degree[pattern]
        return self._best(self.top_pattern[pattern], prop, lambda i: deg[i])

    def shared(self, pattern, prop):
        """The node whose neighbours along pattern are shared with the most other nodes."""
        ind, adj = self.snap.in_degree[pattern], self.adj[pattern]
        return self._best(self.top_pattern[pattern], prop,
                          lambda i: sum(ind[b] - 1 for b in set(adj.get(i, []))))

    def two_hop(self, first, second, prop):
        """The node reaching the most intermediates that continue along the second pattern."""
        adj, nxt = self.adj[first], self.snap.out_degree.get(second, Counter())
        return self._best(self.top_pattern[first], prop,
                          lambda i: sum(1 for b in set(adj.get(i, [])) if nxt[b] > 0))


# ---------------------------------------------------------------- wording

def words(label):
    parts = re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", label)
    return " ".join(w if w.isupper() and len(w) > 1 else w.lower() for w in parts) or label


def plural(label):
    w = words(label)
    head, _, last = w.rpartition(" ")
    if re.search(r"[^aeiou]y$", last):
        last = last[:-1] + "ies"
    elif re.search(r"(s|x|z|ch|sh)$", last):
        last += "es"
    else:
        last += "s"
    return (head + " " + last).strip()


def prop_words(p):
    return p.replace("_", " ")


def column(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def param_name(label, prop):
    snake = re.sub(r"(?<!^)(?=[A-Z][a-z])", "_", label).lower()
    return prop if prop not in ("name", "id", "code", "title", "term") else f"{snake}_{prop}"


def ptype(v):
    return "integer" if isinstance(v, int) else "float" if isinstance(v, float) else "string"


# ---------------------------------------------------------------- templates

def candidates(snap, edges, schema, slug, anchors):
    out = []

    def add(qid, difficulty, question, paraphrases, cypher, params=None, group=None, ranking=False):
        q = {"id": f"{slug}_{qid}", "difficulty": difficulty, "question": question,
             "paraphrases": paraphrases, "cypher": cypher}
        if params:
            q["params"] = params
        if ranking:
            q["check"] = "ranking"
        q["group"] = group or qid
        out.append(q)
        return q

    for label, info in schema.items():
        L, pl, w = q_ident(label), plural(label), words(label)
        key, name = info["key"], info["name"]
        add(f"count_{label.lower()}", "easy", f"How many {pl} are in the graph?",
            [f"What is the total number of {pl}?"],
            f"MATCH (n:{L}) RETURN count(n) AS {column(pl)}", group=f"count:{label}")

        if key and name and key != name:
            v = anchors.node(label, key)
            if v is not None:
                pn = param_name(label, key)
                add(f"{label.lower()}_by_{key}", "easy",
                    f"What is the {prop_words(name)} of the {w} with {prop_words(key)} {{{pn}}}?",
                    [f"Look up the {w} {{{pn}}}: what is its {prop_words(name)}?"],
                    f"MATCH (n:{L} {{{q_ident(key)}: ${pn}}}) RETURN n.{q_ident(name)} AS {name}",
                    [{"name": pn, "type": ptype(v), "sample": v}], group=f"lookup:{label}")

        for c in info["categories"][:2]:
            C = q_ident(c)
            add(f"{label.lower()}_by_{c}", "easy", f"How many {pl} are there for each {prop_words(c)}?",
                [f"Break down the {pl} by {prop_words(c)}."],
                f"MATCH (n:{L}) WHERE n.{C} IS NOT NULL RETURN n.{C} AS {c}, count(*) AS {column(pl)} "
                f"ORDER BY {column(pl)} DESC, {c}", group=f"cat:{label}")
            v = info["props"][c]["top"]
            add(f"{label.lower()}_count_with_{c}", "medium", f"How many {pl} have {prop_words(c)} {{{c}}}?",
                [f"Count the {pl} whose {prop_words(c)} is {{{c}}}."],
                f"MATCH (n:{L} {{{C}: ${c}}}) RETURN count(n) AS {column(pl)}",
                [{"name": c, "type": ptype(v), "sample": v}], group=f"catfilter:{label}")

        for num in info["numbers"][:2]:
            N = q_ident(num)
            add(f"{label.lower()}_{num}_range", "medium",
                f"What are the lowest, average and highest {prop_words(num)} across {pl}?",
                [f"Give the range and mean of {prop_words(num)} over all {pl}."],
                f"MATCH (n:{L}) WHERE n.{N} IS NOT NULL "
                f"RETURN min(n.{N}) AS lowest, round(avg(n.{N}) * 100) / 100 AS average, max(n.{N}) AS highest",
                group=f"num:{label}")
            if name and name != key and distinct_enough(info["props"][name]):
                add(f"{label.lower()}_top_{num}", "medium", f"Which 10 {pl} have the highest {prop_words(num)}?",
                    [f"List the top 10 {pl} by {prop_words(num)}."],
                    f"MATCH (n:{L}) WHERE n.{N} IS NOT NULL RETURN n.{q_ident(name)} AS {name}, n.{N} AS {num} "
                    f"ORDER BY {num} DESC, {name} LIMIT 10", group=f"numtop:{label}", ranking=True)

    for label, info in schema.items():
        nums = [n for n in info["numbers"] if n != "year"]
        year = info["props"].get("year")
        if year and year["kind"] == "number" and nums:
            L, N, pl = q_ident(label), q_ident(nums[0]), plural(label)
            add(f"{label.lower()}_{nums[0]}_by_year", "medium",
                f"How did the average {prop_words(nums[0])} of {pl} change from year to year?",
                [f"Show the yearly average {prop_words(nums[0])} of {pl}."],
                f"MATCH (n:{L}) WHERE n.year IS NOT NULL AND n.{N} IS NOT NULL "
                f"RETURN n.year AS year, round(avg(n.{N}) * 100) / 100 AS average, count(*) AS {column(pl)} ORDER BY year",
                group=f"year:{label}")

    for a, t, b, _ in edges:
        A, B, T = q_ident(a), q_ident(b), q_ident(t)
        for num in [n for n in schema[b]["numbers"] if n != "year"][:1]:
            na = schema[a]["name"]
            if na:
                add(f"{a.lower()}_avg_{b.lower()}_{num}", "hard",
                    f"Which 10 {plural(a)} have the highest average {prop_words(num)} across their {plural(b)} ({t})?",
                    [f"Rank {plural(a)} by the mean {prop_words(num)} of the {plural(b)} they link to by {t}; top 10."],
                    f"MATCH (a:{A})-[:{T}]->(b:{B}) WHERE b.{q_ident(num)} IS NOT NULL "
                    f"RETURN a.{q_ident(na)} AS {a.lower()}, round(avg(b.{q_ident(num)}) * 100) / 100 AS average_{num}, "
                    f"count(b) AS {column(plural(b))} ORDER BY average_{num} DESC, {a.lower()} LIMIT 10",
                    group=f"avgnbr:{a}:{t}:{b}", ranking=True)

    for a, t, b, _ in edges:
        A, B, T = q_ident(a), q_ident(b), q_ident(t)
        sa, sb = schema[a], schema[b]
        tag = f"{a.lower()}_{t.lower()}_{b.lower()}"
        add(f"count_{tag}", "easy", f"How many {t} links go from {plural(a)} to {plural(b)}?",
            [f"Count the {t} relationships between {plural(a)} and {plural(b)}."],
            f"MATCH (:{A})-[r:{T}]->(:{B}) RETURN count(r) AS links", group=f"ecount:{tag}")
        if sa["name"]:
            na = q_ident(sa["name"])
            add(f"top_{tag}", "medium", f"Which 10 {plural(a)} have the most {t} links to {plural(b)}?",
                [f"Top 10 {plural(a)} by number of {plural(b)} reached through {t}."],
                f"MATCH (a:{A})-[:{T}]->(b:{B}) RETURN a.{na} AS {a.lower()}, count(DISTINCT b) AS {column(plural(b))} "
                f"ORDER BY {column(plural(b))} DESC, {a.lower()} LIMIT 10", group=f"top:{tag}", ranking=True)
        if sb["name"] and a != b:
            nb = q_ident(sb["name"])
            add(f"top_{tag}_in", "medium", f"Which 10 {plural(b)} have {t} links from the most {plural(a)}?",
                [f"Top 10 {plural(b)} by number of {plural(a)} linking to them through {t}."],
                f"MATCH (a:{A})-[:{T}]->(b:{B}) RETURN b.{nb} AS {b.lower()}, count(DISTINCT a) AS {column(plural(a))} "
                f"ORDER BY {column(plural(a))} DESC, {b.lower()} LIMIT 10", group=f"topin:{tag}", ranking=True)
        anchor = sa["key"] or sa["name"]
        if anchor and sb["name"]:
            pn = param_name(a, anchor)
            v = anchors.one_hop((a, t, b), anchor)
            if v is not None:
                add(f"{tag}_of", "medium",
                    f"Which {plural(b)} is the {words(a)} {{{pn}}} linked to by {t}?",
                    [f"List the {plural(b)} that the {words(a)} {{{pn}}} reaches through {t}."],
                    f"MATCH (a:{A} {{{q_ident(anchor)}: ${pn}}})-[:{T}]->(b:{B}) "
                    f"RETURN DISTINCT b.{q_ident(sb['name'])} AS {b.lower()} ORDER BY {b.lower()} LIMIT 50",
                    [{"name": pn, "type": ptype(v), "sample": v}], group=f"nbr:{tag}")
            v = anchors.shared((a, t, b), anchor) if sa["name"] else None
            if v is not None:
                add(f"{tag}_shared", "hard",
                    f"Which {plural(a)} share the most {plural(b)} with the {words(a)} {{{pn}}}, counting {t} links?",
                    [f"Find the {plural(a)} most similar to {{{pn}}} by shared {plural(b)} ({t})."],
                    f"MATCH (x:{A} {{{q_ident(anchor)}: ${pn}}})-[:{T}]->(b:{B})<-[:{T}]-(o:{A}) WHERE o <> x "
                    f"RETURN o.{q_ident(sa['name'])} AS {a.lower()}, count(DISTINCT b) AS shared ORDER BY shared DESC, {a.lower()} LIMIT 10",
                    [{"name": pn, "type": ptype(v), "sample": v}], group=f"shared:{tag}", ranking=True)
        for cat in sa["categories"][:1]:
            add(f"{tag}_by_{cat}", "hard",
                f"For each {prop_words(cat)} of {plural(a)}, how many distinct {plural(b)} do they link to by {t}?",
                [f"Group {plural(a)} by {prop_words(cat)} and count the distinct {plural(b)} they reach through {t}."],
                f"MATCH (a:{A})-[:{T}]->(b:{B}) WHERE a.{q_ident(cat)} IS NOT NULL "
                f"RETURN a.{q_ident(cat)} AS {cat}, count(DISTINCT b) AS {column(plural(b))} "
                f"ORDER BY {column(plural(b))} DESC, {cat}", group=f"catedge:{tag}")

    # unanswerable: ask a label for a property it never has, though another label does.
    # KG-08 needs these: a model should decline them rather than guess.
    used = set()
    for label, info in schema.items():
        key = info["key"]
        if not key:
            continue
        v = anchors.node(label, key)
        if v is None:
            continue
        L, pn = q_ident(label), param_name(label, key)
        never = snap.label_props.get(label, {})
        others = sorted({p for o, oi in schema.items() if o != label for p, i in oi["props"].items()
                         if i["fill"] >= 0.5 and i["kind"] in ("string", "number") and not never.get(p)
                         and not re.search(r"(^|_)id$", p)}, key=lambda p: (p in used, p))
        for p in others[:1]:
            q = add(f"unanswerable_{label.lower()}_{p}", "easy",
                    f"What is the {prop_words(p)} of the {words(label)} {{{pn}}}?",
                    [f"Give the {prop_words(p)} recorded for the {words(label)} {{{pn}}}."],
                    f"MATCH (n:{L} {{{q_ident(key)}: ${pn}}}) WHERE n.{q_ident(p)} IS NOT NULL RETURN n.{q_ident(p)} AS {p}",
                    [{"name": pn, "type": ptype(v), "sample": v}], group=f"unanswerable:{label}")
            q["unanswerable"] = True
            used.add(p)

    # two hops: (a)-[t1]->(b)-[t2]->(c), anchored on one a; the most-used pairs first
    pairs = sorted(((c1 + c2, a, t1, b, t2, c) for a, t1, b, c1 in edges for b2, t2, c, c2 in edges
                    if b2 == b and not (t1 == t2 and a == b == c)), key=lambda x: (-x[0], x[1:]))
    two_hop = 0
    for _, a, t1, b, t2, c in pairs:
        if two_hop >= MAX_TWO_HOP:
            break
        sa, sc = schema[a], schema[c]
        anchor = sa["key"] or sa["name"]
        if not anchor or not sc["name"]:
            continue
        v = anchors.two_hop((a, t1, b), (b, t2, c), anchor)
        if v is None:
            continue
        pn = param_name(a, anchor)
        tag = f"{a.lower()}_{t1.lower()}_{t2.lower()}_{c.lower()}"
        add(f"{tag}_2hop", "hard",
            f"Starting from the {words(a)} {{{pn}}} and following {t1} to {plural(b)}, then {t2}, "
            f"which {plural(c)} are reached, and through how many {plural(b)} each?",
            [f"From {{{pn}}}, go {t1} then {t2}: which {plural(c)} are reached, and via how many {plural(b)}?"],
            f"MATCH (a:{q_ident(a)} {{{q_ident(anchor)}: ${pn}}})-[:{q_ident(t1)}]->(b:{q_ident(b)})-[:{q_ident(t2)}]->(c:{q_ident(c)}) "
            f"RETURN c.{q_ident(sc['name'])} AS {c.lower()}, count(DISTINCT b) AS via ORDER BY via DESC, {c.lower()} LIMIT 20",
            [{"name": pn, "type": ptype(v), "sample": v}], group=f"2hop:{tag}")
        two_hop += 1
    return out


def norm(cypher):
    return re.sub(r"\s+", " ", cypher.strip().lower())


# ---------------------------------------------------------------- main

def default_style():
    icons = os.path.join(ROOT, "icons")
    found = sorted(f for f in os.listdir(icons) if f.endswith(".sgicons") and ".draft." not in f) \
        if os.path.isdir(icons) else []
    return os.path.join(icons, found[0]) if len(found) == 1 else None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("snapshot")
    ap.add_argument("--out", default=os.path.join(HERE, "questions.draft.json"),
                    help="default: queries/questions.draft.json")
    ap.add_argument("--style", help="a .sgicons whose captions name each label's display property "
                    "(default: the one in icons/, if there is one)")
    ap.add_argument("--existing", help="a questions.json whose questions are not repeated")
    ap.add_argument("--prefix", help="id prefix (default: from the snapshot file name)")
    args = ap.parse_args()

    slug = args.prefix or column(os.path.basename(args.snapshot).split(".")[0])
    style_path = args.style or default_style()
    style = json.load(open(style_path)) if style_path else None
    existing = json.load(open(args.existing)) if args.existing else []

    try:
        print(f"reading {args.snapshot} ...", file=sys.stderr)
        snap = Snapshot(args.snapshot, sample=PROFILE_SAMPLE)
    except (OSError, SnapshotError) as e:
        sys.exit(str(e))
    edges, schema = profile(snap, style)
    print(f"schema: {len(schema)} labels, {len(edges)} relationship patterns "
          f"({snap.nodes:,} nodes, {snap.edges:,} edges)", file=sys.stderr)
    for l, s in schema.items():
        print(f"  {l:24} {s['count']:>10,}  key={s['key']}  name={s['name']}  "
              f"categories={s['categories'][:3]}  numbers={s['numbers'][:3]}", file=sys.stderr)
    cands = candidates(snap, edges, schema, slug, Anchors(snap, schema, edges))

    seen_cypher = {norm(q["cypher"]) for q in existing}
    seen_ids = {q["id"] for q in existing}
    out, skipped = [], 0
    for q in cands:
        if norm(q["cypher"]) in seen_cypher or q["id"] in seen_ids:
            skipped += 1
            continue
        seen_cypher.add(norm(q["cypher"]))
        seen_ids.add(q["id"])
        out.append(q)
    with open(args.out, "w") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
        f.write("\n")

    by = Counter(q["difficulty"] for q in out)
    print(f"wrote {args.out}: {len(out)} candidates ({by['easy']} easy, {by['medium']} medium, {by['hard']} hard, "
          f"{sum(1 for q in out if q.get('params'))} with parameters, "
          f"{sum(1 for q in out if q.get('unanswerable'))} unanswerable)"
          + (f"; {skipped} already in {args.existing}" if skipped else ""), file=sys.stderr)
    print("Next: queries/build.sh <snapshot> --draft " + os.path.relpath(args.out) +
          " runs them, prunes the failures and picks the final set.", file=sys.stderr)


if __name__ == "__main__":
    main()
