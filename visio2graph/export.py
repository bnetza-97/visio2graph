"""Exporters: neutral JSON, GraphML, Neo4j (Cypher script + CSV), optional direct push."""
from __future__ import annotations
import csv
import json
import os
import re
from xml.sax.saxutils import escape, quoteattr

# characters XML 1.0 cannot hold at all, not even escaped
_NOT_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _x(v):
    return escape(_NOT_XML.sub("\ufffd", str(v)), {"\r": "&#13;"})


def _xa(v):
    return quoteattr(_NOT_XML.sub("\ufffd", str(v)))


def write_json(graph, path):
    with open(path, "w", encoding="utf-8", errors="replace") as f:
        json.dump(graph.to_dict(), f, indent=1, ensure_ascii=False)


def _flat(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (list, tuple)):
        return ";".join(str(x) for x in v)
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def write_graphml(graph, path):
    d = graph.to_dict()
    keys = sorted({k for n in d["nodes"] for k in n["props"]} | {"label"})
    ekeys = sorted({k for r in d["rels"] for k in r["props"]} | {"type"})
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">']
    out += [f'<key id={_xa("n_" + k)} for="node" attr.name={_xa(k)} attr.type="string"/>' for k in keys]
    out += [f'<key id={_xa("e_" + k)} for="edge" attr.name={_xa(k)} attr.type="string"/>' for k in ekeys]
    out.append('<graph edgedefault="directed">')
    for n in d["nodes"]:
        out.append(f"<node id={_xa(n['uid'])}>" + f'<data key="n_label">{_x(n["label"])}</data>' + "".join(
            f'<data key={_xa("n_" + k)}>{_x(_flat(v))}</data>' for k, v in n["props"].items()) + "</node>")
    for i, r in enumerate(d["rels"]):
        out.append(f'<edge id="e{i}" source={_xa(r["a"])} target={_xa(r["b"])}>'
                   + f'<data key="e_type">{_x(r["type"])}</data>' + "".join(
                       f'<data key={_xa("e_" + k)}>{_x(_flat(v))}</data>' for k, v in r["props"].items()) + "</edge>")
    out += ["</graph>", "</graphml>"]
    with open(path, "w", encoding="utf-8", errors="replace") as f:
        f.write("\n".join(out))


# ------------------------------------------------------------------ Neo4j
_INT64 = 2 ** 63
_ESC = {"\\": "\\\\", "'": "\\'", "\n": "\\n", "\r": "\\r", "\t": "\\t", "\b": "\\b", "\f": "\\f"}


def _storable(v):
    """Python value -> what Neo4j can keep as a property, or None for 'leave out'.
    Neo4j stores 64-bit integers, finite floats, strings, booleans and lists of ONE of these kinds."""
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v if -_INT64 <= v < _INT64 else str(v)
    if isinstance(v, float):
        return v if v == v and v not in (float("inf"), float("-inf")) else None
    if isinstance(v, (list, tuple, set, frozenset)):
        items = [x for x in (_storable(i) for i in (v if isinstance(v, (list, tuple)) else sorted(v, key=str))
                             if not isinstance(i, (list, tuple, set, frozenset, dict))) if x is not None]
        kinds = {bool if isinstance(x, bool) else float if isinstance(x, (int, float)) else str for x in items}
        if len(kinds) > 1:                       # mixed: one spelling for all
            return [_flat(x) for x in items]
        if kinds == {float} and any(isinstance(x, float) for x in items):
            return [float(x) for x in items]
        return items
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False, default=str)
    if v is None:
        return None
    # text that cannot be encoded (half of a surrogate pair from a damaged file) would abort the whole import
    return str(v).encode("utf-8", "replace").decode("utf-8")


def _cy(v):
    """Python value -> Cypher literal."""
    v = _storable(v)
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_cy(x) for x in v) + "]"
    return "'" + "".join(_ESC.get(c) or (c if c >= " " and c != "\x7f" else "\\u%04x" % ord(c)) for c in v) + "'"


def _ident(name, default):
    """A label, relationship type or property key that is safe to write between backticks."""
    return re.sub(r"[^A-Za-z0-9_]", "_", str(name)) or default


def _key(k):
    return "`" + _ident(k, "_") + "`"


def _map(props, skip=()):
    return "{" + ", ".join(f"{_key(k)}: {_cy(v)}" for k, v in props.items()
                           if k not in skip and _storable(v) is not None) + "}"


def cypher_statements(graph, batch=200):
    d = graph.to_dict()
    nodes = [dict(n, label=_ident(n["label"], "Thing")) for n in d["nodes"]]
    rels = [dict(r, type=_ident(r["type"], "RELATED_TO").upper()) for r in d["rels"]]
    labels = sorted({n["label"] for n in nodes})
    stmts = [f"CREATE CONSTRAINT `{l.lower()}_uid` IF NOT EXISTS FOR (n:`{l}`) REQUIRE n.uid IS UNIQUE" for l in labels]
    label_of = {n["uid"]: n["label"] for n in nodes}
    for l in labels:
        rows = [n for n in nodes if n["label"] == l]
        for i in range(0, len(rows), batch):
            # the id of a node is its uid alone: a property that happens to be called uid must not replace it
            data = ",\n  ".join("{uid: %s, props: %s}" % (_cy(n["uid"]), _map(n["props"], ("uid",))) for n in rows[i:i + batch])
            stmts.append(f"UNWIND [\n  {data}\n] AS row\nMERGE (n:`{l}` {{uid: row.uid}})\nSET n += row.props")
    groups = {}
    for r in rels:
        if r["a"] in label_of and r["b"] in label_of:
            groups.setdefault((r["type"], label_of[r["a"]], label_of[r["b"]], bool(r["props"].get("uid"))), []).append(r)
    for (t, la, lb, has_uid), rows in sorted(groups.items()):
        for i in range(0, len(rows), batch):
            data = ",\n  ".join("{a: %s, b: %s, props: %s}" % (_cy(r["a"]), _cy(r["b"]), _map(r["props"]))
                                for r in rows[i:i + batch])
            merge = f"MERGE (a)-[e:`{t}` {{uid: row.props.uid}}]->(b)" if has_uid else f"MERGE (a)-[e:`{t}`]->(b)"
            stmts.append(f"UNWIND [\n  {data}\n] AS row\nMATCH (a:`{la}` {{uid: row.a}})\nMATCH (b:`{lb}` {{uid: row.b}})\n"
                         f"{merge}\nSET e += row.props")
    return stmts


def write_neo4j(graph, outdir):
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "import.cypher"), "w", encoding="utf-8", errors="replace") as f:
        f.write("// Generated by visio2graph. Idempotent: safe to run again after re-conversion.\n"
                "// cypher-shell -u neo4j -p <password> -f import.cypher   (or paste into Neo4j Browser)\n")
        for s in cypher_statements(graph):
            f.write(s + ";\n\n")
    d = graph.to_dict()
    for label in sorted({n["label"] for n in d["nodes"]}):
        rows = [n for n in d["nodes"] if n["label"] == label]
        cols = sorted({k for n in rows for k in n["props"]})
        with open(os.path.join(outdir, f"nodes_{label}.csv"), "w", newline="", encoding="utf-8", errors="replace") as f:
            w = csv.writer(f)
            w.writerow(["uid"] + cols)
            for n in rows:
                w.writerow([n["uid"]] + [_flat(n["props"].get(c, "")) for c in cols])
    for t in sorted({r["type"] for r in d["rels"]}):
        rows = [r for r in d["rels"] if r["type"] == t]
        cols = sorted({k for r in rows for k in r["props"]})
        with open(os.path.join(outdir, f"rels_{t}.csv"), "w", newline="", encoding="utf-8", errors="replace") as f:
            w = csv.writer(f)
            w.writerow(["from", "to"] + cols)
            for r in rows:
                w.writerow([r["a"], r["b"]] + [_flat(r["props"].get(c, "")) for c in cols])


def push_neo4j(graph, uri, user, password, database=None):
    """Write straight into a running Neo4j (needs: pip install neo4j). Returns the number of statements run."""
    try:
        from neo4j import GraphDatabase
        from neo4j.exceptions import AuthError, DriverError, Neo4jError, ServiceUnavailable
    except ImportError as e:
        raise SystemExit("The 'neo4j' Python driver is not installed. Run: pip install neo4j\n"
                         "or load neo4j/import.cypher with cypher-shell instead.") from e
    stmts = cypher_statements(graph)
    try:
        driver = GraphDatabase.driver(uri, auth=(user, password))
    except (ValueError, DriverError) as e:
        raise SystemExit(f"Neo4j: cannot use {uri!r}: {e}") from e
    try:
        with driver.session(database=database) as session:
            for s in stmts:
                session.run(s).consume()
    except AuthError as e:
        raise SystemExit(f"Neo4j at {uri} refused the login for user {user!r} "
                         "(check --password or the NEO4J_PASSWORD environment variable).") from e
    except ServiceUnavailable as e:
        raise SystemExit(f"Neo4j at {uri} cannot be reached: {e}") from e
    except (Neo4jError, DriverError) as e:
        raise SystemExit(f"Neo4j at {uri} rejected the import: {getattr(e, 'message', None) or e}") from e
    finally:
        driver.close()
    return len(stmts)
