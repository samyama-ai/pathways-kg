"""Read a .sgsnap snapshot in Python: no samyama binary, no server.

A .sgsnap is newline-delimited JSON, usually gzipped: a header line, then one
record per line, nodes ("t": "n") before edges ("t": "e"), and possibly index
("i") and hierarchy ("h") records, which are skipped here. Versions 1 and 2 are
read. An encrypted snapshot has to be decrypted first.

The file is only read, never written: the engine is the one writer of snapshot
headers (`samyama snapshot-icons`, `samyama catalog-build --link`).

    from sgsnap import Snapshot
    snap = Snapshot("pathways.sgsnap")
    snap.labels        {label: node count}
    snap.patterns      {(src label, edge type, dst label): edge count}
    snap.samples       {label: [(id, props), ...]}  the first `sample` nodes of each label
    snap.label_props   {label: {property: nodes that have it}}  over every node

`fetch()` makes a second pass for what the first could not keep: the properties
of chosen nodes, and the out-neighbours of chosen nodes along chosen patterns.

The engine trims every string on import, so strings are trimmed here too: a
value read here matches the value a query binds.

Standard library only.
"""
import gzip
import json
import math
from collections import Counter

GZIP_MAGIC = b"\x1f\x8b"
SUPPORTED_VERSIONS = (1, 2)
METADATA_RECORDS = ("i", "h")


class SnapshotError(Exception):
    pass


def _open(path):
    with open(path, "rb") as f:
        head = f.read(2)
    if head == GZIP_MAGIC:
        return gzip.open(path, "rt", encoding="utf-8", newline="\n")
    return open(path, "r", encoding="utf-8", newline="\n")


def _no_constant(name):
    raise ValueError(f"{name} is not valid JSON")


def _finite(text):
    v = float(text)
    if not math.isfinite(v):
        raise ValueError(f"number {text} is out of range")
    return v


def _trim(v):
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, list):
        return [_trim(x) for x in v]
    if isinstance(v, dict):
        return {k: _trim(x) for k, x in v.items()}
    return v


def _records(path):
    """(line number, record) for every node and edge, after checking the header."""
    with _open(path) as f:
        first = f.readline()
        try:
            header = json.loads(first)
        except json.JSONDecodeError:
            raise SnapshotError(f"{path}: line 1 is not JSON: an encrypted snapshot has to be decrypted first")
        if not isinstance(header, dict) or header.get("format") != "sgsnap":
            raise SnapshotError(f"{path}: not an sgsnap header (no \"format\": \"sgsnap\")")
        version = header.get("version")
        if isinstance(version, bool) or version not in SUPPORTED_VERSIONS:
            raise SnapshotError(f"{path}: unsupported snapshot version {json.dumps(version)} (expected 1 or 2)")
        yield 1, header
        for number, line in enumerate(f, 2):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line, parse_constant=_no_constant, parse_float=_finite)
            except (json.JSONDecodeError, ValueError, RecursionError) as e:
                raise SnapshotError(f"{path}: line {number}: {e}") from e
            kind = rec.get("t") if isinstance(rec, dict) else None
            if kind in METADATA_RECORDS:
                continue
            if kind not in ("n", "e"):
                raise SnapshotError(f"{path}: line {number}: unknown record type {json.dumps(kind)}")
            if not isinstance(rec.get("props"), dict):
                raise SnapshotError(f"{path}: line {number}: \"props\" is not an object")
            yield number, rec


class Snapshot:
    def __init__(self, path, sample=20000):
        self.path = path
        self.header = None
        self.labels = Counter()
        self.label_props = {}
        self.samples = {}
        self.patterns = Counter()
        self.out_degree = {}     # pattern -> Counter(src id -> edges)
        self.in_degree = {}      # pattern -> Counter(dst id -> edges)
        self.degree = Counter()  # node id -> edges, both directions
        self.label_of = {}       # node id -> first label (None for an unlabeled node)
        nodes = edges = 0
        for number, rec in _records(path):
            if number == 1:
                self.header = rec
                continue
            if rec["t"] == "n":
                labels = rec.get("labels")
                if not isinstance(labels, list) or not all(isinstance(x, str) for x in labels):
                    raise SnapshotError(f"{path}: line {number}: \"labels\" is not an array of strings")
                nodes += 1
                label = labels[0] if labels else None
                self.label_of[rec["id"]] = label
                if label is None:
                    continue
                self.labels[label] += 1
                seen = self.label_props.setdefault(label, Counter())
                props = rec["props"]
                for k, v in props.items():
                    if v not in (None, "", [], {}):
                        seen[k] += 1
                kept = self.samples.setdefault(label, [])
                if len(kept) < sample:
                    kept.append((rec["id"], _trim(props)))
            else:
                edges += 1
                src, dst, etype = rec.get("src"), rec.get("tgt"), rec.get("type")
                if not isinstance(etype, str):
                    raise SnapshotError(f"{path}: line {number}: \"type\" is not a string")
                self.degree[src] += 1
                self.degree[dst] += 1
                a, b = self.label_of.get(src), self.label_of.get(dst)
                if a is None or b is None:
                    continue
                p = (a, etype, b)
                self.patterns[p] += 1
                self.out_degree.setdefault(p, Counter())[src] += 1
                self.in_degree.setdefault(p, Counter())[dst] += 1
        if self.header is None:
            raise SnapshotError(f"{path}: empty file")
        for what, got in (("node_count", nodes), ("edge_count", edges)):
            claimed = self.header.get(what)
            if isinstance(claimed, int) and not isinstance(claimed, bool) and claimed != got:
                raise SnapshotError(f"{path}: header says {what} {claimed:,} but the file holds {got:,} "
                                    "(truncated or modified?)")
        self.nodes, self.edges = nodes, edges

    def fetch(self, node_ids=(), neighbours=None):
        """Second pass. Returns ({id: props} for node_ids, {pattern: {src: [dst, ...]}}) where
        neighbours is {pattern: {src ids}}: the out-neighbours of those nodes along that pattern."""
        node_ids = set(node_ids)
        neighbours = neighbours or {}
        props, adj = {}, {p: {} for p in neighbours}
        by_type = {}
        for p, srcs in neighbours.items():
            by_type.setdefault(p[1], []).append((p, set(srcs)))
        for number, rec in _records(self.path):
            if number == 1:
                continue
            if rec["t"] == "n":
                if rec["id"] in node_ids:
                    props[rec["id"]] = _trim(rec["props"])
            elif rec["type"] in by_type:
                for p, srcs in by_type[rec["type"]]:
                    if rec["src"] in srcs and self.label_of.get(rec["tgt"]) == p[2]:
                        adj[p].setdefault(rec["src"], []).append(rec["tgt"])
        return props, adj
