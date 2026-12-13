"""Test tool: turn a draw.io network diagram into a Visio file plus ground truth.

draw.io files state explicitly which devices a link joins and which label sits at which end,
so they give a known-correct answer. The Visio file written here can be made as untidy as
real drawings (lost glue, captions as loose text, devices without names), and the converter's
result is then scored against the truth.  Not part of the product; used by the tests.
"""
from __future__ import annotations
import base64
import html
import json
import math
import os
import random
import re
import sys
import urllib.parse
import xml.etree.ElementTree as ET
import zlib

sys.path.insert(0, os.path.dirname(__file__))
from vsdx_builder import Sh, write_vsdx   # noqa: E402

PX = 1 / 100.0      # draw.io pixels -> inches


def _clean(v):
    v = re.sub(r"(?i)<br\s*/?>|</div>|</p>", "\n", v or "")
    v = html.unescape(re.sub(r"<[^>]+>", "", v)).replace("\xa0", " ")
    return "\n".join(l.strip() for l in v.split("\n") if l.strip())


def _style(s):
    out = {}
    for part in (s or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k] = v
        elif part:
            out[part] = "1"
    return out


def load_drawio(path, page=0):
    root = ET.parse(path).getroot()
    diagrams = [root] if root.tag == "mxGraphModel" else root.findall("diagram")
    d = diagrams[page]
    model = d if d.tag == "mxGraphModel" else d.find("mxGraphModel")
    if model is None:       # compressed: base64 + raw deflate + url-encoding
        raw = zlib.decompress(base64.b64decode(d.text.strip()), -15).decode("utf-8")
        model = ET.fromstring(urllib.parse.unquote(raw))
    cells = {}
    for el in model.iter():
        if el.tag in ("object", "UserObject"):
            mc = el.find("mxCell")
            if mc is None:
                continue
            cid, value = el.get("id"), el.get("label", "")
            data = {k: v for k, v in el.attrib.items() if k not in ("id", "label", "placeholders")}
        elif el.tag == "mxCell":
            if el.get("id") is None:
                continue        # wrapped in <object>, handled above
            mc, cid, value, data = el, el.get("id"), el.get("value", ""), {}
        else:
            continue
        geo = mc.find("mxGeometry")
        c = {"id": cid, "value": _clean(value), "style": _style(mc.get("style")), "parent": mc.get("parent"),
             "vertex": mc.get("vertex") == "1", "edge": mc.get("edge") == "1", "source": mc.get("source"),
             "target": mc.get("target"), "data": data, "geo": None, "points": [], "sp": None, "tp": None, "off": (0, 0)}
        if geo is not None:
            f = lambda k: float(geo.get(k) or 0)
            c["geo"] = {"x": f("x"), "y": f("y"), "w": f("width"), "h": f("height"), "rel": geo.get("relative") in ("1", "-1")}
            for ch in geo:
                if ch.tag == "Array":
                    c["points"] = [(float(p.get("x") or 0), float(p.get("y") or 0)) for p in ch]
                elif ch.tag == "mxPoint":
                    pt = (float(ch.get("x") or 0), float(ch.get("y") or 0))
                    if ch.get("as") == "sourcePoint":
                        c["sp"] = pt
                    elif ch.get("as") == "targetPoint":
                        c["tp"] = pt
                    elif ch.get("as") == "offset":
                        c["off"] = pt
        cells[cid] = c
    return cells


def _icon(st):
    for k in ("prIcon", "shape", "image"):
        if st.get(k):
            name = st[k].split("/")[-1].split(".")[-1] if k != "shape" else ".".join(st[k].split(".")[2:]) or st[k]
            return re.sub(r"[_.]+", " ", name).strip() or "shape"
    if "ellipse" in st:
        return "ellipse"
    if "rounded" in st:
        return "rounded rectangle"
    return "rectangle"


def _clip(c, toward):
    """Point where the line from the centre of box c towards `toward` leaves the box."""
    cx, cy = c["ax"] + c["w"] / 2, c["ay"] + c["h"] / 2
    dx, dy = toward[0] - cx, toward[1] - cy
    if dx == 0 and dy == 0:
        return cx, cy
    s = min((c["w"] / 2) / abs(dx) if dx else 1e9, (c["h"] / 2) / abs(dy) if dy else 1e9)
    return cx + dx * s, cy + dy * s


def convert(path, out, page=0, seed=1, unglue=0.0, detach=0.0, drop_names=0.0, label_shift=0.0, masters="style"):
    """Returns the ground truth dict; writes `out` (.vsdx)."""
    rnd = random.Random(seed)
    cells = load_drawio(path, page)
    verts = {k: c for k, c in cells.items() if c["vertex"] and c["geo"] and not c["geo"]["rel"]}
    edges = {k: c for k, c in cells.items() if c["edge"]}
    elabels = [c for c in cells.values() if c["vertex"] and c["parent"] in edges]

    def origin(c, depth=0):
        p = cells.get(c["parent"])
        if p is None or not p["vertex"] or not p["geo"] or depth > 20:
            return 0.0, 0.0
        ox, oy = origin(p, depth + 1)
        return ox + p["geo"]["x"], oy + p["geo"]["y"]
    for c in verts.values():
        ox, oy = origin(c)
        c["ax"], c["ay"], c["w"], c["h"] = c["geo"]["x"] + ox, c["geo"]["y"] + oy, c["geo"]["w"], c["geo"]["h"]
    if not verts:
        raise ValueError("no shapes")
    parents = {c["parent"] for c in verts.values()}
    # draw.io templates rarely use real containers: a box that simply lies behind several shapes is an area
    areas = sorted(c["w"] * c["h"] for c in verts.values())
    med = areas[len(areas) // 2]
    for c in verts.values():
        if c["w"] * c["h"] > 4 * med and "text" not in c["style"]:
            inner = sum(1 for o in verts.values() if o is not c and o["w"] * o["h"] < 0.8 * c["w"] * c["h"]
                        and c["ax"] <= o["ax"] + o["w"] / 2 <= c["ax"] + c["w"] and c["ay"] <= o["ay"] + o["h"] / 2 <= c["ay"] + c["h"])
            if inner >= 2:
                parents.add(c["id"])
    minx = min(c["ax"] for c in verts.values()) - 150
    miny = min(c["ay"] for c in verts.values()) - 150
    maxx = max(c["ax"] + c["w"] for c in verts.values()) + 150
    maxy = max(c["ay"] + c["h"] for c in verts.values()) + 150
    H = (maxy - miny) * PX

    def P(x, y):        # draw.io px (y down) -> Visio inches (y up)
        return (x - minx) * PX, H - (y - miny) * PX

    sid = [0]

    def nid():
        sid[0] += 1
        return sid[0]

    master_ids, master_defs = {}, []

    def master(name):
        if masters == "none":
            return None
        if masters == "generic":
            name = "Sheet"
        if name not in master_ids:
            master_ids[name] = len(master_defs)
            master_defs.append((len(master_defs), name, [Sh(5, 0.5, 0.5, 1, 1)]))
        return master_ids[name]
    conn = master("Dynamic connector") if masters != "none" else None
    if conn is not None:
        master_defs[conn] = (conn, "Dynamic connector", [Sh(5, one_d=((0, 0), (1, 0)))])

    shapes, connects = [], []
    truth = {"source": os.path.basename(path), "nodes": {}, "links": [], "containers": {}, "texts": []}
    order = sorted(verts.values(), key=lambda c: -(c["w"] * c["h"]))       # big boxes first = behind
    for c in order:
        st = c["style"]
        cx, cy = P(c["ax"] + c["w"] / 2, c["ay"] + c["h"] / 2)
        w, h = max(c["w"] * PX, 0.02), max(c["h"] * PX, 0.02)
        is_text = "text" in st or st.get("shape") == "text" or (st.get("fillColor") == "none" and st.get("strokeColor") == "none")
        is_container = c["id"] in parents or "swimlane" in st or st.get("container") == "1"
        s = nid()
        c["sid"] = s
        if is_text:
            if c["value"]:
                shapes.append(Sh(s, cx, cy, w, h, text=c["value"], pattern=0, fill_pattern=0, geom=None))
                truth["texts"].append({"sid": str(s), "text": c["value"]})
            continue
        if is_container:
            fill = st.get("fillColor") if re.fullmatch(r"#[0-9a-fA-F]{6}", st.get("fillColor", "")) else "#eeeeee"
            shapes.append(Sh(s, cx, cy, w, h, text=c["value"] or None, fill=fill))
            truth["containers"][str(s)] = {"id": c["id"], "label": c["value"]}
            continue
        label = c["value"]
        keep = bool(label) and rnd.random() >= drop_names
        loose = keep and rnd.random() < detach
        props = {k: v for k, v in c["data"].items() if v and len(v) < 80} or None
        m = master(_icon(st))
        fill = st.get("fillColor") if re.fullmatch(r"#[0-9a-fA-F]{6}", st.get("fillColor", "")) else None
        shapes.append(Sh(s, cx, cy, w, h, text=label if keep and not loose else None, master=m,
                         geom=None if m is not None else "rect", props=props, fill=fill))
        if loose:
            lines = label.split("\n")
            tw, th = max(0.4, 0.075 * max(len(l) for l in lines)), 0.17 * len(lines)
            shapes.append(Sh(nid(), cx, cy - h / 2 - 0.06 - th / 2, tw, th, text=label, pattern=0, fill_pattern=0, geom=None))
        truth["nodes"][str(s)] = {"id": c["id"], "label": label if keep else "", "icon": _icon(st), "loose_label": loose}

    for e in edges.values():
        a, b = verts.get(e["source"]), verts.get(e["target"])
        st = e["style"]
        wps = list(e["points"])
        if a is not None:
            tw = wps[0] if wps else ((b["ax"] + b["w"] / 2, b["ay"] + b["h"] / 2) if b is not None else e["tp"])
            if "exitX" in st and "exitY" in st:
                pa = (a["ax"] + float(st["exitX"]) * a["w"], a["ay"] + float(st["exitY"]) * a["h"])
                if st.get("exitPerimeter", "1") != "0":
                    pa = _clip(a, pa)
            else:
                pa = _clip(a, tw) if tw else None
        else:
            pa = e["sp"]
        if b is not None:
            tw = wps[-1] if wps else ((a["ax"] + a["w"] / 2, a["ay"] + a["h"] / 2) if a is not None else e["sp"])
            if "entryX" in st and "entryY" in st:
                pb = (b["ax"] + float(st["entryX"]) * b["w"], b["ay"] + float(st["entryY"]) * b["h"])
                if st.get("entryPerimeter", "1") != "0":
                    pb = _clip(b, pb)
            else:
                pb = _clip(b, tw) if tw else None
        else:
            pb = e["tp"]
        if pa is None or pb is None:
            continue
        poly = [pa] + wps + [pb]
        ends = {}
        for side, node in (("a", a), ("b", b)):
            glued = node is not None and "sid" in node and rnd.random() >= unglue
            ends[side] = glued
            if node is not None and not glued:      # pull the loose end slightly off the shape, as hand-drawn lines are
                i0, i1 = (0, 1) if side == "a" else (-1, -2)
                (x0, y0), (x1, y1) = poly[i0], poly[i1]
                L = math.hypot(x1 - x0, y1 - y0) or 1
                gap = rnd.uniform(0, 6)
                poly[i0] = (x0 + (x1 - x0) / L * gap, y0 + (y1 - y0) / L * gap)
        s = nid()
        page_pts = [P(*p) for p in poly]
        dashed = st.get("dashed") == "1"
        shapes.append(Sh(s, master=conn, one_d=(page_pts[0], page_pts[-1]), route=page_pts[1:-1],
                         text=e["value"] or None, pattern=2 if dashed else None))
        for side, node in (("a", a), ("b", b)):
            if ends[side]:
                connects.append((s, "BeginX" if side == "a" else "EndX", node["sid"], "PinX"))
        link = {"sid": str(s), "a": str(a["sid"]) if a is not None and "sid" in a else None,
                "b": str(b["sid"]) if b is not None and "sid" in b else None, "a_label": "", "b_label": "",
                "mid": e["value"], "glued": [ends["a"], ends["b"]]}
        seglen = [math.dist(page_pts[i], page_pts[i + 1]) for i in range(len(page_pts) - 1)]
        total = sum(seglen) or 1e-9
        for lab in (l for l in elabels if l["parent"] == e["id"]):
            if not lab["value"]:
                continue
            x = lab["geo"]["x"] if lab["geo"] else 0.0
            t = min(1.0, max(0.0, (x + 1) / 2))
            run, pos, tangent = t * total, page_pts[0], (1.0, 0.0)
            for i, L in enumerate(seglen):
                if run <= L or i == len(seglen) - 1:
                    f = run / L if L else 0
                    (x0, y0), (x1, y1) = page_pts[i], page_pts[i + 1]
                    pos = (x0 + (x1 - x0) * f, y0 + (y1 - y0) * f)
                    tangent = ((x1 - x0) / (L or 1), (y1 - y0) / (L or 1))
                    break
                run -= L
            ox, oy = lab["off"][0] * PX, -lab["off"][1] * PX
            px, py = pos[0] + ox - tangent[1] * label_shift, pos[1] + oy + tangent[0] * label_shift
            lines = lab["value"].split("\n")
            shapes.append(Sh(nid(), px, py, max(0.3, 0.065 * max(len(l) for l in lines)), 0.16 * len(lines),
                             text=lab["value"], pattern=0, fill_pattern=0, geom=None))
            if t < 0.4:
                link["a_label"] = lab["value"]
            elif t > 0.6:
                link["b_label"] = lab["value"]
            else:
                link["mid"] = (link["mid"] + " " + lab["value"]).strip()
        truth["links"].append(link)
    linked = {l[k] for l in truth["links"] for k in ("a", "b")}
    for k in [k for k, n in truth["nodes"].items() if not n["label"] and not truth["nodes"][k].get("had_label") and k not in linked]:
        if not cells[truth["nodes"][k]["id"]]["value"]:
            del truth["nodes"][k]           # unlabelled, unconnected icon (legend sample, decoration)
    write_vsdx(out, master_defs, [{"name": "Page-1", "w": (maxx - minx) * PX, "h": H, "shapes": shapes, "connects": connects}])
    return truth


def score(truth, units, cfg):
    """Compare converter output (list of pipeline Units of one page) with the truth."""
    from visio2graph.extract import extract
    by = {u.s.sid: u for u in units}
    r = {"nodes": len(truth["nodes"]), "nodes_found": 0, "names": 0, "names_ok": 0, "links": 0, "links_ok": 0,
         "links_extra": 0, "end_labels": 0, "end_labels_ok": 0, "wrong": []}
    for sid, n in truth["nodes"].items():
        u = by.get(sid)
        if u is not None and u.role == "node":
            r["nodes_found"] += 1
        if n["label"]:
            r["names"] += 1
            want = extract(n["label"], cfg)
            want_name = want.hostname or (want.residual[0] if want.residual else "")
            if u is not None and want_name and u.name == want_name:
                r["names_ok"] += 1
            elif want_name:
                r["wrong"].append(f"name of #{sid}: want {want_name!r}, got {u.name if u else None!r}")
            else:
                r["names"] -= 1
    # Links are compared per device pair: two lines drawn exactly on top of each other between the
    # same two devices cannot be told apart, so any of them may carry a given pair of port labels.
    pool = [u for u in units if u.role in ("edge", "bus") and u.ends and all(i["unit"] is not None for i in u.ends.values())]
    used = set()

    def hits(l, u, flip):
        ok = tot = 0
        miss = []
        for side in ("a", "b"):
            got = u.ends[("b" if side == "a" else "a") if flip else side]["ex"]
            want = extract(l[f"{side}_label"], cfg)
            for kind in ("interfaces", "ips", "partial_ips"):
                for val in want.get(kind):
                    tot += 1
                    have = got.get(kind) + (got.get("ips") if kind == "partial_ips" else [])
                    if val in have or (kind == "partial_ips" and any(h.endswith(val) for h in have)):
                        ok += 1
                    else:
                        miss.append(f"link #{l['sid']} end {side}: {val!r} missing")
        return ok, tot, miss

    for l in truth["links"]:
        if not l["a"] or not l["b"]:
            continue
        r["links"] += 1
        best = None
        for u in pool:
            if u.key in used:
                continue
            ea, eb = u.ends["a"]["unit"].s.sid, u.ends["b"]["unit"].s.sid
            for flip in ((False,) if (ea, eb) == (l["a"], l["b"]) else ()) + ((True,) if (eb, ea) == (l["a"], l["b"]) else ()):
                ok, tot, miss = hits(l, u, flip)
                if best is None or ok > best[0]:
                    best = (ok, tot, miss, u)
        if best is None:
            ok, tot, _ = hits(l, pool[0], False) if pool else (0, 0, [])
            r["end_labels"] += tot
            r["wrong"].append(f"link #{l['sid']} ({l['a']}-{l['b']}) not found (glued {l['glued']})")
            continue
        used.add(best[3].key)
        r["links_ok"] += 1
        r["end_labels"] += best[1]
        r["end_labels_ok"] += best[0]
        r["wrong"] += best[2]
    r["links_extra"] = sum(1 for u in pool if u.role == "edge" and u.key not in used)
    return r


if __name__ == "__main__":
    t = convert(sys.argv[1], sys.argv[2])
    print(json.dumps({k: (len(v) if isinstance(v, (list, dict)) else v) for k, v in t.items()}))
