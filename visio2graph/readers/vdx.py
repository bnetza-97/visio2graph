"""Reader for the legacy single-file XML format (.vdx / .vsx / .vtx, Visio 2003-2010)."""
from __future__ import annotations
import hashlib
import os
import xml.etree.ElementTree as ET
from ..model import Document
from .common import INode, MasterDef, build_page, local, fnum

_SECTION_TAGS = {"Prop": "Property", "User": "User", "Hyperlink": "Hyperlink"}
_SKIP = {"Connection", "Control", "Para", "Tabs", "Scratch", "Act", "Field",
         "Icon", "Data1", "Data2", "Data3", "SmartTagDef"}


def _parse_shape(el):
    n = INode(el.get("ID"), dict(el.attrib))
    for ch in el:
        t = local(ch.tag)
        if t == "Shapes":
            n.children = [_parse_shape(s) for s in ch if local(s.tag) == "Shape"]
        elif t == "Text":
            n.text = "".join(ch.itertext())
            runs, cur = [], "0"
            if ch.text:
                runs.append((cur, ch.text))
            for sub_el in ch:
                if local(sub_el.tag) == "cp":
                    cur = sub_el.get("IX") or "0"
                elif sub_el.text:
                    runs.append((cur, sub_el.text))
                if sub_el.tail:
                    runs.append((cur, sub_el.tail))
            n.runs = runs
        elif t == "Char":
            row = n.sections.setdefault("Character", {}).setdefault(ch.get("IX") or "0", {})
            for c in ch:
                row[local(c.tag)] = c.text
        elif t in _SECTION_TAGS:
            rk = ch.get("NameU") or ch.get("Name") or ch.get("ID") or str(len(n.sections))
            row = n.sections.setdefault(_SECTION_TAGS[t], {}).setdefault(rk, {})
            if ch.get("Del") == "1":
                row["_del"] = True
            for c in ch:
                row[local(c.tag)] = c.text
        elif t == "Geom":
            rows = n.sections.setdefault(f"Geometry:{ch.get('IX', '0')}", {})
            for c in ch:
                ct = local(c.tag)
                if len(c) == 0:
                    rows.setdefault("_", {})[ct] = c.text
                else:
                    row = rows.setdefault(c.get("IX") or str(len(rows)), {})
                    row["_T"], row["_IX"] = ct, c.get("IX")
                    if c.get("Del") == "1":
                        row["_del"] = True
                    for cc in c:
                        row[local(cc.tag)] = cc.text
        elif t == "ForeignData":
            n.image = hashlib.sha1((ch.text or "").encode()).hexdigest()[:12]
        elif t in _SKIP:
            continue
        else:   # XForm, XForm1D, Line, Fill, LayerMem, Misc, ... -> flat cells
            for c in ch:
                if len(c) == 0:
                    n.cells[local(c.tag)] = (c.text, c.get("F"))
    return n


def _child(el, name):
    for ch in el:
        if local(ch.tag) == name:
            return ch
    return None


def read_vdx(path):
    doc = Document(path=path, name=os.path.basename(path), fmt="vdx")
    root = ET.parse(path).getroot()
    masters = {}
    mroot = _child(root, "Masters")
    if mroot is not None:
        for m in mroot:
            if local(m.tag) != "Master":
                continue
            md = MasterDef(m.get("ID"), m.get("NameU") or m.get("Name") or "")
            shapes = _child(m, "Shapes")
            if shapes is not None:
                md.roots = [_parse_shape(s) for s in shapes if local(s.tag) == "Shape"]
            md.index()
            masters[md.id] = md
            doc.masters.append(md.name)
    proot = _child(root, "Pages")
    pages = [p for p in (proot if proot is not None else []) if local(p.tag) == "Page"]
    id2name = {p.get("ID"): p.get("NameU") or p.get("Name") or "" for p in pages}
    for i, p in enumerate(pages, 1):
        w, h, layers = 8.5, 11.0, []
        sheet = _child(p, "PageSheet")
        if sheet is not None:
            for ch in sheet:
                t = local(ch.tag)
                if t == "PageProps":
                    for c in ch:
                        if local(c.tag) == "PageWidth":
                            w = fnum(c.text, w)
                        elif local(c.tag) == "PageHeight":
                            h = fnum(c.text, h)
                elif t == "Layer":
                    nm = _child(ch, "Name")
                    layers.append(nm.text if nm is not None and nm.text else "")
        shapes, conns = _child(p, "Shapes"), _child(p, "Connects")
        roots = [_parse_shape(s) for s in shapes if local(s.tag) == "Shape"] if shapes is not None else []
        connects = [(c.get("FromSheet"), c.get("FromCell") or "", c.get("ToSheet"), c.get("ToCell") or "")
                    for c in (conns if conns is not None else [])]
        doc.pages.append(build_page(i, id2name[p.get("ID")], w, h, roots, connects, masters, layers=layers,
                                    background=p.get("Background") == "1",
                                    back_page=id2name.get(p.get("BackPage") or "", "")))
    return doc
