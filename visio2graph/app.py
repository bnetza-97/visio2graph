"""Orchestration: files -> raw docs -> interpreted pages -> graph -> outputs."""
from __future__ import annotations
import json
import os
import re
import tempfile
from .readers import read_document, ALL_EXT
from .pipeline import interpret_page, finish_page, ref_key
from .context import Context
from .graph import build_graph
from . import export, llm as llm_mod


def expand_inputs(paths):
    out = []
    for p in paths:
        if os.path.isdir(p):
            for root, _, files in os.walk(p):
                out += [os.path.join(root, f) for f in sorted(files)
                        if os.path.splitext(f)[1].lower() in ALL_EXT and not f.startswith("~$")]
        else:
            out.append(p)
    return out


def safe_key(k):
    """A property name every export format accepts: letters, digits, underscore."""
    k = re.sub(r"[^A-Za-z0-9_]+", "_", str(k).strip()).strip("_")
    return ("p_" + k if k[:1].isdigit() else k) or "prop"


def clean_overrides(d):
    """Corrections as loaded from a file or sent by the review page: only what the pipeline understands."""
    out = {}
    for key, ov in (d or {}).items() if isinstance(d, dict) else ():
        if not isinstance(ov, dict):
            continue
        ov = dict(ov)
        if isinstance(ov.get("props"), dict):
            ov["props"] = {safe_key(k): v for k, v in ov["props"].items() if v not in (None, "")}
        elif "props" in ov:
            del ov["props"]
        if "connect" in ov and not isinstance(ov["connect"], dict):
            del ov["connect"]
        out[str(key)] = ov
    return out


def load_overrides(path):
    if path and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return clean_overrides(json.load(f))
        except (ValueError, OSError) as e:
            raise SystemExit(f"Cannot read the corrections file {path}: {e}") from e
    return {}


class Result:
    def __init__(self):
        self.docs, self.pages, self.graph, self.errors, self.llm_log = [], [], None, [], []

    def units(self):
        return [u for _, _, us in self.pages for u in us]


def _interpret(docs, cfg, overrides):
    pc = cfg["pages"]
    pages = []
    for doc in docs:
        staged, doc_ctx = [], Context()
        for page in doc.pages:
            if page.background and pc.get("background") == "skip":
                continue
            if pc.get("include") and not re.search(pc["include"], page.name, re.I):
                continue
            if pc.get("exclude") and re.search(pc["exclude"], page.name, re.I):
                continue
            units, ctx = interpret_page(doc, page, cfg, overrides)
            page.context = ctx
            staged.append((page, units, ctx))
            if cfg["context"].get("scope", "document") == "document":
                doc_ctx.absorb(ctx)
        # A link drawn in two pieces joined by bubbles: what one piece says about the subnet holds for both
        by_ref = {}
        for page, units, ctx in staged:
            for u in units:
                if u.role == "edge":
                    for info in u.ends.values():
                        if info["unit"] is not None and info["unit"].role == "ref":
                            by_ref.setdefault(ref_key(info["unit"].text, cfg), []).append(u)
        for group in by_ref.values():
            for u in group:
                u.peer_cidrs = [c for o in group if o is not u for c in o.ex.get("cidrs")]
        for page, units, ctx in staged:
            pages.append((doc, page, finish_page(units, ctx, doc_ctx, cfg, overrides)))
    return pages


def enrich_links(graph, rows, cfg, source="link data"):
    """Merge values from outside the drawing (latency, utilisation ...) into the links, typed.
    rows: dicts with "a", "b" (device names), optional "a_interface"/"b_interface", and any other columns."""
    from .pipeline import auto_type
    name = lambda uid: str(graph.nodes[uid]["props"].get("name") or "").strip().lower()
    by_pair = {}
    for r in graph.rels.values():
        if r["type"] in ("CONNECTED_TO", "FLOW"):
            by_pair.setdefault(frozenset((name(r["a"]), name(r["b"]))), []).append(r)
    done = 0
    for n, row in enumerate(rows, 1):
        row = {str(k).strip(): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k}
        a0, b0 = str(row.pop("a", "") or ""), str(row.pop("b", "") or "")
        a, b = a0.lower(), b0.lower()
        ai, bi = row.pop("a_interface", ""), row.pop("b_interface", "")
        rels = by_pair.get(frozenset((a, b)), []) if a and b else []
        if ai or bi:
            from .extract import norm_interface
            ai, bi = norm_interface(ai, cfg) if ai else "", norm_interface(bi, cfg) if bi else ""

            def fits(r):
                swap = name(r["a"]) != a
                ra, rb = (r["props"].get("b_interface"), r["props"].get("a_interface")) if swap else \
                         (r["props"].get("a_interface"), r["props"].get("b_interface"))
                return (not ai or ra == ai) and (not bi or rb == bi)
            rels = [r for r in rels if fits(r)]
        if not rels:
            graph.review.append({"key": "", "kind": "link-data-unmatched", "severity": "info",
                                 "message": f"{source}, row {n}: no link between '{a0}' and '{b0}'"})
            continue
        for r in rels:
            for k, v in row.items():
                if v not in (None, "") and safe_key(k) not in ("uid", "source", "a_name", "b_name"):
                    r["props"][safe_key(k)] = auto_type(v)
        done += 1
    return done


def load_link_data(graph, paths, cfg):
    import csv
    for p in paths or []:
        with open(p, encoding="utf-8-sig", newline="") as f:
            sample = f.read(2048)
            f.seek(0)
            delim = ";" if sample.count(";") > sample.count(",") else ","
            enrich_links(graph, list(csv.DictReader(f, delimiter=delim)), cfg, os.path.basename(p))


def run(paths, cfg, overrides=None, outdir=None, use_llm=None, docs=None):
    res = Result()
    overrides = clean_overrides(overrides)
    workdir = os.path.join(outdir, "_converted") if outdir else tempfile.mkdtemp(prefix="v2g_")
    if docs is None:
        docs = []
        names = set()
        for p in expand_inputs(paths):
            try:
                doc = read_document(p, cfg, workdir)
            except Exception as e:      # one unreadable file must not stop a batch
                res.errors.append(f"{p}: {type(e).__name__}: {e}")
                continue
            if doc.name in names:       # same file name in two folders: keep keys unique
                try:
                    doc.name = os.path.relpath(p).replace(os.sep, "/")
                except ValueError:      # Windows: another drive
                    doc.name = os.path.abspath(p).replace(os.sep, "/")
                n = 2
                while doc.name in names:
                    doc.name, n = f"{doc.name} ({n})", n + 1
            names.add(doc.name)
            docs.append(doc)
    res.docs = docs
    res.pages = _interpret(docs, cfg, overrides)
    if use_llm if use_llm is not None else cfg.get("llm", {}).get("enabled"):
        cache = os.path.join(outdir, "llm_overrides.json") if outdir else None
        llm_ov, res.llm_log = llm_mod.consult(res.pages, cfg, cache)
        if llm_ov:
            merged = {k: dict(v) for k, v in llm_ov.items()}
            for k, v in overrides.items():          # the user's corrections always win
                merged[k] = {**merged.get(k, {}), **v, "source": "user"}
            res.pages = _interpret(docs, cfg, merged)
    res.graph = build_graph(res.pages, cfg)
    # "accepted as it is" in the review page: the remark is not listed again
    accepted = {k for k, ov in overrides.items() if ov.get("ok")}
    res.accepted = sum(1 for r in res.graph.review if r.get("key") in accepted)
    res.graph.review = [r for r in res.graph.review if r.get("key") not in accepted]
    try:
        load_link_data(res.graph, cfg.get("link_data"), cfg)
    except (OSError, ValueError) as e:
        res.errors.append(f"link data: {type(e).__name__}: {e}")
    return res


def build_state(res, cfg):
    docs = {}
    for doc, page, units in res.pages:
        d = docs.setdefault(doc.name, {"name": doc.name, "format": doc.fmt, "warnings": doc.warnings, "pages": []})
        us = []
        for u in units:
            item = {"key": u.key, "sid": u.s.sid, "role": u.role, "type": u.type, "name": u.name, "text": u.text,
                    "bbox": [round(x, 3) for x in u.bbox], "conf": round(min(u.conf, u.type_conf), 2), "rule": u.rule,
                    "type_rule": u.type_rule, "master": u.s.master, "fill": u.fill, "source": u.source,
                    "review": u.review, "props": u.ex.props, "sd": u.props, "desc": u.desc,
                    "zone": u.zone.key if u.zone else None, "target": u.target, "derived": u.derived,
                    "fields": u.ex.fields, "addrs": [{k: v for k, v in r.items() if v is not None} for r in getattr(u, "addrs", [])],
                    "text_color": u.text_color, "line_color": u.s.line_color,
                    # what a rule can test (for "make it a rule" in the review page)
                    "f": {"geom": u.geom, "layers": u.layers, "line_pattern": u.s.line_pattern, "image": u.image,
                          "is_group": bool(u.s.children), "kind": u.s.kind, "is_1d": bool(u.s.is_1d)}}
            if u.linear:
                item["path"] = [[round(x, 3), round(y, 3)] for x, y in u.path]
                item["ends"] = {e: {"key": i["unit"].key if i["unit"] else None, "how": i["how"], "props": i["ex"].props,
                                    "derived": i.get("derived", {}), "side": i.get("side"),
                                    "addrs": [{k: v for k, v in r.items() if v is not None} for r in i.get("addrs", [])]}
                                for e, i in u.ends.items()}
                item["lag"], item["rel"], item["directed"] = getattr(u, "lag", None), getattr(u, "rel", None), getattr(u, "directed", None)
                item["dash"] = u.s.line_pattern not in (0, 1)
            if u.role == "bus":
                item["hub"] = [t.key for t, _, _ in u.hub]
            us.append(item)
        ctx = getattr(page, "context", None)
        d["pages"].append({"index": page.index, "name": page.name, "width": page.width, "height": page.height,
                           "background": page.background, "units": us, "context": ctx.to_dict() if ctx else None,
                           "learned_direction": getattr(page, "learned_direction", None)})
    g = res.graph.to_dict()
    types = sorted({r["set"]["type"] for r in cfg["type_rules"] if r.get("set", {}).get("type")} | {"unknown"})
    stats = {"files": len(res.docs), "pages": len(res.pages)}
    for n in g["nodes"]:
        stats[n["label"]] = stats.get(n["label"], 0) + 1
    stats["links"] = sum(1 for r in g["rels"] if r["type"] == "CONNECTED_TO")
    stats["flows"] = sum(1 for r in g["rels"] if r["type"] == "FLOW")
    stats["review_items"] = len(res.graph.review)
    from . import __version__
    return {"version": __version__, "viz": cfg.get("visualization", {}), "context_scope": cfg["context"].get("scope", "document"),
            "docs": list(docs.values()), "graph": g, "review": res.graph.review, "errors": res.errors,
            "stats": stats, "types": types, "llm": res.llm_log,
            "roles": ["node", "edge", "bus", "container", "label", "ref", "note", "ignore"]}


def write_outputs(res, cfg, outdir):
    os.makedirs(outdir, exist_ok=True)
    export.write_json(res.graph, os.path.join(outdir, "graph.json"))
    export.write_graphml(res.graph, os.path.join(outdir, "graph.graphml"))
    export.write_neo4j(res.graph, os.path.join(outdir, "neo4j"))
    state = build_state(res, cfg)
    with open(os.path.join(outdir, "state.json"), "w", encoding="utf-8", errors="replace") as f:
        json.dump(state, f, ensure_ascii=False)
    with open(os.path.join(outdir, "review.csv"), "w", encoding="utf-8", errors="replace", newline="") as f:
        import csv
        w = csv.writer(f)
        w.writerow(["severity", "kind", "shape", "message"])
        for r in res.graph.review:
            w.writerow([r["severity"], r["kind"], r["key"], r["message"]])
    from .review import render_report
    with open(os.path.join(outdir, "report.html"), "w", encoding="utf-8", errors="replace") as f:
        f.write(render_report(state))
    return state
