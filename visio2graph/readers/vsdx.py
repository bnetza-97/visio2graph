"""Reader for .vsdx / .vsdm / .vssx packages (zip of XML parts)."""
from __future__ import annotations
import hashlib
import os
import posixpath
import zipfile
import xml.etree.ElementTree as ET
from ..model import Document
from .common import INode, MasterDef, build_page, local, fnum

R_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def _rels(z, part):
    """rId -> absolute part name for the given part."""
    d, f = posixpath.split(part)
    rel_path = posixpath.join(d, "_rels", f + ".rels")
    out = {}
    if rel_path in z.namelist():
        for rel in ET.fromstring(z.read(rel_path)):
            target = rel.get("Target", "")
            if rel.get("TargetMode") == "External":
                continue
            out[rel.get("Id")] = posixpath.normpath(
                target.lstrip("/") if target.startswith("/") else posixpath.join(d, target))
    return out


def _parse_shape(el, z, rels):
    n = INode(el.get("ID"), dict(el.attrib))
    for ch in el:
        t = local(ch.tag)
        if t == "Cell":
            n.cells[ch.get("N")] = (ch.get("V"), ch.get("F"))
        elif t == "Section":
            name = ch.get("N")
            key = f"{name}:{ch.get('IX', '0')}" if name == "Geometry" else name
            rows = n.sections.setdefault(key, {})
            for c in ch:
                ct = local(c.tag)
                if ct == "Cell":
                    rows.setdefault("_", {})[c.get("N")] = c.get("V")
                elif ct == "Row":
                    rk = c.get("N") or c.get("IX") or str(len(rows))
                    row = rows.setdefault(rk, {})
                    if c.get("T"):
                        row["_T"] = c.get("T")
                    if c.get("IX"):
                        row["_IX"] = c.get("IX")
                    if c.get("Del") == "1":
                        row["_del"] = True
                    for cc in c:
                        if local(cc.tag) == "Cell":
                            v = cc.get("V")
                            if name in ("Property", "User") and cc.get("F") == "No Formula" and v in ("0", "", None):
                                v = ""          # Visio writes V="0" F="No Formula" for an empty field
                            row[cc.get("N")] = v
        elif t == "Text":
            n.text = "".join(ch.itertext())
            runs, cur = [], "0"
            if ch.text:
                runs.append((cur, ch.text))
            for sub_el in ch:
                if local(sub_el.tag) == "cp":
                    cur = sub_el.get("IX") or "0"
                elif sub_el.text:                   # <fld>value</fld>
                    runs.append((cur, sub_el.text))
                if sub_el.tail:
                    runs.append((cur, sub_el.tail))
            n.runs = runs
        elif t == "Shapes":
            n.children = [_parse_shape(s, z, rels) for s in ch if local(s.tag) == "Shape"]
        elif t == "ForeignData":
            for rel in ch:
                rid = rel.get(R_NS + "id")
                part = rels.get(rid)
                if part and part in z.namelist():
                    n.image = hashlib.sha1(z.read(part)).hexdigest()[:12]
    return n


def _shapes_of(root, z, rels):
    out, connects = [], []
    for ch in root:
        t = local(ch.tag)
        if t == "Shapes":
            out = [_parse_shape(s, z, rels) for s in ch if local(s.tag) == "Shape"]
        elif t == "Connects":
            for c in ch:
                connects.append((c.get("FromSheet"), c.get("FromCell") or "",
                                 c.get("ToSheet"), c.get("ToCell") or ""))
    return out, connects


def read_vsdx(path):
    doc = Document(path=path, name=os.path.basename(path), fmt="vsdx")
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        base = "visio"
        # --- masters
        masters = {}
        mpart = f"{base}/masters/masters.xml"
        if mpart in names:
            mrels = _rels(z, mpart)
            for m in ET.fromstring(z.read(mpart)):
                if local(m.tag) != "Master":
                    continue
                md = MasterDef(m.get("ID"), m.get("NameU") or m.get("Name") or "")
                part = None
                for ch in m:
                    if local(ch.tag) == "Rel":
                        part = mrels.get(ch.get(R_NS + "id"))
                if part and part in names:
                    md.roots, _ = _shapes_of(ET.fromstring(z.read(part)), z, _rels(z, part))
                md.index()
                masters[md.id] = md
                doc.masters.append(md.name)
        # --- pages
        ppart = f"{base}/pages/pages.xml"
        if ppart not in names:
            doc.warnings.append("no visio/pages/pages.xml in package")
            return doc
        prels = _rels(z, ppart)
        id2name, specs = {}, []
        for p in ET.fromstring(z.read(ppart)):
            if local(p.tag) != "Page":
                continue
            spec = {"name": p.get("NameU") or p.get("Name") or "", "bg": p.get("Background") == "1",
                    "back": p.get("BackPage") or "", "w": 8.5, "h": 11.0, "layers": [], "part": None}
            id2name[p.get("ID")] = spec["name"]
            for ch in p:
                t = local(ch.tag)
                if t == "PageSheet":
                    for c in ch:
                        ct = local(c.tag)
                        if ct == "Cell" and c.get("N") == "PageWidth":
                            spec["w"] = fnum(c.get("V"), 8.5)
                        elif ct == "Cell" and c.get("N") == "PageHeight":
                            spec["h"] = fnum(c.get("V"), 11.0)
                        elif ct == "Section" and c.get("N") == "Layer":
                            for row in c:
                                nm, vis = "", "1"
                                for cc in row:
                                    if cc.get("N") == "Name":
                                        nm = cc.get("V") or ""
                                    elif cc.get("N") == "Visible":
                                        vis = cc.get("V") or "1"
                                spec["layers"].append(nm)
                                if vis in ("0", "false", "FALSE"):
                                    spec.setdefault("hidden", []).append(len(spec["layers"]) - 1)
                elif t == "Rel":
                    spec["part"] = prels.get(ch.get(R_NS + "id"))
            specs.append(spec)
        for i, spec in enumerate(specs, 1):
            roots, connects = [], []
            if spec["part"] and spec["part"] in names:
                roots, connects = _shapes_of(ET.fromstring(z.read(spec["part"])), z, _rels(z, spec["part"]))
            else:
                doc.warnings.append(f"page '{spec['name']}' has no content part")
            doc.pages.append(build_page(i, spec["name"], spec["w"], spec["h"], roots, connects, masters,
                                        layers=spec["layers"], hidden_layers=spec.get("hidden"), background=spec["bg"],
                                        back_page=id2name.get(spec["back"], "")))
    return doc
