"""Minimal writer for synthetic .vsdx / .vdx test files (not a general Visio writer)."""
import math
import zipfile
from xml.sax.saxutils import escape

NS = 'xmlns="http://schemas.microsoft.com/office/visio/2012/main" ' \
     'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def cell(n, v, f=None):
    return f'<Cell N="{n}" V="{escape(str(v))}"' + (f' F="{escape(f, {chr(34): "&quot;"})}"' if f else "") + "/>"


class Sh:
    """One shape. Coordinates are in the parent's coordinate system (inches)."""

    def __init__(self, sid, x=0, y=0, w=1, h=1, text=None, master=None, master_shape=None, kind="Shape",
                 fill=None, line=None, pattern=None, fill_pattern=None, props=None, user=None, angle=0,
                 one_d=None, children=None, geom="rect", image=None, layer=None, rel=None, name=None, route=None,
                 text_color=None, runs=None, arrows=(0, 0), font=None):
        self.__dict__.update(locals())
        self.children = children or []

    def xml(self):
        a = f'ID="{self.sid}" Type="{"Group" if self.children else self.kind}"'
        if self.name:
            a += f' NameU="{self.name}"'
        if self.master is not None:
            a += f' Master="{self.master}"'
        if self.master_shape is not None:
            a += f' MasterShape="{self.master_shape}"'
        c = []
        if self.one_d:
            (bx, by), (ex, ey) = self.one_d
            L = math.dist((bx, by), (ex, ey))
            c += [cell("PinX", (bx + ex) / 2), cell("PinY", (by + ey) / 2), cell("Width", L), cell("Height", 0),
                  cell("LocPinX", L / 2), cell("LocPinY", 0), cell("Angle", math.atan2(ey - by, ex - bx)),
                  cell("BeginX", bx), cell("BeginY", by), cell("EndX", ex), cell("EndY", ey)]
            # route = page-coordinate waypoints of a bent connector, converted to the shape's local frame
            ang = math.atan2(ey - by, ex - bx)
            pts = [(0.0, 0.0)] + [((px - bx) * math.cos(ang) + (py - by) * math.sin(ang),
                                   -(px - bx) * math.sin(ang) + (py - by) * math.cos(ang))
                                  for px, py in (self.route or [])] + [(L, 0.0)]
            g = '<Section N="Geometry" IX="0"><Cell N="NoFill" V="1"/>' + "".join(
                f'<Row T="{"MoveTo" if i == 0 else "LineTo"}" IX="{i + 1}"><Cell N="X" V="{p[0]}"/>'
                f'<Cell N="Y" V="{p[1]}"/></Row>' for i, p in enumerate(pts)) + "</Section>"
        else:
            c += [cell("PinX", self.x), cell("PinY", self.y), cell("Angle", self.angle)]
            if self.w is not None:      # None = inherit size from the master
                c += [cell("Width", self.w), cell("Height", self.h), cell("LocPinX", self.w / 2),
                      cell("LocPinY", self.h / 2)]
            g = ""
            if self.geom == "rect" and self.w is not None:
                pts = [(0, 0), (self.w, 0), (self.w, self.h), (0, self.h), (0, 0)]
                g = '<Section N="Geometry" IX="0"><Cell N="NoFill" V="0"/>' + "".join(
                    f'<Row T="{"MoveTo" if i == 0 else "LineTo"}" IX="{i + 1}"><Cell N="X" V="{p[0]}"/>'
                    f'<Cell N="Y" V="{p[1]}"/></Row>' for i, p in enumerate(pts)) + "</Section>"
            elif self.geom == "ellipse" and self.w is not None:
                g = f'<Section N="Geometry" IX="0"><Cell N="NoFill" V="0"/><Row T="Ellipse" IX="1"><Cell N="X" V="{self.w / 2}"/>' \
                    f'<Cell N="Y" V="{self.h / 2}"/><Cell N="A" V="{self.w}"/><Cell N="B" V="{self.h / 2}"/>' \
                    f'<Cell N="C" V="{self.w / 2}"/><Cell N="D" V="{self.h}"/></Row></Section>'
            elif isinstance(self.geom, list):       # open polyline in local coords
                g = '<Section N="Geometry" IX="0"><Cell N="NoFill" V="1"/>' + "".join(
                    f'<Row T="{"MoveTo" if i == 0 else "LineTo"}" IX="{i + 1}"><Cell N="X" V="{p[0]}"/>'
                    f'<Cell N="Y" V="{p[1]}"/></Row>' for i, p in enumerate(self.geom)) + "</Section>"
        if self.fill:
            c.append(cell("FillForegnd", self.fill))
        if self.fill_pattern is not None:
            c.append(cell("FillPattern", self.fill_pattern))
        if self.line:
            c.append(cell("LineColor", self.line))
        if self.pattern is not None:
            c.append(cell("LinePattern", self.pattern))
        if self.layer is not None:
            c.append(cell("LayerMember", self.layer))
        if self.rel:
            c.append(cell("Relationships", 0, self.rel))
        if self.arrows[0]:
            c.append(cell("BeginArrow", self.arrows[0]))
        if self.arrows[1]:
            c.append(cell("EndArrow", self.arrows[1]))
        s = "".join(c)
        # character formats: row 0 = whole text (text_color), further rows = one per coloured run
        rows = []
        if self.text_color or self.font or self.runs:
            rows.append(cell("Color", self.text_color or "#000000") + (cell("Size", self.font / 72) if self.font else ""))
        for i, (_, col) in enumerate(self.runs or []):
            rows.append(cell("Color", col or "#000000"))
        if rows:
            s += '<Section N="Character">' + "".join(f'<Row IX="{i}">{r}</Row>' for i, r in enumerate(rows)) + "</Section>"
        if self.props:
            s += '<Section N="Property">' + "".join(
                f'<Row N="{k}">{cell("Value", v)}{cell("Label", k)}</Row>' for k, v in self.props.items()) + "</Section>"
        if self.user:
            s += '<Section N="User">' + "".join(
                f'<Row N="{k}">{cell("Value", v)}</Row>' for k, v in self.user.items()) + "</Section>"
        s += g
        if self.runs:
            s += "<Text>" + "".join(f'<cp IX="{i + 1}"/>{escape(t)}' for i, (t, _) in enumerate(self.runs)) + "</Text>"
        elif self.text is not None:
            s += f"<Text>{escape(self.text)}</Text>"
        if self.image:
            s += f'<ForeignData ForeignType="Bitmap"><Rel r:id="{self.image}"/></ForeignData>'
        if self.children:
            s += "<Shapes>" + "".join(ch.xml() for ch in self.children) + "</Shapes>"
        return f"<Shape {a}>{s}</Shape>"


def write_vsdx(path, masters, pages, media=None):
    """masters: [(id, name, [Sh])]; pages: [dict(name, w, h, shapes, connects, bg, back, layers)]
    media: {filename: bytes} referenced from masters as rId = filename stem."""
    media = media or {}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        ct = '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">' \
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' \
             '<Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>' \
             '<Override PartName="/visio/document.xml" ContentType="application/vnd.ms-visio.drawing.main+xml"/>' \
             '<Override PartName="/visio/pages/pages.xml" ContentType="application/vnd.ms-visio.pages+xml"/>' \
             '<Override PartName="/visio/masters/masters.xml" ContentType="application/vnd.ms-visio.masters+xml"/>'
        for i in range(len(pages)):
            ct += f'<Override PartName="/visio/pages/page{i + 1}.xml" ContentType="application/vnd.ms-visio.page+xml"/>'
        for i in range(len(masters)):
            ct += f'<Override PartName="/visio/masters/master{i + 1}.xml" ContentType="application/vnd.ms-visio.master+xml"/>'
        z.writestr("[Content_Types].xml", ct + "</Types>")
        rel = '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{}</Relationships>'
        r1 = '<Relationship Id="{}" Type="http://schemas.microsoft.com/visio/2010/relationships/{}" Target="{}"/>'
        z.writestr("_rels/.rels", rel.format(r1.format("rId1", "document", "visio/document.xml")))
        z.writestr("visio/document.xml", f'<?xml version="1.0" encoding="UTF-8"?><VisioDocument {NS}/>')
        z.writestr("visio/_rels/document.xml.rels", rel.format(
            r1.format("rId1", "masters", "masters/masters.xml") + r1.format("rId2", "pages", "pages/pages.xml")))
        ms = "".join(f'<Master ID="{mid}" NameU="{escape(name)}" Name="{escape(name)}"><Rel r:id="rId{i + 1}"/></Master>'
                     for i, (mid, name, _) in enumerate(masters))
        z.writestr("visio/masters/masters.xml", f'<?xml version="1.0" encoding="UTF-8"?><Masters {NS}>{ms}</Masters>')
        z.writestr("visio/masters/_rels/masters.xml.rels", rel.format("".join(
            r1.format(f"rId{i + 1}", "master", f"master{i + 1}.xml") for i in range(len(masters)))))
        for i, (_, _, shapes) in enumerate(masters):
            z.writestr(f"visio/masters/master{i + 1}.xml",
                       f'<?xml version="1.0" encoding="UTF-8"?><MasterContents {NS}><Shapes>'
                       + "".join(s.xml() for s in shapes) + "</Shapes></MasterContents>")
            if media:
                z.writestr(f"visio/masters/_rels/master{i + 1}.xml.rels", rel.format("".join(
                    f'<Relationship Id="{fn.split(".")[0]}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/{fn}"/>'
                    for fn in media)))
        for fn, data in media.items():
            z.writestr(f"visio/media/{fn}", data)
        ps = ""
        for i, p in enumerate(pages):
            attrs = f'ID="{i}" NameU="{escape(p["name"])}" Name="{escape(p["name"])}"'
            if p.get("bg"):
                attrs += ' Background="1"'
            if p.get("back") is not None:
                attrs += f' BackPage="{p["back"]}"'
            # a layer is a name, or (name, visible)
            layers = "".join(f'<Row IX="{j}">{cell("Name", n if isinstance(n, str) else n[0])}'
                             f'{cell("Visible", 1 if isinstance(n, str) or n[1] else 0)}</Row>' for j, n in enumerate(p.get("layers", [])))
            ps += f'<Page {attrs}><PageSheet>{cell("PageWidth", p.get("w", 11))}{cell("PageHeight", p.get("h", 8.5))}' \
                  f'<Section N="Layer">{layers}</Section></PageSheet><Rel r:id="rId{i + 1}"/></Page>'
            conns = "".join(f'<Connect FromSheet="{a}" FromCell="{b}" ToSheet="{c}" ToCell="{d}"/>'
                            for a, b, c, d in p.get("connects", []))
            if media:                   # pictures placed directly on the page
                z.writestr(f"visio/pages/_rels/page{i + 1}.xml.rels", rel.format("".join(
                    f'<Relationship Id="{fn.split(".")[0]}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/{fn}"/>'
                    for fn in media)))
            z.writestr(f"visio/pages/page{i + 1}.xml",
                       f'<?xml version="1.0" encoding="UTF-8"?><PageContents {NS}><Shapes>'
                       + "".join(s.xml() for s in p["shapes"]) + f"</Shapes><Connects>{conns}</Connects></PageContents>")
        z.writestr("visio/pages/pages.xml", f'<?xml version="1.0" encoding="UTF-8"?><Pages {NS}>{ps}</Pages>')
        z.writestr("visio/pages/_rels/pages.xml.rels", rel.format("".join(
            r1.format(f"rId{i + 1}", "page", f"page{i + 1}.xml") for i in range(len(pages)))))


VDX_SAMPLE = """<?xml version="1.0" encoding="utf-8"?>
<VisioDocument xmlns="http://schemas.microsoft.com/visio/2003/core">
 <Masters>
  <Master ID="0" NameU="Router"><Shapes><Shape ID="5" Type="Shape">
    <XForm><PinX>0.5</PinX><PinY>0.5</PinY><Width>1</Width><Height>1</Height><LocPinX>0.5</LocPinX><LocPinY>0.5</LocPinY><Angle>0</Angle></XForm>
    <Fill><FillForegnd>#00ff00</FillForegnd></Fill></Shape></Shapes></Master>
  <Master ID="2" NameU="Dynamic connector"><Shapes><Shape ID="5" Type="Shape">
    <XForm1D><BeginX>0</BeginX><BeginY>0</BeginY><EndX>1</EndX><EndY>0</EndY></XForm1D></Shape></Shapes></Master>
 </Masters>
 <Pages>
  <Page ID="0" NameU="Legacy WAN">
   <PageSheet><PageProps><PageWidth>11</PageWidth><PageHeight>8.5</PageHeight></PageProps></PageSheet>
   <Shapes>
    <Shape ID="1" Type="Shape" Master="0"><XForm><PinX>2</PinX><PinY>5</PinY></XForm><Text>rtr-wan-01</Text>
      <Prop NameU="IPAddress" ID="1"><Value Unit="STR">192.168.50.1</Value><Label>IP Address</Label></Prop></Shape>
    <Shape ID="2" Type="Shape" Master="0"><XForm><PinX>7</PinX><PinY>5</PinY></XForm></Shape>
    <Shape ID="3" Type="Shape" Master="2">
      <XForm><PinX>4.5</PinX><PinY>5</PinY><Width>4</Width><Height>0</Height><LocPinX>2</LocPinX><LocPinY>0</LocPinY><Angle>0</Angle></XForm>
      <XForm1D><BeginX>2.5</BeginX><BeginY>5</BeginY><EndX>6.5</EndX><EndY>5</EndY></XForm1D>
      <Geom IX="0"><NoFill>1</NoFill><MoveTo IX="1"><X>0</X><Y>0</Y></MoveTo><LineTo IX="2"><X>4</X><Y>0</Y></LineTo></Geom>
      <Text>172.16.0.0/30</Text></Shape>
    <Shape ID="4" Type="Shape"><XForm><PinX>7</PinX><PinY>4.2</PinY><Width>1.5</Width><Height>0.3</Height><LocPinX>0.75</LocPinX><LocPinY>0.15</LocPinY></XForm>
      <Line><LinePattern>0</LinePattern></Line><Fill><FillPattern>0</FillPattern></Fill><Text>rtr-wan-02</Text></Shape>
   </Shapes>
   <Connects><Connect FromSheet="3" FromCell="BeginX" ToSheet="1" ToCell="PinX"/><Connect FromSheet="3" FromCell="EndX" ToSheet="2" ToCell="PinX"/></Connects>
  </Page>
 </Pages>
</VisioDocument>
"""
