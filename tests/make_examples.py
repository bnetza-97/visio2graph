"""Example Visio diagrams used as application cases.

branch_wan   re-drawn from a published student network design (a multi-branch company: four
             sites around an Internet cloud, each device captioned with name / address / mask /
             gateway, nested department boxes, PCs joined to their switch by shared lines).
             Source picture: github.com/Trishia-M/WeConnect-Network-Design (the repository ships
             only a PNG of the drawing, so the Visio file is rebuilt here from that picture;
             positions are taken from the picture, a subset of the PCs is drawn).
cisco_ports  written for this project: the ways port names appear on links in Cisco-style
             drawings (one label per end, a pair on the connector, long/short spellings,
             port-channels, bare port numbers) with devices that mostly have no host name.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from vsdx_builder import Sh, write_vsdx   # noqa: E402

MASTERS = [
    (0, "PC", [Sh(5, 0.25, 0.25, 0.5, 0.5)]),
    (1, "Workgroup switch", [Sh(5, 0.23, 0.07, 0.46, 0.14)]),
    (2, "Router", [Sh(5, 0.43, 0.12, 0.86, 0.24)]),
    (3, "Cloud", [Sh(5, 0.87, 0.42, 1.74, 0.84)]),
    (4, "Firewall", [Sh(5, 0.45, 0.38, 0.9, 0.76)]),
    (5, "Server", [Sh(5, 0.1, 0.2, 0.2, 0.4)]),
    (6, "Dynamic connector", [Sh(5, one_d=((0, 0), (1, 0)))]),
    (7, "Multilayer switch", [Sh(5, 0.4, 0.4, 0.8, 0.8)]),
    (8, "Access point", [Sh(5, 0.3, 0.3, 0.6, 0.6)]),
]
PC, SW, RTR, CLOUD, FW, SRV, CONN, L3, AP = range(9)


class Page:
    """Builds shapes from picture coordinates (pixels, y down, 100 px = 1 inch)."""

    # sloppiness, set by tests: move every loose text by up to `jitter` px, pull line ends back by up to
    # `jitter` px and drop the glue of a share `unglue` of the line ends
    jitter, unglue, rng = 0, 0.0, None

    def __init__(self, w_px, h_px):
        self.w, self.h = w_px / 100, h_px / 100
        self.shapes, self.connects, self.n = [], [], 0
        self.geo, self.ends = {}, {}

    def P(self, x, y):
        return x / 100, self.h - y / 100

    def sid(self):
        self.n += 1
        return self.n

    def dev(self, master, x, y, text=None, size=None, **kw):
        s = self.sid()
        self.shapes.append(Sh(s, *self.P(x, y), None, None, master=master, geom=None, text=text, **kw))
        if size:
            self.geo[s] = (x, y, size[0], size[1])
        return s

    def text(self, x, y, text=None, w=None, color=None, runs=None):
        """Loose text box. runs = [(line, colour)] for a block whose lines have different colours."""
        s = self.sid()
        if runs:
            text = "\n".join(t for t, _ in runs)
            runs = [(t + ("\n" if i < len(runs) - 1 else ""), c) for i, (t, c) in enumerate(runs)]
        lines = text.split("\n")
        w = w or max(40, 7.5 * max(len(l) for l in lines))
        if self.jitter:
            x, y = x + self.rng.uniform(-self.jitter, self.jitter), y + self.rng.uniform(-self.jitter, self.jitter)
        self.shapes.append(Sh(s, *self.P(x, y), w / 100, 0.16 * len(lines), text=None if runs else text, runs=runs,
                              text_color=color, pattern=0, fill_pattern=0, geom=None))
        return s

    def bubble(self, x, y, label, r=15, master=None):
        s = self.sid()
        self.shapes.append(Sh(s, *self.P(x, y), 2 * r / 100, 2 * r / 100, text=label, geom="ellipse", master=master))
        self.geo[s] = (x, y, 2 * r, 2 * r)
        return s

    def edge_point(self, a, toward, gap=0):
        """Where a line from symbol a towards a point leaves the symbol (+gap px beyond its edge)."""
        x, y, w, h = self.geo[a]
        dx, dy = toward[0] - x, toward[1] - y
        k = min((w / 2) / abs(dx) if dx else 1e9, (h / 2) / abs(dy) if dy else 1e9)
        L = (dx * dx + dy * dy) ** 0.5 or 1
        return x + dx * k + dx / L * gap, y + dy * k + dy / L * gap

    def link(self, a, b, glue=(True, True), gap=(0, 0), shift=(0, 0), **kw):
        """Straight line between two registered symbols; glue / gap make it tidy or sloppy."""
        ca, cb = self.geo[a][:2], self.geo[b][:2]
        ca, cb = (ca[0] + shift[0], ca[1] + shift[1]), (cb[0] + shift[0], cb[1] + shift[1])
        if self.jitter or self.unglue:
            glue = tuple(g and self.rng.random() >= self.unglue for g in glue)
            gap = tuple(gp + (self.rng.uniform(0, self.jitter) if not g else 0) for gp, g in zip(gap, glue))
        pa, pb = self.edge_point(a, cb, gap[0]), self.edge_point(b, ca, gap[1])
        pa, pb = (pa[0] + shift[0], pa[1] + shift[1]), (pb[0] + shift[0], pb[1] + shift[1])
        s = self.line([pa, pb], glue=(a if glue[0] else None, b if glue[1] else None), **kw)
        self.ends[s] = (pa, pb)
        return s

    def end_label(self, ln, end, text=None, dist=42, off=13, **kw):
        """Loose text near one end of a line: dist px along the line, off px to its side."""
        pa, pb = self.ends[ln]
        p, q = (pa, pb) if end == "a" else (pb, pa)
        L = ((q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2) ** 0.5 or 1
        ux, uy = (q[0] - p[0]) / L, (q[1] - p[1]) / L
        return self.text(p[0] + ux * dist - uy * off, p[1] + uy * dist + ux * off, text, **kw)

    def mid_label(self, ln, text=None, off=0, **kw):
        pa, pb = self.ends[ln]
        L = ((pb[0] - pa[0]) ** 2 + (pb[1] - pa[1]) ** 2) ** 0.5 or 1
        return self.text((pa[0] + pb[0]) / 2 - (pb[1] - pa[1]) / L * off, (pa[1] + pb[1]) / 2 + (pb[0] - pa[0]) / L * off, text, **kw)

    def box(self, x0, y0, x1, y1, text=None, line=None, fill=None, fill_pattern=0, runs=None, **kw):
        s = self.sid()
        cx, cy = self.P((x0 + x1) / 2, (y0 + y1) / 2)
        if runs:
            runs = [(t + ("\n" if i < len(runs) - 1 else ""), c) for i, (t, c) in enumerate(runs)]
        self.shapes.insert(0, Sh(s, cx, cy, (x1 - x0) / 100, (y1 - y0) / 100, text=text, line=line, fill=fill, runs=runs,
                                 fill_pattern=None if fill else fill_pattern, **kw))
        self.geo[s] = ((x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0)
        return s

    def line(self, pts, glue=(None, None), text=None, master=None, pattern=None, color=None, arrows=(0, 0)):
        s = self.sid()
        pp = [self.P(*p) for p in pts]
        self.ends[s] = (pts[0], pts[-1])
        self.shapes.append(Sh(s, master=master, one_d=(pp[0], pp[-1]), route=pp[1:-1], text=text, pattern=pattern,
                              line=color, arrows=arrows))
        for cell, target in zip(("BeginX", "EndX"), glue):
            if target:
                self.connects.append((s, cell, target, "PinX"))
        return s


def cap(name, ip, mask, gw):
    return f"{name}\n{ip}\n{mask}\nGateway:{gw}"


def branch_wan(path):
    p = Page(2054, 1780)
    t = {"devices": {}, "zones": {}}
    M28, M27 = "255.255.255.240", "255.255.255.224"

    def add(name, ip, zone, kind):
        t["devices"][name] = {"ip": ip, "zone": zone, "type": kind}

    # ---- site boxes (plain rectangles, no fill) with their title blocks as loose text
    p.box(100, 95, 730, 812)
    p.text(617, 528, "CAPE TOWN\n10.93.2.0/28\n255.255.255.240")
    p.box(836, 108, 1613, 616)
    p.text(1200, 570, "FREE STATE\n10.93.3.0/28\n255.255.255.240")
    p.box(1178, 687, 1918, 1268)
    p.text(1546, 760, "EASTERN CAPE\n10.93.4.0/28\n255.255.255.240")
    p.box(122, 875, 1014, 1700)
    p.text(285, 1030, "GAUTENG\n10.93.1.0/27\n255.255.255.224")
    p.box(143, 1077, 538, 1370, line="#7030a0")
    p.text(410, 1277, "IT DEPARTMENT")
    p.box(140, 1403, 472, 1685, line="#00b0f0")
    p.text(368, 1493, "HR DEPARTMENT")
    p.box(607, 1403, 999, 1685, line="#ff0000")
    p.text(744, 1496, "PROCUREMENT\nDEPARTMENT")
    t["zones"] = {"CAPE TOWN": "10.93.2.0/28", "FREE STATE": "10.93.3.0/28", "EASTERN CAPE": "10.93.4.0/28",
                  "GAUTENG": "10.93.1.0/27", "IT DEPARTMENT": None, "HR DEPARTMENT": None, "PROCUREMENT": None}
    cloud = p.dev(CLOUD, 866, 710, text="INTERNET")

    # ---- Cape Town: captions float ABOVE the PCs, below the router; PCs meet the switch on a shared line
    ct = {}
    for name, ip, x, y, cx, cy in (("CT-PC1", "10.93.2.5", 268, 195, 265, 140), ("CT-PC2", "10.93.2.6", 428, 195, 427, 140),
                                   ("CT-PC3", "10.93.2.7", 598, 195, 600, 143), ("CT-PC4", "10.93.2.8", 170, 300, 168, 247)):
        ct[name] = p.dev(PC, x, y)
        p.text(cx, cy, cap(name, ip, M28, "10.93.2.1"))
        add(name, ip, "CAPE TOWN", "client")
    ct["CT-PC5"] = p.dev(PC, 170, 478)
    p.text(163, 546, cap("CT-PC5", "10.93.2.9", M28, "10.93.2.1"))
    add("CT-PC5", "10.93.2.9", "CAPE TOWN", "client")
    ct_sw = p.dev(SW, 497, 431)
    p.text(452, 381, cap("CT-SW1", "10.93.2.2", M28, "10.93.2.1"))
    add("CT-SW1", "10.93.2.2", "CAPE TOWN", "switch")
    ct_r = p.dev(RTR, 455, 722)
    p.text(455, 768, cap("CT-R1", "10.93.2.1", M28, "10.93.2.1"))
    add("CT-R1", "10.93.2.1", "CAPE TOWN", "router")
    p.line([(172, 432), (600, 432)])                               # the shared line, drawn through the switch
    p.line([(172, 325), (172, 432)], glue=(ct["CT-PC4"], None))
    p.line([(270, 220), (270, 432)], glue=(ct["CT-PC1"], None))
    p.line([(431, 220), (431, 432)], glue=(ct["CT-PC2"], None))
    p.line([(600, 220), (600, 432)])                               # not glued at all
    p.line([(196, 478), (497, 478), (497, 438)], glue=(ct["CT-PC5"], ct_sw), master=CONN)
    p.line([(456, 438), (456, 710)], glue=(None, ct_r))            # starts on the shared line
    p.line([(498, 712), (780, 712)], glue=(ct_r, cloud), master=CONN)

    # ---- Free State: tidy, everything glued, captions above
    fs = {}
    for name, ip, x, y, cx, cy in (("FS-PC1", "10.93.3.5", 1045, 205, 1045, 152), ("FS-PC2", "10.93.3.6", 1232, 205, 1250, 156),
                                   ("FS-PC3", "10.93.3.7", 1437, 205, 1455, 160)):
        fs[name] = p.dev(PC, x, y)
        p.text(cx, cy, cap(name, ip, M28, "10.93.3.1"))
        add(name, ip, "FREE STATE", "client")
    fs_sw = p.dev(SW, 1132, 431)
    p.text(1306, 406, cap("FS-SW1", "10.93.3.2", M28, "10.93.3.1"))
    add("FS-SW1", "10.93.3.2", "FREE STATE", "switch")
    fs_r = p.dev(RTR, 897, 527)
    p.text(904, 468, cap("FS-R1", "10.93.3.1", M28, "10.93.3.1"))
    add("FS-R1", "10.93.3.1", "FREE STATE", "router")
    for name, x in (("FS-PC1", 1048), ("FS-PC2", 1234), ("FS-PC3", 1438)):
        p.line([(x, 230), (x, 431), (1155, 431)], glue=(fs[name], fs_sw), master=CONN)
    p.line([(1132, 438), (1132, 529), (940, 529)], glue=(fs_sw, fs_r), master=CONN)
    p.line([(872, 540), (872, 668)], glue=(fs_r, cloud), master=CONN)

    # ---- Eastern Cape: captions BELOW the PCs
    ec = {}
    ec_sw = p.dev(SW, 1458, 990)
    p.text(1461, 958, cap("EC-SW1", "10.93.4.2", M28, "10.93.4.1"))
    add("EC-SW1", "10.93.4.2", "EASTERN CAPE", "switch")
    ec_r = p.dev(RTR, 1255, 767)
    p.text(1255, 805, cap("EC-R1", "10.93.4.1", M28, "10.93.4.1"))
    add("EC-R1", "10.93.4.1", "EASTERN CAPE", "router")
    for name, ip, x, y in (("EC-PC1", "10.93.4.5", 1364, 1165), ("EC-PC2", "10.93.4.6", 1597, 1168), ("EC-PC5", "10.93.4.9", 1795, 1160)):
        ec[name] = p.dev(PC, x, y)
        p.text(x - 5, y + 62, cap(name, ip, M28, "10.93.4.1"))
        add(name, ip, "EASTERN CAPE", "client")
        p.line([(x, y - 25), (x, 1138 if name == "EC-PC5" else 992), (1458, 1138 if name == "EC-PC5" else 992)][: 3],
               glue=(ec[name], ec_sw if name != "EC-PC5" else None), master=CONN)
    p.line([(1458, 997), (1458, 1138)], glue=(ec_sw, None))        # drop from the switch; EC-PC5's line meets its tip
    p.line([(1298, 767), (1458, 767), (1458, 983)], glue=(ec_r, ec_sw), master=CONN)
    p.line([(950, 710), (1255, 710), (1255, 755)], glue=(cloud, ec_r), master=CONN)

    # ---- Gauteng: router, firewall, two switches, servers, three department boxes
    g_r = p.dev(RTR, 935, 920)
    p.text(980, 955, "R1-GAUTENG\n10.93.1.1/27\n255.255.255.224")
    add("R1-GAUTENG", "10.93.1.1", "GAUTENG", "router")
    fw = p.dev(FW, 812, 1015)
    p.text(896, 1037, cap("FW1", "10.93.1.6", M27, "10.93.1.1"))
    add("FW1", "10.93.1.6", "GAUTENG", "firewall")
    sw2 = p.dev(SW, 880, 1236)
    p.text(905, 1208, cap("SW2-GAUTENG", "10.93.1.5", M27, "10.93.1.1"))
    add("SW2-GAUTENG", "10.93.1.5", "GAUTENG", "switch")
    sw1 = p.dev(SW, 581, 1310)
    p.text(614, 1285, cap("SW1-GAUTENG", "10.93.1.4", M27, "10.93.1.1"))
    add("SW1-GAUTENG", "10.93.1.4", "GAUTENG", "switch")
    dc = p.dev(SRV, 755, 1305, text=cap("UBUNTU-DC1", "10.93.1.2", M27, "10.93.1.1"))     # caption is the shape's own text
    add("UBUNTU-DC1", "10.93.1.2", "GAUTENG", "server")
    fsrv = p.dev(SRV, 913, 1305, text=cap("UBUNTU-FS1", "10.93.1.3", M27, "10.93.1.1"))
    add("UBUNTU-FS1", "10.93.1.3", "GAUTENG", "server")
    p.line([(866, 752), (866, 920), (892, 920)], glue=(cloud, g_r), master=CONN)
    p.line([(935, 932), (935, 1015), (857, 1015)], glue=(g_r, fw), master=CONN)
    p.line([(812, 1053), (812, 1236), (857, 1236)], glue=(fw, sw2), master=CONN)
    p.line([(767, 1015), (581, 1015), (581, 1303)], glue=(fw, sw1), master=CONN)
    p.line([(755, 1285), (755, 1237), (857, 1237)], glue=(dc, sw2), master=CONN)
    p.line([(913, 1285), (913, 1238), (903, 1238)], glue=(fsrv, sw2), master=CONN)
    for name, ip, x, y, zone in (("IT-PC1", "10.93.1.10", 211, 1138, "IT DEPARTMENT"), ("IT-PC2", "10.93.1.11", 330, 1138, "IT DEPARTMENT"),
                                 ("IT-PC3", "10.93.1.12", 466, 1138, "IT DEPARTMENT"), ("HR-PC1", "10.93.1.15", 176, 1435, "HR DEPARTMENT"),
                                 ("HR-PC3", "10.93.1.17", 176, 1608, "HR DEPARTMENT"), ("PROC-PC1", "10.93.1.20", 664, 1610, "PROCUREMENT"),
                                 ("PROC-PC5", "10.93.1.24", 948, 1432, "PROCUREMENT")):
        s = p.dev(PC, x, y)
        above = name.startswith("IT")
        p.text(x + (48 if above else 0), y - 38 if above else y + 62, cap(name, ip, M27, "10.93.1.1"), w=110)
        add(name, ip, zone, "client")
        p.line([(x + 26, y), (560, y), (560, 1310)] if x < 581 else [(x - 26, y), (600, y), (600, 1310)],
               glue=(s, sw1), master=CONN)
    write_vsdx(path, MASTERS, [{"name": "WAN design", "w": p.w, "h": p.h, "shapes": p.shapes, "connects": p.connects}])
    return t


def cisco_ports(path):
    """Two pages of the same small campus, drawn the way port-labelled Cisco diagrams usually are."""
    p = Page(1400, 900)
    core1 = p.dev(L3, 450, 200)                       # no host names on the core pair, only loopbacks
    core2 = p.dev(L3, 950, 200)
    p.text(450, 135, "Lo0 10.0.0.1")
    p.text(950, 135, "Lo0 10.0.0.2")
    # two parallel links forming a port-channel, each end labelled, plus the bundle name between them
    p.line([(492, 185), (908, 185)], glue=(core1, core2), master=CONN)
    p.line([(492, 215), (908, 215)], glue=(core1, core2), master=CONN)
    p.text(535, 172, "Te1/1/1")
    p.text(865, 172, "Te1/1/1")
    p.text(535, 229, "Te1/1/2")
    p.text(865, 229, "Te1/1/2")
    p.text(700, 200, "Po1")
    dist1 = p.dev(SW, 300, 480, text="DSW-A")
    dist2 = p.dev(SW, 1100, 480, text="DSW-B")
    # pair of port names written on the connector itself, in reading order
    p.line([(430, 240), (310, 472)], glue=(core1, dist1), master=CONN, text="Gi1/0/1 - Gi0/1")
    p.line([(970, 240), (1090, 472)], glue=(core2, dist2), master=CONN, text="Gi1/0/1 - Gi0/1")
    # cross links: unglued plain lines, short single-letter spellings next to each end
    p.line([(480, 240), (1080, 470)])
    p.text(520, 268, "G1/0/2")
    p.text(1030, 440, "G0/2")
    p.line([(920, 240), (322, 470)])
    p.text(885, 268, "G1/0/2")
    p.text(372, 440, "G0/2")
    # access layer: nameless switches, long spellings, a dashed uplink, bare port numbers on a third-party switch
    acc = [p.dev(SW, x, 720) for x in (150, 450, 950, 1250)]
    p.line([(285, 487), (160, 713)], glue=(dist1, acc[0]), master=CONN)
    p.text(248, 520, "FastEthernet0/1")
    p.text(155, 690, "GigabitEthernet0/1")
    p.line([(315, 487), (440, 713)], glue=(dist1, acc[1]), master=CONN)
    p.text(370, 520, "Fa0/2")
    p.text(470, 690, "Gi0/1")
    p.line([(1085, 487), (960, 713)], glue=(dist2, acc[2]), master=CONN, pattern=2)
    p.text(1040, 520, "Fa0/1")
    p.text(940, 690, "1/1/1")
    p.line([(1115, 487), (1240, 713)], glue=(dist2, acc[3]), master=CONN)
    p.text(1170, 520, "Fa0/2")
    p.text(1275, 690, "Gi0/1")
    p.text(1250, 760, "192.168.40.2")                 # a device known only by its address
    ap = p.dev(AP, 150, 840)
    p.line([(150, 727), (150, 812)], glue=(acc[0], ap), master=CONN, text="Gi0/5")       # one name only: stays on the link
    p.text(700, 60, "Campus core - physical", w=260)

    # second page: the same distribution switch drawn again, port names spelled differently
    q = Page(900, 500)
    d1 = q.dev(SW, 250, 250, text="dsw-a")
    srv = q.dev(SRV, 650, 250, text="esx01")
    q.line([(273, 250), (640, 250)], glue=(d1, srv), master=CONN)
    q.text(330, 236, "GigabitEthernet0/10")
    q.text(590, 236, "vmnic0")
    core = q.dev(L3, 250, 90)
    q.text(340, 90, "10.0.0.1")
    q.line([(250, 130), (250, 243)], glue=(core, d1), master=CONN)
    q.text(205, 150, "Gig1/0/1")
    q.text(170, 222, "GigabitEthernet0/1")
    write_vsdx(path, MASTERS, [{"name": "Core", "w": p.w, "h": p.h, "shapes": p.shapes, "connects": p.connects},
                               {"name": "Server access", "w": q.w, "h": q.h, "shapes": q.shapes, "connects": q.connects}])


def build(outdir):
    os.makedirs(outdir, exist_ok=True)
    truth = branch_wan(os.path.join(outdir, "branch_wan.vsdx"))
    cisco_ports(os.path.join(outdir, "cisco_ports.vsdx"))
    return truth


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "examples", "diagrams")
    build(out)
    print(os.path.abspath(out))
