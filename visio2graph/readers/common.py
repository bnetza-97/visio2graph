"""Format-neutral intermediate tree + resolution of master inheritance and
group transforms. Both the VSDX and VDX readers produce INode trees."""
from __future__ import annotations
import math
import re
import colorsys
from ..model import Shape, Page, Document, Connect


class INode:
    __slots__ = ("id", "attrs", "cells", "sections", "text", "children", "image", "runs")

    def __init__(self, id, attrs=None):
        self.id = id
        self.attrs = attrs or {}
        self.cells = {}      # name -> (value, formula)
        self.sections = {}   # key -> {rowkey -> {cell: value, '_T': rowtype}}
        self.text = None
        self.children = []
        self.image = ""
        self.runs = None     # [(character-format row index, text)] when the text has several formats


class MasterDef:
    def __init__(self, mid, name):
        self.id, self.name = mid, name
        self.roots = []
        self.by_id = {}

    def index(self):
        def walk(n):
            self.by_id[n.id] = n
            for c in n.children:
                walk(c)
        for r in self.roots:
            walk(r)


def local(tag):
    return tag.rsplit("}", 1)[-1]


def fnum(v, default=0.0):
    """A number from the file. Damaged or absurd values (NaN, infinite, beyond any page) count as missing."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return x if x == x and abs(x) < 1e5 else default


# ---- affine helpers: (a, b, c, d, e, f): x' = a x + c y + e ; y' = b x + d y + f
IDENT = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mmul(m, n):
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + c * B, b * A + d * B, a * C + c * D, b * C + d * D,
            a * E + c * F + e, b * E + d * F + f)


def mapply(m, p):
    a, b, c, d, e, f = m
    return (a * p[0] + c * p[1] + e, b * p[0] + d * p[1] + f)


_INDEXED = ["#000000", "#ffffff", "#ff0000", "#00ff00", "#0000ff", "#ffff00",
            "#ff00ff", "#00ffff", "#800000", "#008000", "#000080", "#808000",
            "#800080", "#008080", "#c0c0c0", "#e6e6e6", "#cdcdcd", "#b3b3b3",
            "#9a9a9a", "#808080", "#666666", "#4d4d4d", "#333333", "#1a1a1a"]


def norm_color(v, formula=None):
    for cand in (v, formula):
        if not cand:
            continue
        cand = str(cand).strip()
        if re.fullmatch(r"#[0-9a-fA-F]{6}", cand):
            return cand.lower()
        m = re.search(r"RGB\((\d+),\s*(\d+),\s*(\d+)\)", cand)
        if m:
            return "#%02x%02x%02x" % tuple(min(255, int(g)) for g in m.groups())
        if re.fullmatch(r"\d{1,2}", cand) and int(cand) < len(_INDEXED):
            return _INDEXED[int(cand)]
    return ""


def color_name(hexv):
    """Coarse colour family so rules don't depend on exact RGB values."""
    if not hexv:
        return ""
    r, g, b = (int(hexv[i:i + 2], 16) / 255 for i in (1, 3, 5))
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if s < 0.12:
        return "white" if v > 0.92 else "black" if v < 0.2 else "grey"
    h *= 360
    for limit, name in ((15, "red"), (45, "orange"), (70, "yellow"), (165, "green"),
                        (200, "cyan"), (260, "blue"), (300, "purple"), (345, "pink")):
        if h < limit:
            return name
    return "red"


class Res:
    """Resolved view of a shape: own values first, then the master's."""

    def __init__(self, node, mnode):
        self.n, self.m = node, mnode

    def raw(self, name):
        c = self.n.cells.get(name)
        if (c is None or c[0] is None) and self.m is not None:
            c2 = self.m.cells.get(name)
            if c2 is not None:
                return c2
        return c or (None, None)

    def val(self, name):
        return self.raw(name)[0]

    def num(self, name, default=0.0):
        return fnum(self.val(name), default)

    def own_num(self, name):
        c = self.n.cells.get(name)
        return None if c is None or c[0] is None else fnum(c[0], None)

    def has(self, name):
        return self.val(name) is not None

    def section(self, key):
        out = {}
        if self.m is not None:
            for rk, row in self.m.sections.get(key, {}).items():
                out[rk] = dict(row)
        for rk, row in self.n.sections.get(key, {}).items():
            if row.get("_del"):
                out.pop(rk, None)
                continue
            merged = out.get(rk, {})
            merged.update({k: v for k, v in row.items() if v is not None})    # local value wins, even if empty
            out[rk] = merged
        return out

    def section_keys(self, prefix):
        keys = set(k for k in self.n.sections if k.startswith(prefix))
        if self.m is not None:
            keys |= set(k for k in self.m.sections if k.startswith(prefix))
        return sorted(keys, key=lambda k: fnum(k.split(":")[-1], 0))

    @property
    def text(self):
        if self.n.text is not None:
            return self.n.text
        return self.m.text if self.m is not None and self.m.text else ""

    @property
    def runs(self):
        if self.n.text is not None:
            return self.n.runs or [("0", self.n.text)]
        if self.m is not None and self.m.text:
            return self.m.runs or [("0", self.m.text)]
        return []

    @property
    def image(self):
        return self.n.image or (self.m.image if self.m is not None else "")


def _row_order(rows):
    return sorted((rk for rk in rows if rk != "_"), key=lambda k: fnum(rows[k].get("_IX", k), 0))


_INVISIBLE = re.compile("[\u200b-\u200d\u2060\ufeff\u00ad]")     # zero-width characters, soft hyphen: pasted along, never seen


def _route_from_parts(s, parts):
    """A connector that is a group (a line with a symbol in its middle) draws its route with its parts. The end cells of
    the group itself can be stale when an end is not glued, so the two outermost ends of the drawn lines count."""
    lines = [list(p.path) for p in parts if (p.is_1d or p.open_path) and len(p.path) >= 2]
    if not lines or len(parts) > 12:
        return
    ends = [q for ln in lines for q in (ln[0], ln[-1])]
    a, b = max(((p, q) for p in ends for q in ends), key=lambda pq: math.dist(*pq))
    span = math.dist(a, b)
    if span < 0.5 * math.dist(s.begin, s.end) or span <= 0:
        return
    if math.dist(a, s.begin) + math.dist(b, s.end) > math.dist(b, s.begin) + math.dist(a, s.end):
        a, b = b, a
    path, cur = [a], a
    while lines and math.dist(cur, b) > 1e-6:           # string the pieces together, bridging the symbol in the middle
        ln = min(lines, key=lambda l: min(math.dist(cur, l[0]), math.dist(cur, l[-1])))
        if min(math.dist(cur, ln[0]), math.dist(cur, ln[-1])) > 0.3 * span:
            break
        lines.remove(ln)
        if math.dist(cur, ln[-1]) < math.dist(cur, ln[0]):
            ln = ln[::-1]
        if math.dist(ln[-1], b) > math.dist(cur, b) + 0.3 * span:
            continue
        path += [q for q in ln if math.dist(q, path[-1]) > 1e-6]
        cur = path[-1]
    if math.dist(cur, b) > 1e-6:
        path = [a, b]
    s.path = path
    s.begin, s.end = a, b
    xs, ys = [q[0] for q in path], [q[1] for q in path]
    s.bbox = (min(xs), min(ys), max(xs), max(ys))


def build_page(index, name, width, height, roots, connects, masters, layers=None,
               background=False, back_page="", hidden_layers=None):
    page = Page(index=index, name=name, width=width, height=height, layers=layers or [],
                background=background, back_page=back_page)
    hidden_ix = set(hidden_layers or [])
    page.hidden_layers = [page.layers[i] for i in sorted(hidden_ix) if i < len(page.layers)]
    counter = [0]

    def walk(node, parent_sid, parent_mat, mctx):
        # --- find the master node this shape inherits from
        mnode = None
        mname = ""
        mid = node.attrs.get("Master")
        if mid is not None and mid in masters:
            mdef = masters[mid]
            mctx = mdef
            mnode = mdef.roots[0] if mdef.roots else None
            mname = mdef.name
        elif node.attrs.get("MasterShape") is not None and mctx is not None:
            mnode = mctx.by_id.get(node.attrs["MasterShape"])
        r = Res(node, mnode)
        w, h = r.num("Width"), r.num("Height")
        pinx, piny = r.num("PinX"), r.num("PinY")
        lx, ly = r.num("LocPinX", w / 2), r.num("LocPinY", h / 2)
        ang = r.num("Angle")
        sx = -1.0 if r.val("FlipX") in ("1", "true") else 1.0
        sy = -1.0 if r.val("FlipY") in ("1", "true") else 1.0
        ca, sa = math.cos(ang), math.sin(ang)
        m = mmul((1, 0, 0, 1, pinx, piny),
                 mmul((ca, sa, -sa, ca, 0, 0), mmul((sx, 0, 0, sy, 0, 0), (1, 0, 0, 1, -lx, -ly))))
        mat = mmul(parent_mat, m)
        corners = [mapply(mat, p) for p in ((0, 0), (w, 0), (w, h), (0, h))]
        xs, ys = [p[0] for p in corners], [p[1] for p in corners]

        s = Shape(sid=node.id, parent=parent_sid)
        s.kind = node.attrs.get("Type") or (mnode.attrs.get("Type") if mnode is not None else None) or "Shape"
        s.master = mname
        s.name = node.attrs.get("NameU") or node.attrs.get("Name") or ""
        s.text = re.sub(r"[ \t ]+", " ", _INVISIBLE.sub("", r.text).replace(" ", "\n").replace("\r", "\n")).strip()
        s.angle = ang
        counter[0] += 1
        s.z = counter[0]

        # --- 1-D shapes (lines / connectors)
        bx, by, ex, ey = (r.own_num(k) for k in ("BeginX", "BeginY", "EndX", "EndY"))
        if None not in (bx, by, ex, ey):
            s.is_1d = True
            s.begin, s.end = mapply(parent_mat, (bx, by)), mapply(parent_mat, (ex, ey))

        # --- geometry
        sections, all_nofill, tips = [], True, []
        for key in r.section_keys("Geometry"):
            rows = r.section(key)
            pts = []
            for rk in _row_order(rows):
                row = rows[rk]
                t = row.get("_T", "")
                if "X" not in row or "Y" not in row or t in ("Ellipse", "InfiniteLine"):
                    continue
                x, y = fnum(row["X"]), fnum(row["Y"])
                if t.startswith("Rel"):
                    x, y = x * w, y * h
                pts.append(mapply(mat, (x, y)))
            if rows.get("_", {}).get("NoFill") not in ("1", "true"):
                all_nofill = False
            if len(pts) >= 2:
                sections.append(pts)
                flags = rows.get("_", {})
                if flags.get("NoFill") in ("1", "true") and flags.get("NoShow") not in ("1", "true"):
                    tips += [pts[0], pts[-1]] if math.dist(pts[0], pts[-1]) > 1e-6 else []
        if s.is_1d:
            path = sections[0] if sections else [s.begin, s.end]
            d0 = math.dist(path[0], s.begin) + math.dist(path[-1], s.end)
            d1 = math.dist(path[-1], s.begin) + math.dist(path[0], s.end)
            if d1 < d0:
                path = path[::-1]
            if d0 > 0.5 * max(1e-6, math.dist(s.begin, s.end)) and d1 > 0.5 * max(1e-6, math.dist(s.begin, s.end)):
                path = [s.begin, s.end]      # geometry unusable, trust the endpoints
            s.path = path
            xs += [p[0] for p in path]
            ys += [p[1] for p in path]
        elif sections and all_nofill and not node.children:
            s.open_path = True
            s.path = max(sections, key=len)
        s.bbox = (min(xs), min(ys), max(xs), max(ys))
        if not s.is_1d:
            b, m = s.bbox, 0.02
            s.tips = [p for p in tips if not (b[0] - m <= p[0] <= b[2] + m and b[1] - m <= p[1] <= b[3] + m)]
        if not s.is_1d and w > 0 and h > 0 and max(w, h) / min(w, h) >= 2.5:
            # long axis of an elongated shape: where a block arrow used as a link starts and ends
            s.axis = [mapply(mat, (0, h / 2)), mapply(mat, (w, h / 2))] if w > h else [mapply(mat, (w / 2, 0)), mapply(mat, (w / 2, h))]

        # --- text formatting: colour per line (several runs in one text block may differ)
        chars = r.section("Character")
        def char_color(ix):
            row = chars.get(str(ix)) or chars.get("0") or {}
            c = norm_color(row.get("Color"))
            return "" if c in ("#000000",) else c
        first = chars.get("0") or (chars[sorted(chars)[0]] if chars else {})
        s.text_size = round(fnum(first.get("Size")) * 72, 1) if first.get("Size") else 0.0
        if s.text:
            colored = []                         # (character, colour) for the raw text
            for ix, piece in r.runs:
                col = char_color(ix)
                colored += [(ch, col) for ch in _INVISIBLE.sub("", piece).replace("\u2028", "\n").replace("\r", "\n")]
            raw_lines, cur = [], []
            for ch, col in colored:
                if ch == "\n":
                    raw_lines.append(cur)
                    cur = []
                else:
                    cur.append((ch, col))
            raw_lines.append(cur)
            while raw_lines and not "".join(c for c, _ in raw_lines[0]).strip():
                raw_lines.pop(0)
            while raw_lines and not "".join(c for c, _ in raw_lines[-1]).strip():
                raw_lines.pop()
            s.line_colors = [next((col for ch, col in ln if not ch.isspace()), "") for ln in raw_lines]
            n_lines = len(s.text.split("\n"))
            s.line_colors = (s.line_colors + [""] * n_lines)[:n_lines]
            s.text_color = next((c for c in s.line_colors if c), "")
        # --- outline kind (reference bubbles are circles)
        kinds = set()
        for key in r.section_keys("Geometry"):
            for rk, row in r.section(key).items():
                if rk != "_" and row.get("_T"):
                    kinds.add(row["_T"])
        if "Ellipse" in kinds or (kinds and kinds <= {"MoveTo", "RelMoveTo", "EllipticalArcTo", "RelEllipticalArcTo", "ArcTo"}
                                  and kinds & {"EllipticalArcTo", "RelEllipticalArcTo", "ArcTo"}):
            s.geom = "ellipse"
        elif kinds and kinds <= {"MoveTo", "LineTo", "RelMoveTo", "RelLineTo"} and not s.is_1d:
            s.geom = "rect"
        # --- style
        s.fill = norm_color(*r.raw("FillForegnd"))
        s.line_color = norm_color(*r.raw("LineColor"))
        s.line_pattern = int(r.num("LinePattern", 1))
        s.line_weight = r.num("LineWeight")
        s.begin_arrow, s.end_arrow = int(r.num("BeginArrow")), int(r.num("EndArrow"))
        s.no_fill = int(r.num("FillPattern", 1)) == 0
        s.no_line = s.line_pattern == 0

        # --- data
        for rk, row in r.section("Property").items():
            if rk == "_":
                continue
            val = row.get("Value")
            if val not in (None, ""):
                s.props[(row.get("Label") or rk).strip()] = str(val).strip()
        for rk, row in r.section("User").items():
            if rk != "_" and row.get("Value") not in (None, ""):
                s.user[rk] = str(row["Value"])
        st = s.user.get("msvStructureType", "").strip('"').lower()
        if st in ("container", "list", "callout"):
            s.structure = st
        rel = r.raw("Relationships")[1] or ""
        for mm in re.finditer(r"DEPENDSON\((\d+),([^)]*)\)", rel):
            if mm.group(1) in ("1", "2"):
                s.rel_members += re.findall(r"Sheet\.(\d+)!", mm.group(2))
            elif mm.group(1) == "6":          # "shape associated with this callout"
                s.rel_target = (re.findall(r"Sheet\.(\d+)!", mm.group(2)) or [""])[0]
        lm = r.val("LayerMember")
        if lm:
            mine = []
            for ix in re.split(r"[;,]", lm):
                ix = ix.strip()
                if ix.isdigit() and int(ix) < len(page.layers):
                    s.layers.append(page.layers[int(ix)])
                    mine.append(int(ix))
            s.hidden = bool(mine) and all(i in hidden_ix for i in mine)
        for rk, row in r.section("Hyperlink").items():
            if rk != "_" and (row.get("Address") or row.get("SubAddress")):
                s.links.append(row.get("Address") or row.get("SubAddress"))
        s.image = r.image

        page.shapes[s.sid] = s
        kids = node.children
        if not kids and mnode is not None and mnode.children:
            kids = []      # instance omitted its sub-shapes: take them from the master
            for mc in mnode.children:
                clone = INode(f"{node.id}m{mc.id}", {"MasterShape": mc.id})
                kids.append(clone)
        for c in kids:
            s.children.append(c.id)
            walk(c, s.sid, mat, mctx)
        if not (kids or s.is_1d or s.text or s.image or s.props or s.structure or s.master or s.kind not in ("Shape", "Group")
                or r.section_keys("Geometry") or s.sid in glued):
            s.hidden = True                 # an emptied group: it still exists in the file, but Visio draws nothing
        if s.is_1d and kids and not r.section_keys("Geometry"):
            _route_from_parts(s, [page.shapes[c.id] for c in kids if c.id in page.shapes])

    glued = {str(c[2]) for c in connects}
    for root in roots:
        page.roots.append(root.id)
        walk(root, None, IDENT, None)
    page.connects = [Connect(*c) for c in connects]
    return page
