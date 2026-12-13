"""Command line: convert | inspect | review | init-config | push"""
from __future__ import annotations
import argparse
import collections
import json
import os
import shutil
import sys
from . import __version__
from .config import load_config, DEFAULT_PATH
from .rules import validate


def _cfg(args):
    paths = list(args.config or [])
    saved = os.path.join(getattr(args, "out", "") or "", "review_config.yaml")
    if getattr(args, "out", None) and os.path.exists(saved) and not getattr(args, "no_saved_rules", False) \
            and os.path.abspath(saved) not in [os.path.abspath(p) for p in paths]:
        paths.append(saved)                 # settings and rules made in the review page
        print(f"Using the settings and rules saved by the review page: {saved}", file=sys.stderr)
    try:
        cfg = load_config(*paths)
    except (OSError, ValueError) as e:
        sys.exit(f"Cannot read the configuration: {e}")
    if getattr(args, "link_data", None):
        cfg["link_data"] = list(cfg.get("link_data") or []) + args.link_data
    problems = validate(cfg)
    if problems:
        sys.exit("Configuration problems:\n  " + "\n  ".join(problems))
    return cfg


def cmd_convert(args):
    from .app import run, write_outputs, load_overrides
    cfg = _cfg(args)
    ov_path = args.overrides or os.path.join(args.out, "overrides.json")
    res = run(args.inputs, cfg, load_overrides(ov_path), args.out, True if args.llm else None)
    state = write_outputs(res, cfg, args.out)
    for e in res.errors:
        print("ERROR", e, file=sys.stderr)
    for d in res.docs:
        for w in d.warnings:
            print(f"WARNING {d.name}: {w}", file=sys.stderr)
    for line in res.llm_log:
        print("LLM:", line)
    st = state["stats"]
    print(f"{st['files']} file(s), {st['pages']} page(s) -> {st.get('Device', 0)} devices, {st['links']} links, "
          f"{st.get('Zone', 0)} zones, {st.get('Subnet', 0)} subnets, {st.get('IPAddress', 0)} addresses; "
          f"{st['review_items']} item(s) to review")
    print(f"Output in {args.out}: graph.json, graph.graphml, neo4j/import.cypher, report.html, review.csv")
    if args.neo4j_uri:
        from .export import push_neo4j
        push_neo4j(res.graph, args.neo4j_uri, args.neo4j_user, args.neo4j_password or os.environ.get("NEO4J_PASSWORD", ""),
                   args.neo4j_database)
        print(f"Pushed to {args.neo4j_uri}")
    return 1 if res.errors and not res.docs else 0


def cmd_inspect(args):
    """Show what is in a file so you can write rules for it."""
    from .app import expand_inputs
    from .readers import read_document
    from .readers.common import color_name
    cfg = _cfg(args)
    for path in expand_inputs(args.inputs):
        doc = read_document(path, cfg)
        print(f"== {doc.name} ({doc.fmt}), {len(doc.pages)} page(s)")
        for page in doc.pages:
            shapes = list(page.shapes.values())
            top = [s for s in shapes if s.parent is None]
            print(f"\n-- page {page.index} '{page.name}' {page.width:.1f}x{page.height:.1f} in"
                  f"{' [background]' if page.background else ''}: {len(top)} top-level shapes, "
                  f"{len(shapes)} total, {len(page.connects)} glue records, layers={page.layers}")
            masters = collections.Counter((s.master or "(no stencil)") + (" [1-D]" if s.is_1d else "") for s in top)
            print("   stencils:")
            for m, n in masters.most_common(40):
                ex = next((s.text.split("\n")[0] for s in top if (s.master or "(no stencil)") == m.replace(" [1-D]", "") and s.text), "")
                print(f"     {n:5d}  {m:40s} e.g. text: {ex[:40]!r}")
            fills = collections.Counter(f"{s.fill} ({color_name(s.fill)})" for s in top if s.fill and not s.is_1d)
            if fills:
                print("   fill colours:", ", ".join(f"{c} x{n}" for c, n in fills.most_common(12)))
            imgs = collections.Counter(s.image for s in shapes if s.image)
            if imgs:
                print("   picture hashes:", ", ".join(f"{c} x{n}" for c, n in imgs.most_common(12)))
            keys = collections.Counter(k for s in shapes for k in s.props)
            if keys:
                print("   Shape Data fields:", ", ".join(f"{k} x{n}" for k, n in keys.most_common(20)))
            if args.shapes:
                for s in top:
                    print(f"     #{s.sid:>5} {'1D' if s.is_1d else s.kind[:5]:5} master={s.master!r} "
                          f"bbox=({s.bbox[0]:.2f},{s.bbox[1]:.2f},{s.bbox[2]:.2f},{s.bbox[3]:.2f}) "
                          f"fill={s.fill} text={s.text[:50]!r} props={s.props}")
    return 0


def cmd_review(args):
    from .review import ReviewApp, make_server
    _cfg(args)
    try:
        app = ReviewApp(args.inputs, args.config or [], args.out, True if args.llm else None, args.link_data)
    except ValueError as e:         # e.g. a review_config.yaml that was edited by hand and no longer loads
        sys.exit(f"{e}\nFix or delete {os.path.join(args.out, 'review_config.yaml')} and start again.")
    try:
        srv = make_server(app, args.host, args.port)
    except (OSError, OverflowError) as e:
        sys.exit(f"Cannot open the review page on {args.host}:{args.port} ({getattr(e, 'strerror', None) or e}). "
                 f"Is another review still running? Otherwise choose another port, e.g. --port {args.port + 35 if 0 < args.port < 65000 else 8800}.")
    print(f"Review page: http://{args.host}:{args.port}/   (Ctrl+C to stop)\n"
          f"  corrections of single shapes -> {app.ov_path}\n"
          f"  settings and rules made in the page -> {app.rc_path}\n"
          f"Both are used again by: visio2graph convert <files> -o {args.out}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def cmd_init(args):
    shutil.copyfile(DEFAULT_PATH, args.path)
    print(f"Wrote {args.path}. Delete everything you do not want to change; the defaults still apply.")
    return 0


def cmd_push(args):
    from .export import push_neo4j
    from .graph import Graph
    with open(os.path.join(args.out, "graph.json"), encoding="utf-8") as f:
        d = json.load(f)
    g = Graph()
    g.nodes = {n["uid"]: n for n in d["nodes"]}
    g.rels = {i: r for i, r in enumerate(d["rels"])}
    push_neo4j(g, args.uri, args.user, args.password or os.environ.get("NEO4J_PASSWORD", ""), args.database)
    print(f"Pushed {len(g.nodes)} nodes and {len(g.rels)} relationships to {args.uri}")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="visio2graph", description="Convert Visio diagrams into a graph (rule-based).")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, out=True):
        sp.add_argument("inputs", nargs="+", help="Visio files or folders (.vsdx .vsdm .vstx .vdx .vsd)")
        sp.add_argument("-c", "--config", action="append", help="rule config (YAML/JSON); may be repeated, later wins")
        if out:
            sp.add_argument("-o", "--out", default="v2g_out", help="output folder (default: v2g_out)")
            sp.add_argument("--llm", action="store_true", help="ask the configured LLM about unresolved items")
            sp.add_argument("--link-data", action="append", metavar="CSV",
                            help="values per link from outside the drawing (columns a,b,<property>...), e.g. latency_ms")

    c = sub.add_parser("convert", help="convert files and write graph + Neo4j import + report")
    common(c)
    c.add_argument("--overrides", help="corrections file (default: <out>/overrides.json)")
    c.add_argument("--no-saved-rules", action="store_true",
                   help="ignore <out>/review_config.yaml (settings and rules saved by the review page)")
    c.add_argument("--neo4j-uri", help="also write directly to Neo4j, e.g. bolt://localhost:7687")
    c.add_argument("--neo4j-user", default="neo4j")
    c.add_argument("--neo4j-password")
    c.add_argument("--neo4j-database")
    c.set_defaults(fn=cmd_convert)
    i = sub.add_parser("inspect", help="list stencils, colours and data fields found in files (for writing rules)")
    common(i, out=False)
    i.add_argument("--shapes", action="store_true", help="also list every top-level shape")
    i.set_defaults(fn=cmd_inspect)
    r = sub.add_parser("review", help="start the local review UI")
    common(r)
    r.add_argument("--host", default="127.0.0.1")
    r.add_argument("--port", type=int, default=8765)
    r.set_defaults(fn=cmd_review)
    n = sub.add_parser("init-config", help="write the fully commented default config to a file")
    n.add_argument("path")
    n.set_defaults(fn=cmd_init)
    u = sub.add_parser("push", help="load a previous result into Neo4j")
    u.add_argument("out", help="output folder of a previous convert")
    u.add_argument("--uri", required=True)
    u.add_argument("--user", default="neo4j")
    u.add_argument("--password")
    u.add_argument("--database")
    u.set_defaults(fn=cmd_push)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
