#!/usr/bin/env python3
"""Check a node style (.sgicons) against its snapshot. icons/build.sh calls this.

    python3 icons/check_style.py <snapshot.sgsnap> <style.sgicons> [--url http://host:port | --no-server]

In Python, from the snapshot (scripts/sgsnap.py):
  - the file is samyama.icons/1 with only the keys format, nodes and edges;
  - every colour is #RRGGBB, every icon lucide:<Name> with a name Samyama
    Insight carries (ICON_SET in generate_icons.py);
  - every label in the snapshot has an entry, and every entry names a label the
    snapshot has; every edge entry names a relationship type it has;
  - every caption is a property that nodes of that label have.

Then on a server (a temporary one with the snapshot loaded, or --url):
PUT /api/icons, which refuses a style with any invalid entry and reports the
labels it leaves unstyled, the ones it does not know, and any warnings. Any of
those fails the check too. On --url this replaces that graph's style.

Exit status: 0 when the style passes, 1 when it does not.
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
sys.path.insert(0, HERE)
from generate_icons import FORMAT, ICON_SET  # noqa: E402
from sgsnap import Snapshot, SnapshotError  # noqa: E402

COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")


def problems(style, snap):
    out = []
    if not isinstance(style, dict):
        return ["the style is not a JSON object"]
    extra = sorted(set(style) - {"format", "nodes", "edges"})
    if extra:
        out.append(f"unknown top-level keys {extra}")
    if style.get("format") != FORMAT:
        out.append(f"format must be {FORMAT}")
    nodes, edges = style.get("nodes") or {}, style.get("edges") or {}
    for label, e in sorted(nodes.items()):
        if not isinstance(e, dict):
            out.append(f"{label}: entry is not an object")
            continue
        extra = sorted(set(e) - {"color", "icon", "caption"})
        if extra:
            out.append(f"{label}: unknown fields {extra}")
        if "color" in e and not COLOUR.match(str(e["color"])):
            out.append(f"{label}: colour {e['color']!r} is not #RRGGBB")
        icon = str(e.get("icon", ""))
        if icon and not icon.startswith("lucide:"):
            out.append(f"{label}: icon {icon!r} lacks the lucide: prefix")
        elif icon and icon[len("lucide:"):] not in ICON_SET:
            out.append(f"{label}: icon {icon!r} is not one Samyama Insight carries")
        if label not in snap.labels:
            out.append(f"{label}: not a label in the snapshot")
        elif "caption" in e and not snap.label_props.get(label, {}).get(e["caption"]):
            out.append(f"{label}: caption {e['caption']!r} is not a property its nodes have")
    for label in sorted(set(snap.labels) - set(nodes)):
        out.append(f"{label}: label in the snapshot has no entry")
    types = {t for _, t, _ in snap.patterns}
    for t, e in sorted(edges.items()):
        if t not in types:
            out.append(f"edge {t}: not a relationship type in the snapshot")
        colour = e.get("color") if isinstance(e, dict) else e
        if colour is not None and not COLOUR.match(str(colour)):
            out.append(f"edge {t}: colour {colour!r} is not #RRGGBB")
    return out


def server_check(snapshot, style, url):
    from samyama_server import Server
    srv = Server(url)
    try:
        if not url:
            srv.load(snapshot)
        status, body = srv.put_icons(style)
    finally:
        srv.close()
    if status != 200:
        return [f"server refused the style ({status}): {p}" for p in body.get("problems", [body.get("error")])]
    r = body.get("icons") or {}
    out = [f"server: label {l} is unstyled" for l in r.get("unstyled", [])]
    out += [f"server: label {l} is unknown to the graph" for l in r.get("unknown_labels", [])]
    out += [f"server: relationship type {t} is unknown to the graph" for t in r.get("unknown_edge_types", [])]
    out += [f"server: {w}" for w in r.get("warnings", [])]
    print(f"server: PUT /api/icons accepted it; {r.get('styled')} labels styled", file=sys.stderr)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("snapshot")
    ap.add_argument("style")
    ap.add_argument("--url", help="a running server that has this snapshot loaded (its style is replaced)")
    ap.add_argument("--no-server", action="store_true", help="the Python checks only")
    args = ap.parse_args()

    try:
        style = json.load(open(args.style))
    except (OSError, json.JSONDecodeError) as e:
        sys.exit(f"{args.style}: {e}")
    try:
        snap = Snapshot(args.snapshot, sample=0)
    except (OSError, SnapshotError) as e:
        sys.exit(str(e))
    found = problems(style, snap)
    print(f"style: {len(style.get('nodes') or {})} labels, {len(style.get('edges') or {})} relationship types; "
          f"snapshot: {len(snap.labels)} labels", file=sys.stderr)
    if not found and not args.no_server:
        found = server_check(args.snapshot, style, args.url)
    for p in found:
        print(f"  {p}", file=sys.stderr)
    if found:
        sys.exit(f"style: {len(found)} problem(s)")
    print("style: OK", file=sys.stderr)


if __name__ == "__main__":
    main()
