"""Degraded reader for LibreOffice flat ODG (.fodg), used only as the cross-platform
fallback for binary .vsd files. Geometry, text, colours and embedded pictures
survive the LibreOffice import; stencil names, Shape Data and glue do not."""
from __future__ import annotations
import hashlib
import math
import os
import re
import xml.etree.ElementTree as ET
from ..model import Document, Page, Shape
from .common import _INVISIBLE, local, norm_color

_UNITS = {"cm": 1 / 2.54, "mm": 1 / 25.4, "in": 1.0, "pt": 1 / 72, "pc": 1 / 6, "px": 1 / 96}
_GEOM = {"rect", "polygon", "ellipse", "circle", "path", "custom-shape", "polyline", "line", "connector",
         "regular-polygon", "measure"}


def _len(v, default=0.0):
    m = re.fullmatch(r"\s*(-?[\d.]+(?:e-?\d+)?)\s*([a-z]*)\s*", v or "")
    if not m:
        return default
    return float(m.group(1)) * _UNITS.get(m.group(2) or "in", 1.0)


def _attr(el, name):
    for k, v in el.attrib.items():
        if local(k) == name:
            return v
    return None


def _text(el):
    paras = []
    for p in el.iter():
        if local(p.tag) == "p":
            t = _INVISIBLE.sub("", "".join(p.itertext())).strip()
            if t:
                paras.append(t)
    return "\n".join(paras)


def _path_points(d):
    """End points of each segment of an SVG path (absolute commands)."""
    pts, cur = [], (0.0, 0.0)
    closed = False
    for cmd, args in re.findall(r"([MLHVCSQTAZmlhvcsqtaz])([^MLHVCSQTAZmlhvcsqtaz]*)", d or ""):
        n = [float(x) for x in re.findall(r"-?\d*\.?\d+(?:e-?\d+)?", args)]
        rel = cmd.islower()
        c = cmd.upper()
        step = {"M": 2, "L": 2, "T": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "A": 7}.get(c)
        if c == "Z":
            closed = True
            continue
        for i in range(0, len(n) - step + 1, step) if step else []:
            seg = n[i:i + step]
            if c == "H":
                p = (seg[0] + (cur[0] if rel else 0), cur[1])
            elif c == "V":
                p = (cur[0], seg[0] + (cur[1] if rel else 0))
            else:
                p = (seg[-2] + (cur[0] if rel else 0), seg[-1] + (cur[1] if rel else 0))
            pts.append(p)
            cur = p
    return pts, closed


def regroup_symbols(page, limit=0.2, least=4):
    """LibreOffice dissolves the groups of a .vsd file: one PC symbol arrives as twenty loose strokes and faces. They
    still follow each other in drawing order and lie on top of each other, so overlapping text-less pieces between two
    texts are put together again as long as the result stays symbol-sized."""
    top = limit * max(page.width, page.height)
    member = {}                             # root sid -> sid of the group it went into

    def has_text(s):
        return bool(s.text) or any(has_text(page.shapes[c]) for c in s.children)

    def within(a, b, m):
        return a[0] >= b[0] - m and a[1] >= b[1] - m and a[2] <= b[2] + m and a[3] <= b[3] + m

    def merge(run):
        faces = sorted((sid for sid in run if not page.shapes[sid].is_1d), key=lambda i: page.shapes[i].bbox[0])
        up = {sid: sid for sid in faces}

        def find(x):
            while up[x] != x:
                up[x] = up[up[x]]
                x = up[x]
            return x
        active = []
        for sid in faces:                   # sweep from left to right: only pieces that still reach this far can overlap
            b = page.shapes[sid].bbox
            active = [o for o in active if page.shapes[o].bbox[2] > b[0]]
            for o in active:
                q = page.shapes[o].bbox
                ow, oh = min(q[2], b[2]) - b[0], min(q[3], b[3]) - max(q[1], b[1])
                small = min((b[2] - b[0]) * (b[3] - b[1]), (q[2] - q[0]) * (q[3] - q[1]))
                if ow > 0 and oh > 0 and ow * oh >= 0.1 * small:
                    up[find(o)] = find(sid)
            active.append(sid)
        groups = {}
        for sid in faces:
            groups.setdefault(find(sid), []).append(sid)
        strokes = [sid for sid in run if page.shapes[sid].is_1d]
        for sids in groups.values():
            bs = [page.shapes[i].bbox for i in sids]
            box = (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))
            dim = max(box[2] - box[0], box[3] - box[1])
            sids += [i for i in strokes if i not in member and within(page.shapes[i].bbox, box, 0.03 * dim)]
            if len(sids) < least or dim > top:
                continue
            sids.sort(key=lambda i: page.shapes[i].z)
            g = Shape(sid=f"g{sids[0]}", parent=None)
            g.kind, g.bbox, g.children, g.z = "Group", box, sids, page.shapes[sids[0]].z
            page.shapes[g.sid] = g
            for i in sids:
                page.shapes[i].parent = member[i] = g.sid

    run = []
    for sid in page.roots:
        s = page.shapes[sid]
        if s.hidden:
            continue
        if has_text(s) or s.image:
            merge(run)
            run = []
        elif not (s.begin_arrow or s.end_arrow) and max(s.bbox[2] - s.bbox[0], s.bbox[3] - s.bbox[1]) <= top:
            run.append(sid)
    merge(run)
    page.roots = list(dict.fromkeys(member.get(sid, sid) for sid in page.roots))


def read_fodg(path):
    doc = Document(path=path, name=os.path.basename(path), fmt="fodg")
    root = ET.parse(path).getroot()
    styles, layouts, master_layout = {}, {}, {}
    for el in root.iter():
        t = local(el.tag)
        if t == "style" and _attr(el, "family") == "graphic":
            props = {}
            parent = _attr(el, "parent-style-name")
            for ch in el:
                if local(ch.tag) == "graphic-properties":
                    props = {local(k): v for k, v in ch.attrib.items()}
            styles[_attr(el, "name")] = (parent, props)
        elif t == "page-layout":
            for ch in el:
                if local(ch.tag) == "page-layout-properties":
                    layouts[_attr(el, "name")] = (_len(_attr(ch, "page-width"), 11), _len(_attr(ch, "page-height"), 8.5))
        elif t == "master-page":
            master_layout[_attr(el, "name")] = _attr(el, "page-layout-name")

    def style(name, key, depth=0):
        while name in styles and depth < 10:
            parent, props = styles[name]
            if key in props:
                return props[key]
            name, depth = parent, depth + 1
        return None

    pages = [el for el in root.iter() if local(el.tag) == "page"]
    for idx, pel in enumerate(pages, 1):
        pw, ph = layouts.get(master_layout.get(_attr(pel, "master-page-name")), (11.0, 8.5))
        page = Page(index=idx, name=_attr(pel, "name") or f"page{idx}", width=pw, height=ph)
        counter = [0]

        def P(x, y):
            return (x, ph - y)

        def new(parent):
            counter[0] += 1
            s = Shape(sid=str(counter[0]), parent=parent)
            s.z = counter[0]
            page.shapes[s.sid] = s
            return s

        def apply_style(s, el):
            sn = _attr(el, "style-name")
            s.no_fill = style(sn, "fill") in ("none", None)
            s.fill = "" if s.no_fill else norm_color(style(sn, "fill-color"))
            s.no_line = style(sn, "stroke") == "none"
            s.line_color = norm_color(style(sn, "stroke-color"))
            s.line_pattern = 0 if s.no_line else 2 if style(sn, "stroke") == "dash" else 1
            s.line_weight = _len(style(sn, "stroke-width"))
            s.begin_arrow = 1 if style(sn, "marker-start") else 0
            s.end_arrow = 1 if style(sn, "marker-end") else 0

        def prim(el, s):
            """Fill geometry of one primitive element into shape s."""
            t = local(el.tag)
            apply_style(s, el)
            if t in ("line", "connector", "measure"):
                x1, y1, x2, y2 = (_len(_attr(el, k)) for k in ("x1", "y1", "x2", "y2"))
                s.is_1d, s.begin, s.end = True, P(x1, y1), P(x2, y2)
                pts = [s.begin, s.end]
                d = _attr(el, "d")
                if t == "connector" and d:
                    vb = [float(v) for v in (_attr(el, "viewBox") or "0 0 1 1").split()]
                    raw, _ = _path_points(d)
                    if len(raw) >= 2:       # connector paths are in 1/100 mm page units
                        pts = [P(px / 2540.0, py / 2540.0) for px, py in raw]
                        if math.dist(pts[0], s.begin) > math.dist(pts[-1], s.begin):
                            pts = pts[::-1]
                        if math.dist(pts[0], s.begin) > 0.2 or math.dist(pts[-1], s.end) > 0.2:
                            pts = [s.begin, s.end]
                s.path = pts
            else:
                x, y = _len(_attr(el, "x")), _len(_attr(el, "y"))
                w, h = _len(_attr(el, "width")), _len(_attr(el, "height"))
                tr = _attr(el, "transform")
                corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
                if tr:      # rotate(a) translate(x y) ..., applied left to right
                    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", tr):
                        a = args.replace(",", " ").split()
                        if name == "rotate":
                            ang = -float(a[0])
                            corners = [(cx * math.cos(ang) - cy * math.sin(ang), cx * math.sin(ang) + cy * math.cos(ang))
                                       for cx, cy in corners]
                            s.angle = float(a[0])
                        elif name == "translate":
                            tx, ty = _len(a[0]), _len(a[1]) if len(a) > 1 else 0.0
                            corners = [(cx + tx, cy + ty) for cx, cy in corners]
                pts = [P(*c) for c in corners]
                raw, closed = [], True
                vb = [float(v) for v in (_attr(el, "viewBox") or "").split()]
                if t in ("polyline", "polygon") and _attr(el, "points"):
                    raw = [tuple(float(v) for v in p.split(",")) for p in _attr(el, "points").split()]
                    closed = t == "polygon"
                elif t == "path":
                    raw, closed = _path_points(_attr(el, "d"))
                if raw and len(vb) == 4 and vb[2] and vb[3] and not tr:
                    scaled = [P(x + (px - vb[0]) / vb[2] * w, y + (py - vb[1]) / vb[3] * h) for px, py in raw]
                    if not closed and len(scaled) >= 2:
                        if s.no_fill:
                            s.is_1d, s.begin, s.end = True, scaled[0], scaled[-1]
                        else:
                            s.open_path = True
                        s.path = scaled
                xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                s.bbox = (min(xs), min(ys), max(xs), max(ys))
            if s.is_1d:
                xs, ys = [p[0] for p in s.path], [p[1] for p in s.path]
                s.bbox = (min(xs), min(ys), max(xs), max(ys))

        def frame_kind(el):
            for ch in el:
                if local(ch.tag) == "image":
                    data = "".join(ch.itertext()).strip() or (_attr(ch, "href") or "")
                    return "image", hashlib.sha1(data.encode()).hexdigest()[:12]
            return "text", ""

        def walk(el, parent):
            s = build(el, parent)
            if s is not None and _attr(el, "display") == "none":        # on a layer that is switched to invisible
                s.hidden = True
            return s

        def build(el, parent):
            t = local(el.tag)
            if t == "g":
                kids = [c for c in el if local(c.tag) in _GEOM or local(c.tag) in ("g", "frame")]
                geoms = [c for c in kids if local(c.tag) in _GEOM]
                frames = [c for c in kids if local(c.tag) == "frame"]
                texts = [c for c in frames if frame_kind(c)[0] == "text"]
                images = [c for c in frames if frame_kind(c)[0] == "image"]
                groups = [c for c in kids if local(c.tag) == "g"]
                own_text = "\n".join(x for x in (_text(c) for c in texts) if x)
                if len(geoms) + len(images) + len(groups) == 0:
                    for c in texts:
                        walk(c, parent)
                    return None
                if len(geoms) == 1 and not groups and not images:   # one Visio shape with text
                    s = new(parent)
                    prim(geoms[0], s)
                    s.text = "\n".join(x for x in (_text(geoms[0]), own_text) if x)
                    s.hidden = _attr(geoms[0], "display") == "none"
                    return s
                s = new(parent)
                s.kind = "Group"
                s.text = own_text
                boxes = []
                for c in geoms + images + groups:
                    k = walk(c, s.sid)
                    if k is not None:
                        s.children.append(k.sid)
                        boxes.append(k.bbox)
                s.hidden = bool(s.children) and all(page.shapes[c].hidden for c in s.children)
                if boxes:
                    s.bbox = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                              max(b[2] for b in boxes), max(b[3] for b in boxes))
                return s
            if t == "frame":
                kind, digest = frame_kind(el)
                s = new(parent)
                x, y = _len(_attr(el, "x")), _len(_attr(el, "y"))
                w, h = _len(_attr(el, "width")), _len(_attr(el, "height"))
                (x0, y1), (x1, y0) = P(x, y), P(x + w, y + h)
                s.bbox = (x0, y0, x1, y1)
                if kind == "image":
                    s.kind, s.image = "Foreign", digest
                else:
                    s.text = _text(el)
                    s.no_fill = s.no_line = True
                    s.line_pattern = 0
                    if not s.text:
                        del page.shapes[s.sid]
                        return None
                return s
            if t in _GEOM:
                s = new(parent)
                prim(el, s)
                s.text = _text(el)
                return s
            return None

        for el in pel:
            s = walk(el, None)
            if s is not None:
                page.roots.append(s.sid)
        regroup_symbols(page)
        doc.pages.append(page)
    return doc
