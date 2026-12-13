"""Per-page interpretation: raw shapes -> units with roles, links, labels, names."""
from __future__ import annotations
import heapq
import re
import math
import statistics
from .rules import first_match, _rx
import collections
from .model import Shape
from .extract import extract, Extracted, field_for, convert
from .readers.common import color_name
from . import context as ctxmod
from . import security

NODE_LIKE = ("node", "bus")
ATTACHABLE = ("node", "auto", "bus", "container", "ref")


class Unit:
    """One interpreted object on a page (a top-level shape or an un-exploded group)."""

    def __init__(self, shape, page, doc, members):
        self.s, self.page, self.doc = shape, page, doc
        self.key = f"{doc.name}#{page.index}#{shape.sid}"
        self.sids = [m.sid for m in members]
        self.members = members
        texts = []
        for m in members:
            if m.text and m.text not in texts:
                texts.append(m.text)
        self.text = "\n".join(texts)
        self.line_colors = []                 # one colour per line of self.text
        for m in members:
            if m.text and m.text in texts:
                texts[texts.index(m.text)] = None          # consume: same order as the join above
                n = len(m.text.split("\n"))
                self.line_colors += (list(m.line_colors) + [""] * n)[:n]
        self.text_color = next((c for c in self.line_colors if c), "")
        self.geom = shape.geom or (next((m.geom for m in members[1:] if m.geom), "") if len(members) <= 4 else "")
        self.addrs = []                       # addresses with their port / VLAN / role, completed
        self.lag = None
        self.props = {}
        for m in members:
            for k, v in m.props.items():
                self.props.setdefault(k, v)
        self.image = next((m.image for m in members if m.image), "")
        self.fill = shape.fill or next((m.fill for m in members if m.fill), "")
        self.layers = sorted({l for m in members for l in m.layers})
        self.bbox = shape.bbox
        self.arms = self._arms(members)
        self.role = self.type = self.rule = self.type_rule = ""
        self.conf = self.type_conf = 1.0
        self.feat = {}
        self.glue, self.ctrl, self.glue_in = {}, [], 0
        self.ends = {}          # 'a' / 'b' -> {unit, conf, how, ex}
        self.hub = []           # bus members: (unit, conf, how)
        self.attached = 0       # number of link ends landing on this unit
        self.ex = Extracted()
        self.labels = []        # (label unit, score)
        self.target = None      # for labels
        self.zone = None
        self.name = self.desc = ""
        self.derived = {}       # ip -> network it was completed from
        self.review = []
        self.source = "rule"

    def _arms(self, members):
        """Lines that start in the body of a 2-D shape and reach well out of it: [(root, tip)]. Visio's "Site link" is an
        oval with two such arms, i.e. a link with a label in the middle."""
        s = members[0]
        if s.is_1d or not s.master or len(members) > 12:
            return []
        b, out = s.bbox, []
        size = max(b[2] - b[0], b[3] - b[1])
        for m in members[1:]:
            if m.is_1d and m.begin and m.end:
                da, db = pt_bbox(m.begin, b), pt_bbox(m.end, b)
                if min(da, db) <= 0.1 * size and max(da, db) >= 0.25 * size:
                    out.append((m.begin, m.end) if da <= db else (m.end, m.begin))
        return out

    # geometry helpers
    @property
    def w(self):
        return self.bbox[2] - self.bbox[0]

    @property
    def h(self):
        return self.bbox[3] - self.bbox[1]

    @property
    def area(self):
        return self.w * self.h

    @property
    def c(self):
        return ((self.bbox[0] + self.bbox[2]) / 2, (self.bbox[1] + self.bbox[3]) / 2)

    @property
    def linear(self):
        if self.role == "node":                 # rack equipment is 1-D in Visio, but a device all the same
            return False
        if self.role == "edge" and len(self.arms) == 2:
            return True
        return self.s.is_1d or self.s.open_path or (self.role == "edge" and bool(self.s.axis))

    @property
    def path(self):
        if self.role == "edge" and len(self.arms) == 2:
            (ra, ta), (rb, tb) = self.arms
            return [ta, ra, rb, tb]
        return self.s.path or ([self.s.begin, self.s.end] if self.s.begin else []) or \
            (list(self.s.axis) if self.role == "edge" else [])

    def flag(self, kind, msg, severity="warn"):
        self.review.append({"kind": kind, "message": msg, "severity": severity})

    def display(self):
        # an icon without any text is best described by what its stencil calls it ("Azure Databricks", "Router.12" -> "Router")
        m = re.sub(r"[.\s]\d+$", "", self.s.master or "").strip()
        return self.name or (self.text.split("\n")[0][:40] if self.text else "") or \
            (f"{m} ({self.s.sid})" if m and self.role == "node" else f"{self.type or self.role}-{self.s.sid}")


# ------------------------------------------------------------------ geometry
def pt_bbox(p, b):
    dx = max(b[0] - p[0], 0, p[0] - b[2])
    dy = max(b[1] - p[1], 0, p[1] - b[3])
    return math.hypot(dx, dy)


def bbox_gap(a, b):
    dx = max(a[0] - b[2], b[0] - a[2], 0)
    dy = max(a[1] - b[3], b[1] - a[3], 0)
    return dx, dy


def inside(p, b, margin=0.0):
    return b[0] - margin <= p[0] <= b[2] + margin and b[1] - margin <= p[1] <= b[3] + margin


def _path_hits_box(path, b):
    """True if the polyline passes through the box (not merely ends at its edge)."""
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    hw, hh = (b[2] - b[0]) / 2 * 0.6, (b[3] - b[1]) / 2 * 0.6      # the inner part of the symbol
    for i in range(len(path) - 1):
        (x1, y1), (x2, y2) = path[i], path[i + 1]
        for k in range(9):                                         # sample along the segment
            x, y = x1 + (x2 - x1) * k / 8, y1 + (y2 - y1) * k / 8
            if abs(x - cx) <= hw and abs(y - cy) <= hh:
                return True
        # exact test for long segments: closest point of the segment to the centre
        L2 = (x2 - x1) ** 2 + (y2 - y1) ** 2
        t = 0 if L2 == 0 else max(0, min(1, ((cx - x1) * (x2 - x1) + (cy - y1) * (y2 - y1)) / L2))
        if abs(x1 + t * (x2 - x1) - cx) <= hw and abs(y1 + t * (y2 - y1) - cy) <= hh:
            return True
    return False


def _seg_pt(p, a, b):
    L2 = (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / L2))
    return math.dist(p, (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))


def rect_polyline(b, path):
    """Shortest distance between a box and a polyline (0 if the line touches or crosses the box)."""
    corners = [(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3])]
    best = 1e9
    for i in range(len(path) - 1):
        p, q = path[i], path[i + 1]
        if inside(p, b) or inside(q, b):
            return 0.0
        # does the segment cross the box? (Liang-Barsky clip)
        t0, t1, dx, dy, hit = 0.0, 1.0, q[0] - p[0], q[1] - p[1], True
        for pp, qq in ((-dx, p[0] - b[0]), (dx, b[2] - p[0]), (-dy, p[1] - b[1]), (dy, b[3] - p[1])):
            if pp == 0:
                if qq < 0:
                    hit = False
                    break
            else:
                r = qq / pp
                if pp < 0:
                    t0 = max(t0, r)
                else:
                    t1 = min(t1, r)
                if t0 > t1:
                    hit = False
                    break
        if hit:
            return 0.0
        best = min(best, min(_seg_pt(c, p, q) for c in corners), pt_bbox(p, b), pt_bbox(q, b))
    return best


def pt_polyline(p, path):
    """(distance, t) where t in 0..1 is the position along the line."""
    if len(path) < 2:
        return (math.dist(p, path[0]) if path else 1e9), 0.0
    total = sum(math.dist(path[i], path[i + 1]) for i in range(len(path) - 1)) or 1e-9
    best, best_t, run = 1e9, 0.0, 0.0
    for i in range(len(path) - 1):
        (x1, y1), (x2, y2) = path[i], path[i + 1]
        seg = math.dist(path[i], path[i + 1])
        u = 0.0 if seg == 0 else max(0.0, min(1.0, ((p[0] - x1) * (x2 - x1) + (p[1] - y1) * (y2 - y1)) / seg ** 2))
        d = math.dist(p, (x1 + u * (x2 - x1), y1 + u * (y2 - y1)))
        if d < best:
            best, best_t = d, (run + u * seg) / total
        run += seg
    return best, best_t


class Grid:
    """Uniform spatial hash so huge pages do not need all-pairs distance checks."""

    def __init__(self, cell):
        self.cell = max(cell, 1e-3)
        self.cells = {}

    def _range(self, b):
        c = self.cell
        x0, y0, x1, y1 = int(b[0] // c), int(b[1] // c), int(b[2] // c), int(b[3] // c)
        if (x1 - x0 + 1) * (y1 - y0 + 1) > 20000:      # absurdly large object: keep it in one overflow bucket
            return None
        return x0, y0, x1, y1

    def add(self, obj, bbox):
        r = self._range(bbox)
        if r is None:
            self.cells.setdefault(None, []).append(obj)
            return
        for i in range(r[0], r[2] + 1):
            for j in range(r[1], r[3] + 1):
                self.cells.setdefault((i, j), []).append(obj)

    def add_path(self, obj, path):
        for i in range(len(path) - 1):
            (x1, y1), (x2, y2) = path[i], path[i + 1]
            n = max(1, int(max(abs(x2 - x1), abs(y2 - y1)) / self.cell) + 1)
            for k in range(n + 1):          # walk along the segment instead of filling its bounding box
                x, y = x1 + (x2 - x1) * k / n, y1 + (y2 - y1) * k / n
                self.cells.setdefault((int(x // self.cell), int(y // self.cell)), []).append(obj)

    def near(self, bbox, radius):
        b = (bbox[0] - radius - self.cell, bbox[1] - radius - self.cell, bbox[2] + radius + self.cell, bbox[3] + radius + self.cell)
        out, seen = [], set()
        r = self._range(b)
        buckets = [self.cells.get(None, [])]
        if r is None:
            buckets += list(self.cells.values())
        else:
            buckets += [self.cells.get((i, j), ()) for i in range(r[0], r[2] + 1) for j in range(r[1], r[3] + 1)]
        for bucket in buckets:
            for o in bucket:
                if id(o) not in seen:
                    seen.add(id(o))
                    out.append(o)
        return out


# ------------------------------------------------------------------ stages
def _descendants(page, s):
    out = []
    for cid in s.children:
        c = page.shapes.get(cid)
        if c is not None:
            out.append(c)
            out += _descendants(page, c)
    return out


def select_units(doc, page, cfg, overrides):
    g = cfg["grouping"]
    page_area = max(page.width * page.height, 1e-6)
    icon_dim = g.get("icon_size_ratio", 0.2) * max(page.width, page.height)
    units = []

    def is_icon(s, desc):
        """A symbol drawn from loose lines and areas (converted .vsd files, pasted vector graphics): small, no stencil
        inside, at most one text. The little lines in it are strokes of the picture, not connectors."""
        if any(d.master or d.begin_arrow or d.end_arrow for d in desc) or max(s.width, s.height) > icon_dim:
            return False
        return len(desc) >= 4 and sum(1 for d in desc if d.text) + bool(s.text) <= 1 \
            and not any(c.from_sid in ids or c.to_sid in ids for ids in [{d.sid for d in desc if d.is_1d}] for c in page.connects)

    def collect(sid):
        s = page.shapes[sid]
        desc = _descendants(page, s)
        ov = overrides.get(f"{doc.name}#{page.index}#{sid}", {})
        explode = False
        if s.children and not s.master and not is_icon(s, desc):
            explode = (g.get("explode_if_contains_1d") and any(d.is_1d for d in desc)) \
                or (g.get("explode_if_contains_masters") and any(d.master for d in desc)) \
                or (s.width * s.height / page_area > g.get("explode_area_ratio", 1))
        if "explode" in ov:
            explode = bool(ov["explode"]) and bool(s.children)
        if explode:
            if s.text:
                units.append(Unit(s, page, doc, [s]))
            for cid in s.children:
                collect(cid)
        else:
            units.append(Unit(s, page, doc, [s] + desc))

    for sid in page.roots:
        collect(sid)
    return units


def compute_features(units, page):
    page_area = max(page.width * page.height, 1e-6)
    # typical symbol size of the page (before anything is interpreted): stencil shapes and pictures, else filled boxes with text
    dims = [(u.w + u.h) / 2 for u in units if (u.s.master or u.image) and not u.s.is_1d and 0 < u.area < 0.05 * page_area]
    if len(dims) < 3:
        dims = [(u.w + u.h) / 2 for u in units if not u.s.is_1d and 0 < u.area < 0.05 * page_area and u.text
                and not (u.s.no_fill and u.s.no_line) and u.geom != "ellipse"]
    sym = statistics.median(dims) if dims else 0.75
    sid2unit = {sid: u for u in units for sid in u.sids}
    for c in page.connects:
        fu, tu = sid2unit.get(c.from_sid), sid2unit.get(c.to_sid)
        if fu is None or tu is None or fu is tu:
            continue
        if c.from_cell.startswith("Begin"):
            fu.glue["a"] = tu
        elif c.from_cell.startswith("End"):
            fu.glue["b"] = tu
        else:
            fu.ctrl.append(tu)
        tu.glue_in += 1
    flat = [u for u in units if not u.linear and u.area > 0]
    med = statistics.median([u.area for u in flat]) if flat else 0
    contains = {}
    cgrid = Grid(max(2 * math.sqrt(med), 0.05) if med else 1.0)
    areas = {u.key: u.area for u in flat}
    for v in flat:
        cgrid.add(v, v.c * 2)
    for big in (u for u in flat if areas[u.key] > 3 * med):
        inner = [v for v in cgrid.near(big.bbox, 0) if v is not big and areas[v.key] < 0.9 * areas[big.key]
                 and inside(v.c, big.bbox)]
        contains[big.key] = (len(inner), sum(1 for v in inner if v.s.master or v.image or v.s.children),
                             sum(1 for v in inner if not (v.s.no_fill and v.s.no_line)),
                             "\n".join(v.text for v in sorted(inner, key=lambda v: (-v.c[1], v.c[0])) if v.text)[:400])
    for u in units:
        s = u.s
        cc, cn, cs, inner_text = contains.get(u.key, (0, 0, 0, ""))
        u.feat = {
            "master": s.master, "name": s.name, "text": u.text, "kind": s.kind, "page": page.name, "file": u.doc.name,
            "background": page.background, "is_1d": s.is_1d, "open_path": s.open_path,
            "has_text": bool(u.text), "has_master": bool(s.master), "has_image": bool(u.image),
            "is_group": bool(s.children), "width": u.w, "height": u.h, "area": u.area,
            "area_ratio": u.area / page_area, "aspect": (u.w / u.h) if u.h > 1e-9 else 0,
            "fill": u.fill, "fill_name": color_name(u.fill), "line_color": s.line_color,
            "line_color_name": color_name(s.line_color), "line_pattern": s.line_pattern,
            "line_weight": s.line_weight, "no_fill": s.no_fill, "no_line": s.no_line,
            "arrows": bool(s.begin_arrow or s.end_arrow), "layers": u.layers, "props": u.props,
            "prop_keys": list(u.props), "user_keys": list(s.user), "structure": s.structure,
            "contains_count": cc, "contains_nodes": cn, "contains_shapes": cs,
            "inner_text": inner_text, "format": u.doc.fmt, "glue_in": u.glue_in,
            "control_glue": len(u.ctrl), "child_count": len(s.children),
            "text_lines": len(u.text.split("\n")) if u.text else 0, "image": u.image, "role": "", "type": "",
            "text_color": u.text_color, "text_color_name": color_name(u.text_color), "text_size": s.text_size,
            "geom": u.geom, "text_len": len(u.text), "rel_size": ((u.w + u.h) / 2) / sym,
            "hidden": bool(s.hidden) or any(l in (page.hidden_layers or []) for l in u.layers) and all(l in page.hidden_layers for l in u.layers),
            "arms": len(u.arms), "elongated": bool(s.axis), "callout_target": bool(s.rel_target),
        }
    return sid2unit


def ref_key(text, cfg):
    """What makes two bubbles 'the same': their content, by default exactly as written ('a' is not 'A')."""
    t = " ".join(str(text or "").split())
    return t if (cfg.get("references") or {}).get("case_sensitive", True) else t.casefold()


def _bubble_text_rx(cfg):
    return re.compile((cfg.get("references") or {}).get("content", r"^[A-Za-z0-9][A-Za-z0-9._/#+-]{0,5}$"))


def absorb_circle_texts(units, cfg):
    """A circle drawn empty with a separate little text box laid over it is still a bubble:
    the text becomes the circle's content and the text box is dropped."""
    if not (cfg.get("references") or {}).get("absorb_text", True):
        return
    rx = _bubble_text_rx(cfg)
    circles = [u for u in units if u.geom == "ellipse" and not u.text and not u.s.is_1d and u.area > 0
               and 0.6 <= u.w / max(u.h, 1e-9) <= 1.6]
    if not circles:
        return
    texts = [u for u in units if u.text and not u.s.master and not u.s.is_1d and not u.geom == "ellipse"
             and rx.match(" ".join(u.text.split())) and not u.image]
    for c in circles:
        best = None
        for t in texts:
            if getattr(t, "absorbed", False) or not inside(t.c, c.bbox):
                continue
            d = math.dist(t.c, c.c)
            if best is None or d < best[0]:
                best = (d, t)
        if best:
            t = best[1]
            c.text, c.line_colors, c.text_color = " ".join(t.text.split()), t.line_colors, t.text_color
            t.absorbed = True
    units[:] = [u for u in units if not getattr(u, "absorbed", False)]


def count_twins(doc, cfg):
    """How often each possible bubble content occurs in the file (a lone circled label is no bubble)."""
    rx, c = _bubble_text_rx(cfg), collections.Counter()
    for pg in doc.pages:
        shapes = list(pg.shapes.values())
        empties = [sh for sh in shapes if sh.geom == "ellipse" and not sh.text and not sh.is_1d]
        for sh in shapes:
            t = " ".join((sh.text or "").split())
            if not t or not rx.match(t):
                continue
            if sh.geom == "ellipse" or sh.master:
                c[ref_key(t, cfg)] += 1
            elif empties:
                cx, cy = (sh.bbox[0] + sh.bbox[2]) / 2, (sh.bbox[1] + sh.bbox[3]) / 2
                if any(e.bbox[0] <= cx <= e.bbox[2] and e.bbox[1] <= cy <= e.bbox[3] for e in empties):
                    c[ref_key(t, cfg)] += 1
        for sh in shapes:               # circle + text grouped together: the group carries no text of its own
            if sh.children and len(sh.children) <= 4 and not sh.text:
                kids = [pg.shapes[k] for k in sh.children if k in pg.shapes]
                ts = [" ".join(k.text.split()) for k in kids if k.text]
                if len(ts) == 1 and rx.match(ts[0]) and any(k.geom == "ellipse" and not k.text for k in kids):
                    c[ref_key(ts[0], cfg)] += 1
    return c


def assign_roles(units, cfg, overrides, twins=None):
    for u in units:
        rule = None
        ov = overrides.get(u.key, {})
        if ov.get("ignore"):
            u.role, u.rule, u.source = "ignore", "override", ov.get("source", "user")
        elif ov.get("role"):
            u.role, u.rule, u.source = ov["role"], "override", ov.get("source", "user")
            u.conf = ov.get("confidence", 1.0)
        else:
            rule, name = first_match(cfg["role_rules"], u.feat, cfg.get("disable_rules") or ())
            if rule:
                u.role, u.rule = rule["set"].get("role", cfg["default_role"]), name
                u.conf = rule["set"].get("confidence", 1.0)
            else:
                u.role, u.rule = cfg["default_role"], "default"
        if u.role == "node" and u.s.is_1d and len(u.sids) > 1:          # its extent is that of its parts, not the line through it
            bs = [b for b in (m.bbox for m in u.members[1:] if not m.is_1d) if b[2] > b[0] or b[3] > b[1]]
            if bs:
                u.bbox = (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))
        if u.role in ("edge",) and len(u.path) < 2:
            u.role, u.rule = "ignore", u.rule + " (no geometry)"
        if u.role == "ref" and rule and rule["set"].get("needs_twin") and (twins or {}).get(ref_key(u.text, cfg), 0) < 2:
            u.role, u.rule = cfg["default_role"], "default (single circle)"   # a lone circled label is no reference
            u.lone_bubble = True
        u.ignore_contents = bool(rule and rule["set"].get("ignore_contents")) if not ov.get("role") and not ov.get("ignore") else False
        u.feat["role"] = u.role
    # everything inside a legend / title block is decoration too
    boxes = [u for u in units if getattr(u, "ignore_contents", False)]
    for u in units:
        if u.role != "ignore" and u.key not in overrides:
            for b in boxes:
                if b is not u and inside(u.c, b.bbox):
                    u.role, u.rule = "ignore", f"inside '{b.rule}'"
                    u.feat["role"] = u.role
                    break


def drop_step_numbers(units, cfg, overrides):
    """Circled 1, 2, 3 ... set alongside the arrows explain a sequence ("step 3: ..."). They are no connection bubbles:
    the 3 on the next page is another step, not the other end of a link. Where the position does not tell, the page is
    read as drawn with bubbles and the doubt is reported."""
    if not (cfg.get("references") or {}).get("detect_steps", True):
        return
    nums = {}
    for u in units:
        t = u.text.strip()
        if u.role != "edge" and u.key not in overrides and re.fullmatch(r"[1-9]\d?", t) and u.area > 0 and 0.6 <= u.w / max(u.h, 1e-9) <= 1.6 \
                and (u.role == "ref" or u.geom == "ellipse" or re.search(r"number|circle|step", u.s.master or "", re.I)):
            nums.setdefault(int(t), []).append(u)
    if len(nums) < 3 or set(nums) != set(range(1, len(nums) + 1)):
        return
    marks = [m for v in nums.values() for m in v]
    lines = [u for u in units if u.role == "edge" and len(u.path) >= 2]

    def alongside(m):                   # next to the body of a line; a line that ENDS at the circle is a bubble's stub
        size = max(m.w, m.h)
        return any(d <= 1.2 * size and 0.08 < t < 0.92 for d, t in (pt_polyline(m.c, e.path) for e in lines))
    if sum(map(alongside, marks)) < (0.6 if len(marks) == len(nums) else 0.75) * len(marks):
        # drawn links have two ends: a number that occurs once or three times speaks for steps
        if any(m.role == "ref" for m in marks) and any(len(v) != 2 for v in nums.values()):
            next(m for m in marks if m.role == "ref").flag(
                "maybe-step-numbers", f"the circles 1 to {len(nums)} on this page were read as the ends of undrawn links; if they number the "
                "steps of an explanation, switch off the rule 'bubble' or set these shapes to 'ignore'")
        return
    for m in marks:
        m.role, m.rule = "ignore", "step number"
        m.feat["role"] = m.role


def median_node_size(units):
    """Typical symbol size of this page: the yardstick for "near". Flat symbols (a switch drawn as a
    thin bar) count with the mean of width and height, and a line of text sets a lower bound."""
    dims = [(u.w + u.h) / 2 for u in units if u.role == "node" and u.area > 0]
    if not dims:
        dims = [(u.w + u.h) / 2 for u in units if u.role == "auto" and u.area > 0]
    size = statistics.median(dims) if dims else 0.75
    lines = [u.h / max(1, len(u.text.split("\n"))) for u in units if u.role == "label" and u.text and u.h > 0]
    if lines:
        size = max(size, 2.0 * statistics.median(lines))
    return size, size


def build_edges(units, cfg, overrides, sid2unit, node_dim):
    ec = cfg["edges"]
    tol = ec.get("snap_tolerance") or ec.get("snap_tolerance_rel", 0.35) * node_dim
    # connectors glued onto other connectors turn the target into a junction
    for u in units:
        if u.role == "edge":
            for t in u.glue.values():
                if t.role == "edge":
                    t.role, t.rule = "bus", "glued-to-by-connector"
    cands = [u for u in units if u.role in ("node", "auto", "ref") or (u.role == "bus" and not u.linear)]
    cell = max(tol * 2, node_dim, 0.05)
    ngrid = Grid(cell)
    for v in cands:
        ngrid.add(v, v.bbox)

    def snap_node(pt, exclude=None):
        near = [(pt_bbox(pt, v.bbox), v) for v in sorted(ngrid.near((pt[0], pt[1], pt[0], pt[1]), tol), key=lambda v: v.s.z)
                if v is not exclude]
        near = [(d, v) for d, v in near if d <= tol]
        # a shape that merely surrounds another candidate (a background box) loses to the one inside it
        near = [(d, v) for d, v in near
                if not any(w is not v and w.area < v.area and inside(w.c, v.bbox) for _, w in near)]
        best, bd = None, 1e9
        for d, v in near:
            if d < bd - 1e-9 or (abs(d - bd) <= 1e-9 and best is not None and v.area < best.area):
                best, bd = v, d
        return best, bd

    def resolve(u):
        path = u.path
        ov = overrides.get(u.key, {}).get("connect", {})
        for end, pt in (("a", path[0]), ("b", path[-1])):
            info = {"unit": None, "conf": 0.0, "how": "dangling", "ex": Extracted(), "pt": pt}
            t = u.glue.get(end)
            if ov.get(end):
                tu = sid2unit.get(str(ov[end]).split("#")[-1])
                if tu is not None:
                    if tu.role not in NODE_LIKE:
                        tu.role, tu.rule = "node", "override-connect"
                    info.update(unit=tu, conf=1.0, how="override")
            elif t is not None and t.role in ATTACHABLE:
                info.update(unit=t, conf=ec.get("glue_confidence", 1.0), how="glue")
            else:
                v, d = snap_node(pt)
                if v is not None:
                    base = ec.get("snap_confidence", 0.75)
                    info.update(unit=v, conf=round(base + (0.95 - base) * (1 - d / tol) if tol else base, 2),
                                how="snap")
            u.ends[end] = info

    linear = [u for u in units if u.role in ("edge", "bus") and u.linear]
    for u in linear:
        resolve(u)
    # ---- ends that reached no device: do they stop on another line (junction) or on the border of an area?
    lgrid = Grid(cell)
    for v in linear:
        lgrid.add_path(v, v.path)
    # ---- both ends on the same device: the one that merely lies near it belongs to what else it touches
    for u in [x for x in linear if x.role == "edge"]:
        ia, ib = u.ends["a"], u.ends["b"]
        v = ia["unit"]
        hows = {ia["how"], ib["how"]}
        if v is None or v is not ib["unit"] or "snap" not in hows or not hows <= {"snap", "glue"}:
            continue
        da, db = pt_bbox(ia["pt"], v.bbox), pt_bbox(ib["pt"], v.bbox)
        if hows == {"snap"} and da == db == 0 and v.role != "ref":
            if all(inside(p, v.bbox) for p in u.path):
                u.role, u.rule = "ignore", "stroke inside a symbol"
            continue
        far, d = (ia, da) if ib["how"] == "glue" or da > db and ia["how"] != "glue" else (ib, db)
        other, _ = snap_node(far["pt"], v)
        if other is not None:
            far.update(unit=other, conf=ec.get("snap_confidence", 0.75))
        elif len(hows) == 2 or ec.get("snap_to_edges", True) and any(
                w is not u and w.role != "ignore" and pt_polyline(far["pt"], w.path)[0] < d
                for w in lgrid.near((far["pt"][0], far["pt"][1], far["pt"][0], far["pt"][1]), tol)):
            far.update(unit=None, conf=0.0, how="dangling")             # the search for lines below picks it up
    linear = [u for u in linear if u.role != "ignore"]
    conts = sorted((u for u in units if u.role == "container"), key=lambda u: u.area)
    promote = []
    for u in [x for x in linear if x.role == "edge"]:
        for end, info in u.ends.items():
            if info["unit"] is not None:
                continue
            pt = info["pt"]
            other = u.ends["b" if end == "a" else "a"]["unit"]
            line, dl, interior = None, tol, False
            if ec.get("snap_to_edges", True):
                for v in sorted(lgrid.near((pt[0], pt[1], pt[0], pt[1]), tol), key=lambda v: v.s.z):
                    if v is u or v.role == "ignore":
                        continue
                    d, t = pt_polyline(pt, v.path)
                    mid = 0.03 < t < 0.97           # on the body of the other line, not just touching its tip
                    if d <= tol and (line is None or (mid, -d) > (interior, -dl)):
                        line, dl, interior = v, d, mid
            area, dc = None, tol
            if ec.get("snap_to_containers", True):
                for c in conts:
                    b = c.bbox
                    border = min(abs(pt[0] - b[0]), abs(pt[0] - b[2]), abs(pt[1] - b[1]), abs(pt[1] - b[3])) \
                        if inside(pt, b) else pt_bbox(pt, b)
                    if border <= dc and c is not other and not (other is not None and other.role != "container"
                                                                and inside(other.c, b)):
                        area, dc = c, border
            if area is not None and (line is None or not interior or dc <= dl):
                info.update(unit=area, conf=0.6, how="snap-area")
            elif line is not None:
                promote.append(line)
                info.update(unit=line, conf=0.7, how="snap-line")
    for v in promote:
        if v.role == "edge":
            v.role, v.rule = "bus", "line-ends-on-line"
    # ---- a line that stops short of a symbol it clearly points at (sloppy drawing)
    if ec.get("extend_loose_ends", True):
        reach = ec.get("extend_reach_rel", 2.0) * node_dim
        for u in [x for x in linear if x.role == "edge"]:
            for end, info in u.ends.items():
                other = u.ends["b" if end == "a" else "a"]["unit"]
                if info["unit"] is not None or other is None or len(u.path) < 2:
                    continue
                p, q = (u.path[0], u.path[1]) if end == "a" else (u.path[-1], u.path[-2])
                L = math.dist(p, q)
                if L == 0:
                    continue
                dx, dy = (p[0] - q[0]) / L, (p[1] - q[1]) / L
                best, bt = None, reach
                for v in ngrid.near((p[0] - reach, p[1] - reach, p[0] + reach, p[1] + reach), 0):
                    if v is other or v.role == "ref" and other.role == "ref":
                        continue
                    b = v.bbox
                    t0, t1 = 0.0, reach                      # slab test: where does the ray cross the box?
                    for o, d, lo, hi in ((p[0], dx, b[0], b[2]), (p[1], dy, b[1], b[3])):
                        if abs(d) < 1e-12:
                            if o < lo or o > hi:
                                t0, t1 = 1.0, 0.0
                        else:
                            ta, tb = (lo - o) / d, (hi - o) / d
                            t0, t1 = max(t0, min(ta, tb)), min(t1, max(ta, tb))
                    if t0 <= t1 and t0 < bt:
                        best, bt = v, t0
                if best is not None:
                    info.update(unit=best, conf=0.5, how="aimed")
    for u in units:
        u.feat["role"] = u.role
        if u.role == "ref":
            continue
        if u.role == "bus":
            seen = set()
            for t in u.ctrl:
                if t.key not in seen and t.role in ATTACHABLE:
                    seen.add(t.key)
                    u.hub.append((t, 1.0, "glue"))
            for pt in [p for m in u.members if not u.linear for p in m.tips]:       # arms that touch a device without glue
                v, d = snap_node(pt, u)
                if v is not None and v.key not in seen and v.role in ATTACHABLE:
                    seen.add(v.key)
                    base = ec.get("snap_confidence", 0.75)
                    u.hub.append((v, round(base + (0.95 - base) * (1 - d / tol) if tol else base, 2), "arm"))
            for info in u.ends.values():
                t = info["unit"]
                if t is not None and t.key not in seen:
                    seen.add(t.key)
                    u.hub.append((t, info["conf"], info["how"]))
            if u.linear and ec.get("bus_through_devices", True):
                # a shared line drawn straight through a device symbol (typically the switch) connects it
                for v in ngrid.near(u.bbox, 0):
                    if v.key not in seen and v.role in ("node", "auto") and _path_hits_box(u.path, v.bbox):
                        seen.add(v.key)
                        u.hub.append((v, 0.7, "crosses"))
            for t, _, _ in u.hub:
                t.attached += 1
        elif u.role == "edge":
            for info in u.ends.values():
                if info["unit"] is not None and info["unit"].role != "ref":
                    info["unit"].attached += 1
    # a reference bubble with no line of its own sits directly on / beside the device it stands for
    for u in units:
        if u.role == "edge":
            for info in u.ends.values():
                if info["unit"] is not None and info["unit"].role == "ref":
                    info["unit"].attached += 1
    rc = cfg.get("references") or {}
    stubs = []
    for u in units:
        if getattr(u, "lone_bubble", False) and u.role == cfg["default_role"] and not u.attached and not u.glue_in:
            size = max(u.w, u.h)
            reach = tol + size * rc.get("adjacent_reach_rel", 1.0)
            if any(math.hypot(*bbox_gap(u.bbox, v.bbox)) <= reach for v in ngrid.near(u.bbox, reach)
                   if v.role in ("node", "auto") and v is not u and not getattr(v, "lone_bubble", False)):
                u.role, u.rule = "ref", "bubble (no partner)"
                u.feat["role"] = "ref"
    for u in units:
        if u.role == "ref" and not u.attached:
            size = max(u.w, u.h)
            reach = tol + size * rc.get("adjacent_reach_rel", 1.0)
            near = sorted(((math.hypot(*bbox_gap(u.bbox, v.bbox)), v.s.z, v) for v in ngrid.near(u.bbox, reach)
                           if v.role in ("node", "auto") and v is not u), key=lambda x: x[:2])
            near = [(d, v) for d, _, v in near if d <= reach]
            if not near:
                continue
            d, v = near[0]
            if len(near) > 1 and near[1][0] - d < 0.15 * size:
                u.flag("ambiguous-reference", f"bubble '{u.text.strip()}' sits about equally close to "
                       f"'{v.display()}' and '{near[1][1].display()}'; took the first")
            # where the stub starts: the point of the device outline nearest to the bubble
            cx, cy = u.c
            px, py = min(max(cx, v.bbox[0]), v.bbox[2]), min(max(cy, v.bbox[1]), v.bbox[3])
            if (px, py) == (cx, cy):
                px, py = v.c
            sh = Shape(sid=f"{u.s.sid}~stub", parent=None, is_1d=True, begin=(px, py), end=(cx, cy), path=[(px, py), (cx, cy)],
                       bbox=(min(px, cx), min(py, cy), max(px, cx), max(py, cy)), z=u.s.z, no_fill=True)
            st = Unit(sh, u.page, u.doc, [sh])
            st.virtual = True
            st.role, st.rule, st.conf = "edge", "bubble beside a device", 0.7 if d > tol else 0.8
            st.feat = {**u.feat, "master": "", "name": "", "text": "", "is_1d": True, "has_text": False, "has_master": False,
                       "has_image": False, "is_group": False, "geom": "", "role": "edge", "arrows": False, "line_pattern": 1,
                       "contains_count": 0, "contains_nodes": 0, "contains_shapes": 0, "inner_text": "", "text_len": 0,
                       "props": {}, "prop_keys": [], "structure": "", "open_path": False, "image": "", "virtual": True}
            st.ends = {"a": {"unit": v, "conf": st.conf, "how": "adjacent", "ex": Extracted(), "pt": (px, py)},
                       "b": {"unit": u, "conf": 1.0, "how": "bubble", "ex": Extracted(), "pt": (cx, cy)}}
            v.attached += 1
            u.attached += 1
            stubs.append(st)
    for st in stubs:
        units.append(st)
        sid2unit[st.s.sid] = st
    # resolve "auto": something connects to it -> node; has text -> label; else decoration
    for u in units:
        if u.role == "auto":
            if u.attached:
                u.role, u.rule, u.conf = "node", u.rule + "→connected", min(u.conf, 0.8)
            elif u.text:
                u.role, u.rule = "label", u.rule + "→text"
            else:
                u.role, u.rule = "ignore", u.rule + "→decoration"
            u.feat["role"] = u.role
    for u in units:
        if u.role == "edge":
            a, b = u.ends["a"]["unit"], u.ends["b"]["unit"]
            if a is None or b is None:
                u.flag("dangling-link", "connector end is not attached to anything"
                       if (a or b) else "connector is attached to nothing")
            elif a is b:
                u.flag("self-loop", f"both ends land on '{a.display()}'", "info")
            u.conf = min([u.conf] + [i["conf"] for i in u.ends.values() if i["unit"] is not None])


def assign_types(units, cfg, overrides):
    defaults = cfg.get("default_types", {})
    for u in units:
        if u.role == "edge":
            u.type, u.type_rule, u.rel, u.link_props, u.directed = defaults.get("edge", "link"), "default", "CONNECTED_TO", {}, None
            continue
        if u.role not in ("node", "bus", "container"):
            continue
        ov = overrides.get(u.key, {})
        u.feat["role"] = u.role
        if ov.get("type"):
            u.type, u.type_rule, u.type_conf = ov["type"], "override", ov.get("confidence", 1.0)
            if ov.get("source"):
                u.source = ov["source"]
            continue
        rule, name = first_match(cfg["type_rules"], u.feat, cfg.get("disable_rules") or ())
        if rule and rule["set"].get("type"):
            u.type, u.type_rule = rule["set"]["type"], name
            u.type_conf = rule["set"].get("confidence", 0.95)
        else:
            u.type, u.type_rule = defaults.get(u.role, "unknown"), "default"
            u.type_conf = 0.3 if u.role == "node" else 1.0
        u.feat["type"] = u.type


def refine_types(units, cfg, overrides):
    """Second pass once loose labels are attached: their text may reveal the kind."""
    for u in units:
        if u.role in ("node", "container", "bus") and u.type_rule == "default" and u.labels:
            feat = dict(u.feat, text="\n".join([u.text] + [l.text for l, _ in u.labels]).strip(), has_text=True)
            rule, name = first_match(cfg["type_rules"], feat, cfg.get("disable_rules") or ())
            if rule and rule["set"].get("type"):
                u.type, u.type_rule = rule["set"]["type"], name + " (label)"
                u.type_conf = min(rule["set"].get("confidence", 0.95), 0.8)


def parse_texts(units, cfg):
    for u in units:
        u.ex = extract(u.text, cfg, u.line_colors)
        for k, v in u.props.items():
            fk = field_for(k, cfg)
            if fk and fk.get("type") not in ("ip", "cidr"):
                val = convert(v, fk.get("type"))
                if val is not None:
                    u.ex.fields.setdefault(fk["field"], val)
            else:                               # address-type fields and unknown fields: read like text
                sub = extract(f"{k}: {v}" if fk else str(v), cfg)
                sub.residual = []
                u.ex.merge(sub)
        ex = u.ex
        if ex.get("masks") and ex.get("ips") and not ex.get("cidrs"):     # "IP Address" + "Subnet Mask" fields
            try:
                import ipaddress
                net = ipaddress.IPv4Interface(f"{ex.get('ips')[0]}/{ex.get('masks')[0]}").network
                ex.add("cidrs", str(net))
                for a in ex.addrs:
                    if a.get("ip") == ex.get("ips")[0]:
                        a["prefixlen"], a["network"] = net.prefixlen, str(net)
            except ValueError:
                pass
        if len(ex.addrs) >= 2 and not ex.get("interfaces") or len(ex.addrs) >= 3:
            ex.kinds.add("addr_block")
        if ex.lags:                     # "Po3 (Gi3/0-1)": names a bundle, i.e. the link as a whole
            ex.kinds.add("lag")
        u.feat["kinds"] = sorted(ex.kinds)


def _own_name(u, cfg):
    if u.ex.fields.get("name"):
        return str(u.ex.fields["name"])
    return u.ex.hostname or (u.ex.residual[0] if u.ex.residual else "")


PORT_KINDS = {"interface", "partial"}


def _hungarian(cost):
    """Minimum-cost assignment for an n x m matrix (n <= m). Returns the column chosen for each row."""
    n, m = len(cost), len(cost[0])
    INF = float("inf")
    u, v, p, way = [0.0] * (n + 1), [0.0] * (m + 1), [0] * (m + 1), [0] * (m + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0, minv, used = 0, [INF] * (m + 1), [False] * (m + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], INF, 0
            for j in range(1, m + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    out = [None] * n
    for j in range(1, m + 1):
        if p[j]:
            out[p[j] - 1] = j - 1
    return out


def attach_labels(units, cfg, overrides, sid2unit, node_h):
    lc = cfg["labels"]
    max_d = lc.get("max_distance") or lc.get("max_distance_rel", 1.3) * node_h
    W, DIR, AFF = lc["weights"], dict(lc["direction"]), lc["affinity"]
    labels = [u for u in units if u.role == "label"]
    nodes = [u for u in units if u.role in NODE_LIKE and not u.linear]
    lines = [u for u in units if u.role in ("edge", "bus") and u.linear]
    conts = sorted((u for u in units if u.role == "container"), key=lambda u: u.area)
    named = {u.key: bool(_own_name(u, cfg)) for u in nodes}
    cell = max(max_d, 0.05)
    ngrid, lgrid = Grid(cell), Grid(cell)
    for n in nodes:
        ngrid.add(n, n.bbox)
    for e in lines:
        lgrid.add_path(e, e.path)
    end_zone = lc.get("end_zone", 0.35)
    far_d = max_d * lc.get("stray_name_reach", 3.0)
    captioned = set()       # nodes that already received a name-like loose label

    def aff(lab, target_kind):
        if target_kind == "bus":        # a shared line: its own preference if configured, else that of a link
            if any("bus" in AFF.get(k, {}) for k in lab.ex.kinds):
                return _aff(lab, "bus")
            return _aff(lab, "edge")
        return _aff(lab, target_kind)

    def _aff(lab, target_kind):
        # a text that carries a name is judged as a name, whatever else (address, mask ...) it also lists
        # ... unless it names a port ("Gi1/0/23 root/forwarding"): then it is a port label with a remark
        for k in ("addr_block", "lag") + (("interface",) if "interface" in lab.ex.kinds else ()) + ("nameif", "hostname", "text"):
            if k in lab.ex.kinds and target_kind in AFF.get(k, {}):
                return AFF[k][target_kind]
        vals = [AFF.get(k, {}).get(target_kind) for k in lab.ex.kinds]
        vals = [v for v in vals if v is not None]
        return max(vals) if vals else 0.0

    def titled_area(lab):
        """The area box whose title this text is: it sits astride the upper edge of the box or right above it (a text
        naming a network with its address also: along the lower edge), names something, and is neither the caption of
        a symbol next to it nor written along a line."""
        if not lc.get("area_titles", True) or not lab.ex.kinds & {"hostname", "text"} \
                or lab.ex.kinds & {"interface", "partial", "nameif", "service", "speed"}:
            return None
        line_h = lab.h / max(1, len(lab.text.split("\n")))
        rule, _ = first_match(cfg["type_rules"], {"role": "node", "text": " ".join(lab.text.split()), "master": "", "props": {}},
                              cfg.get("disable_rules") or ())
        means = rule["set"].get("type") if rule else None
        network = "cidr" in lab.ex.kinds and means == "logical"
        if "ip" in lab.ex.kinds and not network:
            return None
        best = None
        for c in conts:
            b = c.bbox
            if c is lab or c.ex.residual or lab.bbox[0] < b[0] - 0.1 * lab.w or lab.bbox[2] > b[2] + 0.1 * lab.w:
                continue
            gap = abs(lab.bbox[1] - b[3]) if lab.c[1] >= b[3] - 0.25 * lab.h else None
            if gap is not None and lab.bbox[1] - b[3] > 0.6 * line_h:
                gap = None
            if gap is None and network and inside(lab.c, b):
                gap = min(abs(lab.bbox[1] - b[1]), abs(b[3] - lab.bbox[3]))
                if gap > 0.6 * line_h:
                    gap = None
            if gap is not None and (best is None or gap < best[0]):
                best = (gap, c)
        if best is None:
            return None
        b = best[1].bbox
        for n in ngrid.near(lab.bbox, max_d):
            dx, dy = bbox_gap(lab.bbox, n.bbox)
            if named.get(n.key) or max(dx, dy) > max_d:
                continue
            if n.type == means != "logical" and means:                      # "Load balancer" beside a load balancer
                return None
            if max(n.w, n.h) < 0.75 * node_h or inside(n.c, b) and n.bbox[3] <= b[3]:
                continue                                                   # a badge, or a symbol well inside the box
            if n.c[1] > lab.c[1] and n.bbox[0] <= lab.c[0] <= n.bbox[2] or dy == 0 and dx <= 0.5 * max_d:
                return None                                                # caption below / beside a symbol outside
        if any(rect_polyline(lab.bbox, e.path) < 0.2 * line_h for e in lgrid.near(lab.bbox, line_h)):
            return None
        return best[1]

    def candidates(lab):
        """Raw candidates: dicts with kind, t(arget), end, d(istance), dirn, namelike, extra."""
        out = []
        area = titled_area(lab)
        if area is not None:
            return [{"kind": "container", "t": area, "end": None, "d": 0.0, "dirn": None, "namelike": False, "extra": 0.0,
                     "title": True}]
        lb, lcn = lab.bbox, lab.c
        namelike = bool(lab.ex.kinds & {"hostname", "text"}) and not lab.ex.kinds & {"nameif", "interface", "service"}
        # text that only names ports / host octets always describes ONE END of a link
        port_only = bool(lab.ex.kinds) and lab.ex.kinds <= PORT_KINDS and len(lab.ex.get("interfaces")) < 2 \
            and "addr_block" not in lab.ex.kinds
        for n in sorted(ngrid.near(lb, far_d if "hostname" in lab.ex.kinds else max_d), key=lambda v: v.s.z):
            dx, dy = bbox_gap(lb, n.bbox)
            d = math.hypot(dx, dy)
            if d > max_d and not (d <= far_d and "hostname" in lab.ex.kinds and not named.get(n.key, True)):
                continue        # beyond normal reach; only a stray host name may still find a nameless device
            # Text boxes are often much wider than their text, so bounding boxes overlap; the side is
            # judged from the centres, relative to the sizes of the two boxes.
            ox, oy = lcn[0] - n.c[0], lcn[1] - n.c[1]
            if inside(lcn, n.bbox):
                dirn = "overlap"
            elif abs(oy) / max((lab.h + n.h) / 2, 1e-6) >= abs(ox) / max((lab.w + n.w) / 2, 1e-6):
                dirn = "below" if oy < 0 else "above"
            else:
                dirn = "left" if ox < 0 else "right"
            out.append({"kind": "node", "t": n, "end": None, "d": d, "dirn": dirn, "namelike": namelike, "extra": 0.0,
                        "cd": math.hypot(ox, oy)})
        for e in sorted(lgrid.near(lb, max_d), key=lambda v: v.s.z):
            dc, t = pt_polyline(lcn, e.path)
            d = rect_polyline(lb, e.path)        # labels are wide: measure from the box, not its centre
            if d > max_d:
                continue
            cdw = lc.get("center_distance_weight", 0.1) * min(1.0, dc / max_d)   # tie-breaker, as for devices
            stub = None        # a line from a device to a bubble / into nothing: all its labels describe the device end
            if e.role == "edge":
                ua, ub = e.ends["a"]["unit"], e.ends["b"]["unit"]
                da, db = ua is not None and ua.role != "ref", ub is not None and ub.role != "ref"
                if da != db:
                    stub = "a" if da else "b"
            if e.role == "bus":
                kinds = [("bus", None)]
            elif stub and (port_only or lab.ex.kinds & {"interface", "partial", "ip", "nameif"}):
                kinds = [("edge_end", stub)]
            elif port_only and (lab.ex.addrs or not 0.42 <= t <= 0.58):
                kinds = [("edge_end", "a" if t < 0.5 else "b")]
            elif port_only:
                kinds = [("edge", None)]        # dead centre: a name for the link itself (e.g. the port-channel)
            elif t <= end_zone:
                kinds = [("edge_end", "a"), ("edge", None)]
            elif t >= 1 - end_zone:
                kinds = [("edge_end", "b"), ("edge", None)]
            else:
                kinds = [("edge", None)]
            near_bubble = 0.0
            if stub:
                bub = e.ends["b" if stub == "a" else "a"]["unit"]
                if bub is not None and bub.role == "ref":
                    gap = math.hypot(*bbox_gap(lb, bub.bbox))
                    near_bubble = lc.get("bubble_bonus", 0.35) * max(0.0, 1 - gap / (1.5 * max(bub.w, bub.h, 1e-6)))
            for k2, e2 in kinds:
                extra = -cdw + (near_bubble if k2 == "edge_end" else 0.0)
                if k2 == "edge_end" and lab.ex.kinds & {"interface", "partial", "ip"}:
                    # closer to the end point = more certain; near the middle of the line = less
                    extra += 0.02 * (1 - min(1.0, 2 * (t if e2 == "a" else 1 - t)))
                out.append({"kind": k2, "t": e, "end": e2, "d": d, "dirn": None, "namelike": False, "extra": extra})
        # the long reach is a last resort: not when a device or a shared line is within normal reach
        if any(c["d"] <= max_d and c["kind"] in ("node", "bus") for c in out):
            out = [c for c in out if c["d"] <= max_d]
        for c in conts:
            if c is not lab and inside(lcn, c.bbox, margin=min(lab.h / 2, 0.25)):
                out.append({"kind": "container", "t": c, "end": None, "d": 0.0, "dirn": None, "namelike": False,
                            "extra": 0.0})
                break
        return out

    cand, forced = {}, {}
    for lab in labels:
        ov = overrides.get(lab.key, {}).get("attach_to")
        if not ov and lab.s.rel_target and lab.s.rel_target in sid2unit:
            ov = lab.s.rel_target
        if ov:
            sid, _, end = str(ov).split("#")[-1].partition(":")
            t = sid2unit.get(sid)
            if t is not None:
                kind = "container" if t.role == "container" else "node" if t.role in NODE_LIKE and not t.linear \
                    else "edge_end" if end in ("a", "b") else "edge"
                forced[lab.key] = {"kind": kind, "t": t, "end": end or None, "d": 0.0, "dirn": None, "namelike": True,
                                   "extra": 0.0, "cd": 0.0}
                continue
        cand[lab.key] = candidates(lab)

    def host_on_bus(lab, t):
        return lc.get("host_on_bus_penalty", 0.3) if t.role == "bus" and "ip" in lab.ex.kinds and "cidr" not in lab.ex.kinds \
            and lab.ex.kinds & {"hostname", "text"} else 0.0

    def score(lab, c, plain=False):
        if c["kind"] == "container":
            return 1.0 if c.get("title") else lc.get("container_base", 0.35) + aff(lab, "container")
        prox = max(0.05, 1 - c["d"] / max_d)
        if c["kind"] == "node":
            bonus = 0.0
            if c["namelike"] and max(c["t"].w, c["t"].h) < 0.4 * node_h:
                bonus = -lc.get("badge_penalty", 0.3)       # a tiny marker beside the real symbols is rarely what a caption names
            elif c["namelike"] and not plain:
                if not named.get(c["t"].key, True):
                    bonus = lc.get("unnamed_node_bonus", 0)
                elif c["t"].key in captioned:
                    bonus = -lc.get("second_name_penalty", 0)
            bonus -= host_on_bus(lab, c["t"])
            # a site, virtual network or cloud drawn as a symbol owns networks, as an area box does; a device does not
            owns = c["t"].type in ("logical", "cloud") and "cidr" in lab.ex.kinds and not lab.ex.kinds & {"hostname", "text", "addr_block"}
            return W.get("node", 1.0) * prox * DIR.get(c["dirn"], 1.0) + aff(lab, "container" if owns else "node") + bonus \
                - lc.get("center_distance_weight", 0.1) * min(1.0, c["cd"] / max_d)
        pen = host_on_bus(lab, c["t"])
        if c["kind"] == "edge_end":        # one port name / one address per link end, if there is a choice
            have = c["t"].ends[c["end"]]["ex"]
            if ("interface" in lab.ex.kinds and have.get("interfaces")) or \
                    (lab.ex.kinds & {"partial", "ip"} and (have.get("partial_ips") or have.get("ips"))):
                pen = lc.get("second_port_penalty", 0.2)
        return W.get(c["kind"], 0.9) * prox + aff(lab, c["kind"]) + c["extra"] - pen

    def match_captions():
        """One caption per device, solved jointly: in a column of switches with captions in between,
        the caption at the end of the column decides how all the others pair up."""
        caps = [l for l in labels if l.key in cand and any(c["kind"] == "node" and c["namelike"] for c in cand[l.key])]
        parent = {}

        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for l in caps:
            for c in cand[l.key]:
                if c["kind"] == "node":
                    parent[find(("n", c["t"].key))] = find(("l", l.key))
        comps = {}
        for l in caps:
            comps.setdefault(find(("l", l.key)), []).append(l)
        result = {}
        for group in comps.values():
            if len(group) > 60:          # pathological clutter: leave it to the greedy pass
                continue
            cols, colidx = [], {}
            for l in group:
                for c in cand[l.key]:
                    if c["kind"] == "node" and c["t"].key not in colidx:
                        colidx[c["t"].key] = len(cols)
                        cols.append(c["t"])
            n, m = len(group), len(cols) + len(group)
            BIG = 1e6
            cost = [[BIG] * m for _ in range(n)]
            pick = {}
            for i, l in enumerate(group):
                alt = 0.0
                for c in cand[l.key]:
                    sc = score(l, c)
                    if c["kind"] == "node":
                        if named.get(c["t"].key, True):
                            sc -= lc.get("second_name_penalty", 0)   # it already has a name of its own
                        j = colidx[c["t"].key]
                        if -sc < cost[i][j]:
                            cost[i][j] = -sc
                            pick[(i, j)] = c
                    else:
                        alt = max(alt, sc)
                cost[i][len(cols) + i] = -max(alt, lc.get("min_score", 0.15))   # "not a device caption"
            for i, j in enumerate(_hungarian(cost)):
                if j is not None and j < len(cols) and cost[i][j] < BIG / 2:
                    result[group[i].key] = pick[(i, j)]
        return result

    # ---- learn where this drawing puts its device captions (below? above? left?) from a first
    # joint matching, then match again with that knowledge
    learned = None
    matched = match_captions() if lc.get("match_captions", True) else {}
    if lc.get("learn_direction", True):
        votes = {}
        for c in matched.values():
            if c["dirn"] != "overlap":
                votes[c["dirn"]] = votes.get(c["dirn"], 0) + 1
        total = sum(votes.values())
        if total >= lc.get("learn_direction_min", 5):
            top = max(votes.values())
            for k in ("below", "above", "left", "right"):
                DIR[k] = 0.6 + 0.4 * votes.get(k, 0) / top
            learned = votes
            matched = match_captions() if lc.get("match_captions", True) else {}

    def best(lab):
        if lab.key in forced:
            return [(9.0, forced[lab.key])]
        if lab.key in matched:      # jointly matched caption first, the other candidates as alternatives
            m = matched[lab.key]
            return [(score(lab, m) + 1.0, m)] + sorted(((score(lab, c), c) for c in cand[lab.key] if c is not m),
                                                        key=lambda x: -x[0])
        return sorted(((score(lab, c), c) for c in cand[lab.key]), key=lambda x: -x[0])

    heap = []
    for i, lab in enumerate(labels):
        sc = best(lab)
        lab.cands = [(c["t"].key, c["kind"], c["end"], round(c["d"], 2)) for _, c in sc[:4]]
        if sc:
            heapq.heappush(heap, (-sc[0][0], i))
        else:
            lab.flag("orphan-text", "text is not near any device, link or area", "info")
    while heap:
        neg, i = heapq.heappop(heap)
        lab = labels[i]
        sc = best(lab)
        if abs(-neg - sc[0][0]) > 1e-9:          # scores changed since queued
            heapq.heappush(heap, (-sc[0][0], i))
            continue
        sc0, c = sc[0]
        kind, t, end = c["kind"], c["t"], c["end"]
        if sc0 < lc.get("min_score", 0.15):
            lab.flag("orphan-text", "text is too far from anything to be attached", "info")
            continue
        def twin(o):        # the other line of a double line between the same two devices: not a real alternative
            return o.role == "edge" and t.role == "edge" and o.ends and t.ends and \
                {id(i["unit"]) for i in o.ends.values()} == {id(i["unit"]) for i in t.ends.values()}
        alt = next((x for x in sc[1:] if x[1]["t"] is not t and not twin(x[1]["t"])), None)
        lab.target = {"kind": kind, "key": t.key, "end": end, "score": round(sc0, 3), "distance": round(c["d"], 3),
                      "alt": alt[1]["t"].key if alt else None}
        is_matched = lab.key in matched and c is matched[lab.key]
        if is_matched:
            sc0 -= 1.0
            lab.target["score"] = round(sc0, 3)
        lab.conf = min(1.0, max(0.3, sc0)) if sc0 < 9 else 1.0
        if alt and sc0 < 9 and sc0 - alt[0] < lc.get("ambiguity_margin", 0.08) and not is_matched:
            lab.conf = min(lab.conf, 0.5)
            lab.flag("ambiguous-label", f"'{lab.text[:40]}' could also belong to '{alt[1]['t'].display()}'")
        t.labels.append((lab, sc0))
        if kind == "node" and c["d"] > max_d:
            lab.conf = min(lab.conf, 0.5)
            lab.flag("stray-caption", f"'{lab.text.splitlines()[0][:30]}' is far from '{t.type or 'device'}' it was given to", "info")
        if kind == "node" and c["namelike"]:
            named[t.key] = True
            captioned.add(t.key)
        elif kind == "edge_end":
            t.ends[end]["ex"].merge(lab.ex)
    return learned


def _depth(p, b):
    return min(p[0] - b[0], b[2] - p[0], p[1] - b[1], b[3] - p[1])


def assign_zones(units):
    conts = sorted((u for u in units if u.role == "container"), key=lambda u: u.area)
    for u in units:
        if u.role in ("ignore", "label"):
            continue
        p = u.c
        if u.role == "edge":
            continue
        best = None
        for c in conts:                     # smallest first: the innermost area counts
            if c is u or c.area <= u.area or not inside(p, c.bbox):
                continue
            if best is None:
                best = c
                continue
            # two areas that merely overlap (clouds next to each other): the one the symbol is further inside of
            x, y = best.bbox, c.bbox
            common = max(0.0, min(x[2], y[2]) - max(x[0], y[0])) * max(0.0, min(x[3], y[3]) - max(x[1], y[1]))
            if common < 0.8 * best.area and _depth(p, y) > _depth(p, x):
                best = c
        if best is not None:
            u.zone = best


def _first_end(u):
    """Which end a reader meets first (left to right, then top to bottom)."""
    (ax, ay), (bx, by) = u.ends["a"]["pt"], u.ends["b"]["pt"]
    if abs(ax - bx) >= abs(ay - by):
        return "a" if ax < bx else "b"
    return "a" if ay > by else "b"


def name_units(units, cfg, overrides):
    hp = cfg["naming"].get("hostname_pattern")
    order = cfg["edges"].get("text_interface_order", "reading")
    for u in units:
        if u.role not in ("node", "bus", "container", "edge"):
            continue
        labs = [l for l, _ in sorted(u.labels, key=lambda x: -x[1])]
        if u.role == "edge":
            for l in labs:
                if l.target["kind"] == "edge":
                    u.ex.merge(l.ex)
                    u.ex.residual += l.ex.residual
            # "Gi0/1 - Gi0/2" written on the link itself: one name per end
            ifs = u.ex.get("interfaces")
            a, b = u.ends["a"]["ex"], u.ends["b"]["ex"]
            if len(ifs) == 2 and order != "none" and not a.get("interfaces") and not b.get("interfaces"):
                first = "a" if order == "begin_end" else _first_end(u)
                second = "b" if first == "a" else "a"
                u.ends[first]["ex"].add("interfaces", ifs[0])
                u.ends[second]["ex"].add("interfaces", ifs[1])
                u.ends[first]["guessed"] = u.ends[second]["guessed"] = True
                u.ex.props["interfaces"] = []
            pts = u.ex.get("partial_ips")
            if len(pts) == 2 and order != "none" and not a.get("partial_ips") and not b.get("partial_ips") \
                    and not a.get("ips") and not b.get("ips"):
                first = "a" if order == "begin_end" else _first_end(u)
                second = "b" if first == "a" else "a"
                u.ends[first]["ex"].add("partial_ips", pts[0])
                u.ends[second]["ex"].add("partial_ips", pts[1])
                u.ex.props["partial_ips"] = []
            u.name = "; ".join(dict.fromkeys(u.ex.residual))
            continue
        own = _own_name(u, cfg)
        own_is_host = bool(own and hp and _rx(hp).search(own))
        lab_host = next((l.ex.hostname for l in labs if l.ex.hostname), "")
        lab_any = next((l.ex.residual[0] for l in labs if l.ex.residual), "")
        sd = str(u.ex.fields["name"]) if u.ex.fields.get("name") else ""
        if u.role == "container":
            name = sd or (u.ex.residual[0] if u.ex.residual else "") or lab_any
        else:
            name = sd or (own if own_is_host else "") or lab_host or own or lab_any
        ov = overrides.get(u.key, {})
        u.name = ov.get("name") or name
        rest = [r for r in u.ex.residual if r != u.name]
        for l in labs:
            u.ex.merge(l.ex)
            rest += [r for r in l.ex.residual if r != u.name]
        u.desc = "; ".join(dict.fromkeys(rest))
        for k, v in (ov.get("props") or {}).items():
            if isinstance(v, list):
                u.ex.props[k] = v
            else:
                u.ex.fields[k] = auto_type(v)
        if u.role == "node":
            if not u.name and cfg["review"].get("flag_unnamed", False):
                u.flag("unnamed-device", "device has no name", "info")
            if u.type == "unknown":
                u.flag("unknown-type", f"cannot tell what kind of device this is (master '{u.s.master}')")


def auto_type(v):
    """'12' -> 12, '0.5' -> 0.5, 'true' -> True; anything else stays text."""
    if not isinstance(v, str):
        return v
    t = v.strip()
    if t.lower() in ("true", "false"):
        return t.lower() == "true"
    try:
        return int(t)
    except ValueError:
        try:
            x = float(t)
            return x if x == x and abs(x) != float("inf") else t        # "nan" / "inf" stay text
        except ValueError:
            return t


def find_title(units, page, cfg):
    """A loose text in much larger letters than the rest, above everything that is drawn, is the heading of the page and
    not the name of the topmost device."""
    if not cfg["labels"].get("page_titles", True):
        return
    sizes = sorted(u.s.text_size for u in units if u.text and u.s.text_size and u.role != "ignore")
    tops = [u.bbox[3] for u in units if u.role in ("node", "auto", "container", "bus", "edge")]
    if len(sizes) < 4 or not tops:
        return
    heads = [u for u in units if u.role == "label" and u.s.text_size >= 1.5 * sizes[len(sizes) // 2]
             and u.bbox[1] >= max(tops) - 0.02 and not u.s.rel_target and not re.search(r"\d+\.\d+\.\d+", u.text)]
    if len(heads) == 1:
        page.title = " ".join(heads[0].text.split())
        heads[0].role, heads[0].rule = "ignore", "page title"
        heads[0].feat["role"] = "ignore"


def interpret_page(doc, page, cfg, overrides):
    """Everything that needs only this page. Returns (units, context)."""
    if not hasattr(doc, "_twins"):          # circled labels that occur at least twice in the file
        doc._twins = count_twins(doc, cfg)
    units = select_units(doc, page, cfg, overrides)
    absorb_circle_texts(units, cfg)
    sid2unit = compute_features(units, page)
    assign_roles(units, cfg, overrides, doc._twins)
    drop_step_numbers(units, cfg, overrides)
    find_title(units, page, cfg)
    node_dim, node_h = median_node_size(units)
    build_edges(units, cfg, overrides, sid2unit, node_dim)
    assign_types(units, cfg, overrides)
    parse_texts(units, cfg)
    learned = attach_labels(units, cfg, overrides, sid2unit, node_h)
    page.learned_direction = learned
    refine_types(units, cfg, overrides)
    assign_zones(units)
    name_units(units, cfg, overrides)
    ctx = ctxmod.build_context(units, cfg)
    return units, ctx


def finish_page(units, ctx, doc_ctx, cfg, overrides):
    """What may need knowledge from other pages of the same file (address plan, VLAN table, colour key)."""
    ctxmod.resolve_addresses(units, ctx, doc_ctx, cfg, overrides)
    ctxmod.group_lags(units)
    ctxmod.type_links(units, cfg, overrides)
    security.crypto_sides(units, cfg)
    thr = cfg["review"].get("confidence_below", 0.7)
    for u in units:
        if u.role == "node" and u.conf < thr:
            u.flag("low-confidence", f"not sure this is a device (rule '{u.rule}')", "info")
        if u.role == "edge" and u.conf < thr and all(i["unit"] is not None for i in u.ends.values()):
            u.flag("low-confidence", "link endpoints were guessed from proximity", "info")
    return units


def process_page(doc, page, cfg, overrides):
    units, ctx = interpret_page(doc, page, cfg, overrides)
    page.context = ctx
    return finish_page(units, ctx, ctx, cfg, overrides)
