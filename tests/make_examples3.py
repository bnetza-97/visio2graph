"""Example drawings with a known right answer for three harder situations:

  bubble_campus   uplinks that are NOT drawn: numbered / lettered circles beside the devices stand for them
  crypto_sites    L2 / L3 crypto gateways (one black interface, up to three red ones) between red and black networks
  mixed_styles    the same small network drawn in every way people draw: stencils, plain boxes, circles, pictures,
                  grouped symbols, curved and plain lines, arrows, callouts, Visio containers, a hidden layer

Each builder writes a .vsdx and returns the truth as plain data.  python make_examples3.py [outdir]
"""
import os
import random
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(__file__))
from vsdx_builder import Sh, write_vsdx          # noqa: E402
from make_examples import Page                    # noqa: E402

M = [
    (0, "Router", [Sh(5, 0.3, 0.3, 0.6, 0.6)]), (1, "Multilayer switch", [Sh(5, 1.6, 0.3, 3.2, 0.6)]),
    (2, "Workgroup Switch", [Sh(5, 0.3, 0.3, 0.6, 0.6)]), (3, "Firewall", [Sh(5, 0.3, 0.3, 0.6, 0.6)]),
    (4, "Server", [Sh(5, 0.25, 0.3, 0.5, 0.6)]), (5, "Cloud", [Sh(5, 0.45, 0.3, 0.9, 0.6)]),
    (6, "Dynamic connector", [Sh(5, one_d=((0, 0), (1, 0)))]),
    (7, "On-page reference", [Sh(5, 0.15, 0.15, 0.3, 0.3, geom="ellipse")]),
    (8, "Off-page reference", [Sh(5, 0.17, 0.17, 0.34, 0.34, geom="ellipse")]),
    (9, "PC", [Sh(5, 0.25, 0.25, 0.5, 0.5)]), (10, "File server", [Sh(5, 0.25, 0.3, 0.5, 0.6)]),
]
RTR, CORE, L2, FW, SRV, CLOUD, CONN, ONPAGE, OFFPAGE, PC, NAS = range(11)
SIZE = {RTR: (60, 60), CORE: (320, 60), L2: (60, 60), FW: (60, 60), SRV: (50, 60), CLOUD: (90, 60), PC: (50, 50), NAS: (50, 60)}
R = 15          # bubble radius, px


def _pages(path, masters, pages, **kw):
    write_vsdx(path, masters, [{"name": n, "w": p.w, "h": p.h, "shapes": p.shapes, "connects": p.connects,
                                **(extra or {})} for n, p, extra in pages], **kw)


# ============================================================================================ bubbles
def bubble_campus(path, jitter=0, seed=0):
    """Two cores, six access switches, firewalls, servers. Only the core-core link and the ISP link are drawn;
    every other connection is a pair (or trio) of bubbles placed beside the devices."""
    rng = random.Random(seed)
    Page.jitter, Page.unglue, Page.rng = jitter, 0.0, rng
    p, q = Page(1700, 1050), Page(1200, 620)
    truth = {"links": [], "unmatched": ["Z9"]}

    def j(v):                       # bubbles are not placed precisely either
        return v + (rng.uniform(-jitter, jitter) / 3 if jitter else 0)

    def bubble(pg, dev, side, k, label, port, style="beside", gap=2, lab_side=None, n=4):
        """A bubble at one side of a device. side: top/bottom/left/right, k = position along that side (0..n-1).
        style: beside | stub | corner | overlay | group | onpage | offpage."""
        x, y, w, h = pg.geo[dev]
        step = w / n if side in ("top", "bottom") else h / max(n, 1)
        along = (-w / 2 + step * (k + 0.5)) if side in ("top", "bottom") else (-h / 2 + step * (k + 0.5))
        d = (h / 2 if side in ("top", "bottom") else w / 2) + R + gap
        if style == "stub":
            d += 55
        if style == "corner":
            d -= R + gap
        bx, by = {"top": (x + along, y - d), "bottom": (x + along, y + d), "left": (x - d, y + along), "right": (x + d, y + along)}[side]
        bx, by = j(bx), j(by)
        if style == "overlay":                                   # empty circle, separate text box on top
            s = pg.sid()
            pg.shapes.append(Sh(s, *pg.P(bx, by), 2 * R / 100, 2 * R / 100, geom="ellipse"))
            t = pg.sid()
            pg.shapes.append(Sh(t, *pg.P(bx + 1, by - 1), 0.22, 0.16, text=label, fill_pattern=0, pattern=0))
        elif style == "group":                                   # circle and text grouped
            s = pg.sid()
            c1, c2 = pg.sid(), pg.sid()
            pg.shapes.append(Sh(s, *pg.P(bx, by), 2 * R / 100, 2 * R / 100, geom=None, children=[
                Sh(c1, R / 100, R / 100, 2 * R / 100, 2 * R / 100, geom="ellipse"),
                Sh(c2, R / 100, R / 100, 0.22, 0.16, text=label, fill_pattern=0, pattern=0)]))
        else:
            s = pg.bubble(bx, by, label, r=R, master={"onpage": ONPAGE, "offpage": OFFPAGE}.get(style))
        pg.geo[s] = (bx, by, 2 * R, 2 * R)
        if style == "stub":
            ln = pg.line([pg.edge_point(dev, (bx, by)), pg.edge_point(s, (x, y))])
            pg.ends[ln] = (pg.edge_point(dev, (bx, by)), (bx, by))
        if port:
            ls = lab_side or side
            tw = max(40, 7.5 * len(port))
            off = {"top": (0, -R - 12), "bottom": (0, R + 12), "left": (-R - tw / 2 - 4, 0), "right": (R + tw / 2 + 4, 0)}[ls]
            if style == "stub":                                  # written along the stub, next to the device
                sx = -1 if ls == "left" else 1
                off = {"top": (sx * (tw / 2 + 6), 40), "bottom": (sx * (tw / 2 + 6), -40), "left": (40, -12), "right": (-40, -12)}[side]
            pg.text(bx + off[0], by + off[1], port, w=tw)
        return s

    def pair(label, a, b, pa, pb):
        truth["links"].append((a, pa, b, pb, label))

    # ---------------- page 1
    core1 = p.dev(CORE, 520, 260, text="core-1", size=SIZE[CORE])
    core2 = p.dev(CORE, 1180, 260, text="core-2", size=SIZE[CORE])
    ln = p.link(core1, core2, master=CONN)
    p.end_label(ln, "a", "Te1/1/1", dist=50, off=-13)
    p.end_label(ln, "b", "Te1/1/1", dist=50, off=13)
    truth["links"].append(("core-1", "Te1/1/1", "core-2", "Te1/1/1", None))
    fw1 = p.dev(FW, 130, 260, text="fw-1", size=SIZE[FW])
    fw2 = p.dev(FW, 1570, 260, text="fw-2", size=SIZE[FW])
    mgmt = p.dev(L2, 850, 470, text="mgmt-sw", size=SIZE[L2])
    nas = p.dev(NAS, 1570, 470, text="nas-1", size=SIZE[NAS])
    asw = [p.dev(L2, 180 + 270 * i, 700, text=f"asw-0{i + 1}", size=SIZE[L2]) for i in range(6)]
    srv = [p.dev(SRV, 110 + 140 * i, 930, text=f"srv-{i + 1}", size=SIZE[SRV]) for i in range(2)]
    styles = ["beside", "stub", "corner", "overlay", "group", "onpage"]
    # core side: numbers on core-1, letters on core-2 (bottom and top rows), each with its port written next to it
    for i in range(6):
        num, let = str(i + 1), "ABCDEF"[i]
        side, k = ("bottom", i) if i < 3 else ("top", i - 2)
        bubble(p, core1, side, k, num, f"Te1/0/{i + 1}")
        bubble(p, core2, side, k, let, f"Te1/0/{i + 1}")
        st = styles[i]
        bubble(p, asw[i], "top", 0, num, "Te1/1/1", style=st, n=2, lab_side="left", gap=3)
        bubble(p, asw[i], "top", 1, let, "Te1/1/2", style="beside" if st in ("overlay", "group") else st, n=2, lab_side="right", gap=3)
        pair(num, "core-1", f"asw-0{i + 1}", f"Te1/0/{i + 1}", "Te1/1/1")
        pair(let, "core-2", f"asw-0{i + 1}", f"Te1/0/{i + 1}", "Te1/1/2")
    # lower case is something else than upper case: firewalls use "a" / "b"
    bubble(p, fw1, "right", 0, "a", "eth1", n=1, lab_side="top")
    bubble(p, core1, "left", 0, "a", "Gi1/0/47", n=1, lab_side="top")
    bubble(p, fw2, "left", 0, "b", "eth1", n=1, lab_side="top")
    bubble(p, core2, "right", 0, "b", "Gi1/0/47", n=1, lab_side="top")
    pair("a", "fw-1", "core-1", "eth1", "Gi1/0/47")
    pair("b", "fw-2", "core-2", "eth1", "Gi1/0/47")
    # three bubbles with the same content: the management switch hangs on both cores
    bubble(p, core1, "bottom", 3, "M", "Gi1/0/48")
    bubble(p, core2, "bottom", 3, "M", "Gi1/0/48")
    bubble(p, mgmt, "top", 0, "M", "Gi0/1", n=1, lab_side="right")
    truth["links"] += [("core-1", "Gi1/0/48", "core-2", "Gi1/0/48", "M"), ("core-1", "Gi1/0/48", "mgmt-sw", "Gi0/1", "M"),
                       ("core-2", "Gi1/0/48", "mgmt-sw", "Gi0/1", "M")]
    # letters and digits combined
    bubble(p, asw[0], "bottom", 0, "S1", "Gi1/0/1", n=2, lab_side="left", gap=3)
    bubble(p, asw[0], "bottom", 1, "S2", "Gi1/0/2", n=2, lab_side="right", gap=3)
    bubble(p, srv[0], "top", 0, "S1", "eth0", n=1, lab_side="left", gap=3)
    bubble(p, srv[1], "top", 0, "S2", "eth0", n=1, lab_side="right", gap=3)
    pair("S1", "asw-01", "srv-1", "Gi1/0/1", "eth0")
    pair("S2", "asw-01", "srv-2", "Gi1/0/2", "eth0")
    bubble(p, core2, "top", 0, "x7", "Te1/0/7")
    bubble(p, nas, "top", 0, "x7", "e0a", n=1, lab_side="right", gap=3)
    pair("x7", "core-2", "nas-1", "Te1/0/7", "e0a")
    # to the other page
    bubble(p, core1, "top", 0, "W1", "Te1/0/24", style="offpage")
    p.text(1500, 60, "Uplinks are not drawn.\nSame number / letter = one cable.", w=230)

    # ---------------- page 2: numbering starts again
    wan = q.dev(RTR, 330, 320, text="wan-rtr", size=SIZE[RTR])
    isp = q.dev(CLOUD, 330, 110, text="ISP", size=SIZE[CLOUD])
    q.link(wan, isp, master=CONN)
    truth["links"].append(("wan-rtr", None, "ISP", None, None))
    br1 = q.dev(RTR, 850, 190, text="br-1", size=SIZE[RTR])
    br2 = q.dev(RTR, 850, 450, text="br-2", size=SIZE[RTR])
    bubble(q, wan, "left", 0, "W1", "Gi0/0", style="offpage", n=1, lab_side="top")
    pair("W1", "core-1", "wan-rtr", "Te1/0/24", "Gi0/0")
    bubble(q, wan, "right", 0, "1", "Gi0/1 10.9.1.1/30", n=2, lab_side="top")
    bubble(q, wan, "right", 1, "2", "Gi0/2 10.9.2.1/30", n=2, lab_side="bottom")
    bubble(q, br1, "left", 0, "1", "Gi0/0 10.9.1.2/30", n=1, lab_side="top")
    bubble(q, br2, "left", 0, "2", "Gi0/0 10.9.2.2/30", n=1, lab_side="top")
    pair("1", "wan-rtr", "br-1", "Gi0/1", "Gi0/0")
    pair("2", "wan-rtr", "br-2", "Gi0/2", "Gi0/0")
    truth["ips"] = {("wan-rtr", "br-1"): ("10.9.1.1", "10.9.1.2"), ("wan-rtr", "br-2"): ("10.9.2.1", "10.9.2.2")}
    bubble(q, br2, "right", 0, "Z9", None, n=1)                 # no partner anywhere

    _pages(path, M, [("Campus", p, None), ("WAN", q, None)])
    Page.jitter, Page.unglue, Page.rng = 0, 0.0, None
    return truth


# ============================================================================================ crypto gateways
def crypto_sites(path):
    """Protected sites behind L3 crypto gateways on an open transport network, two data centres joined by L2 encryptors.
    Every way of saying red / black is used once: line colour, words at the link ends, the kind of the other end,
    the name of the area the other end stands in, and elimination. Page 2 holds two deliberate wiring mistakes."""
    RED = "#e00000"
    p, q = Page(1700, 1100), Page(1000, 560)
    t = {"side": {}, "domain": {}, "layer": {}, "types": {}, "counts": {}}

    def end(dev, port, side, peer, peer_port=None):
        t["side"][(dev, peer)] = (port, side)

    p.box(600, 380, 1100, 640, text="Transportnetz (schwarz)", fill="#d9d9d9")
    wan = p.dev(CLOUD, 850, 520, text="IP-WAN", size=SIZE[CLOUD])

    # --- site A: sides by line colour; the box itself is drawn with a server icon
    p.box(40, 40, 620, 330, text="Standort A", fill="#fde9e9")
    sa = p.dev(SRV, 480, 200, text="SINA L3 Box S\nsina-a", size=SIZE[SRV])
    a1 = p.dev(L2, 250, 110, text="sw-a1", size=SIZE[L2])
    a2 = p.dev(L2, 250, 200, text="sw-a2", size=SIZE[L2])
    mg = p.dev(SRV, 250, 290, text="SINA Management\nsina-mgmt", size=SIZE[SRV])
    pc = p.dev(PC, 90, 110, text="pc-a1", size=SIZE[PC])
    fs = p.dev(NAS, 90, 200, text="fs-a1", size=SIZE[NAS])
    for dev, port in ((a1, "eth1"), (a2, "eth2"), (mg, "eth3")):
        ln = p.link(sa, dev, color=RED)
        p.end_label(ln, "a", port, dist=48, off=-11)
    p.link(a1, pc)
    p.link(a2, fs)
    ln = p.link(sa, wan)
    p.end_label(ln, "a", "eth0", dist=45, off=14)
    for peer, port, side in (("sw-a1", "eth1", "red"), ("sw-a2", "eth2", "red"), ("sina-mgmt", "eth3", "red"), ("IP-WAN", "eth0", "black")):
        end("sina-a", port, side, peer)

    # --- site B: sides written at the link ends (German), all lines black
    p.box(1080, 40, 1660, 330, text="Standort B", fill="#fde9e9")
    sb = p.dev(FW, 1220, 200, text="SINA L3 Box\nsina-b", size=SIZE[FW])
    b1 = p.dev(L2, 1450, 130, text="sw-b1", size=SIZE[L2])
    sv = p.dev(SRV, 1450, 270, text="srv-b1", size=SIZE[SRV])
    pb = p.dev(PC, 1600, 130, text="pc-b1", size=SIZE[PC])
    ln = p.link(sb, b1)
    p.end_label(ln, "a", "eth1 rot", dist=62, off=-13)
    ln = p.link(sb, sv)
    p.end_label(ln, "a", "eth2 rot", dist=62, off=13)
    ln = p.link(sb, wan)
    p.end_label(ln, "a", "eth0 schwarz", dist=62, off=-16)
    p.link(b1, pb)
    for peer, port, side in (("sw-b1", "eth1", "red"), ("srv-b1", "eth2", "red"), ("IP-WAN", "eth0", "black")):
        end("sina-b", port, side, peer)

    # --- site C: a hand-drawn box, nothing said: black because the other end is the WAN, the rest red by elimination
    p.box(40, 700, 620, 1060, text="Standort C", fill="#fde9e9")
    kc = p.box(420, 800, 540, 860, text="L3 Kryptobox\nkb-c", fill="#ffffff")
    c1 = p.dev(L2, 220, 800, text="sw-c1", size=SIZE[L2])
    pcc = p.dev(PC, 220, 960, text="pc-c1", size=SIZE[PC])
    p.link(kc, c1)
    p.link(kc, pcc)
    p.link(kc, wan)
    for peer, side in (("sw-c1", "red"), ("pc-c1", "red"), ("IP-WAN", "black")):
        end("kb-c", None, side, peer)

    # --- two data centres: L2 encryptors facing each other (black), red because of the area they lead into
    p.box(760, 760, 1120, 1060, text="RZ 1 - rotes Netz", fill="#fde9e9")
    p.box(1300, 760, 1660, 1060, text="RZ 2 - rotes Netz", fill="#fde9e9")
    l1 = p.box(1140, 880, 1200, 940, text="SINA L2 Box S 10G\nl2-dc1", fill="#ffffff")
    l2 = p.box(1220, 880, 1280, 940, text="SINA L2 Box S 10G\nl2-dc2", fill="#ffffff")
    d1 = p.dev(L2, 1000, 910, text="dc1-sw", size=SIZE[L2])
    d2 = p.dev(L2, 1420, 910, text="dc2-sw", size=SIZE[L2])
    s1 = p.dev(SRV, 860, 910, text="esx-01", size=SIZE[SRV])
    s2 = p.dev(SRV, 1570, 910, text="esx-02", size=SIZE[SRV])
    p.link(l1, l2)
    p.link(l1, d1)
    p.link(l2, d2)
    p.link(d1, s1)
    p.link(d2, s2)
    end("l2-dc1", None, "black", "l2-dc2")
    end("l2-dc2", None, "black", "l2-dc1")
    end("l2-dc1", None, "red", "dc1-sw")
    end("l2-dc2", None, "red", "dc2-sw")

    t["domain"] = {**{n: "red" for n in ("sw-a1", "sw-a2", "sina-mgmt", "pc-a1", "fs-a1", "sw-b1", "srv-b1", "pc-b1", "sw-c1", "pc-c1",
                                         "dc1-sw", "dc2-sw", "esx-01", "esx-02")},
                   "IP-WAN": "black", **{n: "boundary" for n in ("sina-a", "sina-b", "kb-c", "l2-dc1", "l2-dc2")}}
    t["layer"] = {"sina-a": 3, "sina-b": 3, "kb-c": 3, "l2-dc1": 2, "l2-dc2": 2}
    t["types"] = {"sina-a": "crypto_gateway", "sina-b": "crypto_gateway", "kb-c": "crypto_gateway", "l2-dc1": "crypto_gateway",
                  "l2-dc2": "crypto_gateway", "sina-mgmt": "controller", "IP-WAN": "cloud"}
    t["counts"] = {"sina-a": (1, 3), "sina-b": (1, 2), "kb-c": (1, 2), "l2-dc1": (1, 1), "l2-dc2": (1, 1)}

    # --- page 2: mistakes the conversion should point at
    kx = q.box(440, 240, 560, 300, text="Kryptobox\nkb-x", fill="#ffffff")
    rx = q.dev(L2, 200, 270, text="sw-red", size=SIZE[L2])
    bx = q.dev(RTR, 800, 270, text="rtr-black", size=SIZE[RTR])
    by = q.dev(RTR, 800, 120, text="rtr-black2", size=SIZE[RTR])
    ln = q.link(kx, rx)
    q.end_label(ln, "a", "red", dist=45, off=-12)
    ln = q.link(kx, bx)
    q.end_label(ln, "a", "black", dist=45, off=-12)
    ln = q.link(kx, by)
    q.end_label(ln, "a", "black", dist=55, off=-14)                # a second black link
    q.line([(200, 300), (200, 420), (800, 420), (800, 300)], glue=(rx, bx))    # a patch cable past the crypto box
    t["mistakes"] = {"crypto-sides": ["kb-x"], "mixed-domain": ["sw-red", "rtr-black"]}

    _pages(path, M, [("Standorte", p, None), ("Pruefung", q, None)])
    return t


# ============================================================================================ every drawing habit at once
def _png(rgb=(90, 110, 160)):
    raw = b"".join(b"\x00" + bytes(rgb) * 8 for _ in range(8))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


MIX = [
    (0, "Router", [Sh(5, 0.3, 0.3, 0.6, 0.6)]), (1, "Switch", [Sh(5, 0.4, 0.2, 0.8, 0.4)]),
    (2, "Wolke", [Sh(5, 0.45, 0.3, 0.9, 0.6)]), (3, "Dynamischer Verbinder", [Sh(5, one_d=((0, 0), (1, 0)))]),
    (4, "WLAN Access Point", [Sh(5, 0.25, 0.25, 0.5, 0.5)]), (5, "PC", [Sh(5, 0.25, 0.25, 0.5, 0.5)]),
    (6, "Drucker", [Sh(5, 0.25, 0.25, 0.5, 0.5)]), (7, "Pfeil", [Sh(5, 0.5, 0.1, 1.0, 0.2)]),
    (8, "Comm-link", [Sh(5, one_d=((0, 0), (1, 0)))]), (9, "Container 1", [Sh(5, 1, 1, 2, 2)]),
    (10, "Callout", [Sh(5, 0.6, 0.2, 1.2, 0.4)]),
]
MRT, MSW, MCLOUD, MCONN, MAP, MPC, MPRN, MARROW, MCOMM, MCONT, MCALL = range(11)


def mixed_styles(path):
    """One small network in which no two things are drawn the same way."""
    p = Page(1500, 950)
    P = p.P
    t = {"links": [], "types": {}, "absent": ["OLD-SW"], "zones": {}}

    def link(a, b):
        t["links"].append((a, b))

    inet = p.dev(MCLOUD, 160, 120, text="Internet", size=(90, 60))                       # stencil with a German name
    rt = p.dev(MRT, 420, 120, text="RT-EDGE", size=(60, 60))
    p.link(inet, rt, master=MCONN)                                                        # glued connector
    link("Internet", "RT-EDGE")
    fw = p.box(640, 95, 760, 145, text="FW-EDGE", fill="#ffd966")                         # plain rectangle, text inside
    a, b = p.edge_point(rt, p.geo[fw][:2], 7), p.edge_point(fw, p.geo[rt][:2], 6)
    p.line([a, b])                                                                        # plain line, not glued, too short
    link("RT-EDGE", "FW-EDGE")
    core = p.dev(MSW, 700, 430, text="CORE-SW", size=(80, 40))
    s = p.sid()                                                                           # block arrow as a link
    p.shapes.append(Sh(s, *P(700, 277), 2.3, 0.2, master=MARROW, angle=-1.5707963, geom=None))
    link("FW-EDGE", "CORE-SW")
    p.box(900, 40, 1200, 240, text="DMZ 172.16.5.0/24", fill="#e2efda")                   # coloured area
    r2 = p.sid()                                                                          # a device drawn as a circle
    p.shapes.append(Sh(r2, *P(1050, 150), 0.7, 0.7, text="RTR-2", geom="ellipse"))
    p.geo[r2] = (1050, 150, 70, 70)
    p.line([(760, 120), (860, 120), (860, 150), p.edge_point(r2, (860, 150))], glue=(fw, None))    # bent line
    link("FW-EDGE", "RTR-2")
    p.link(r2, core, master=MCONN)
    link("RTR-2", "CORE-SW")
    # a server drawn from parts and grouped; the line is glued to one of the parts
    g, c1, c2, c3, c4 = (p.sid() for _ in range(5))
    p.shapes.append(Sh(g, *P(300, 700), 1.0, 0.9, geom=None, children=[
        Sh(c1, 0.5, 0.45, 1.0, 0.9, fill="#bdd7ee"), Sh(c2, 0.5, 0.7, 0.8, 0.12, fill="#ffffff"),
        Sh(c3, 0.5, 0.5, 0.8, 0.12, fill="#ffffff"), Sh(c4, 0.5, 0.15, 0.9, 0.2, text="SRV-DB", fill_pattern=0, pattern=0)]))
    p.geo[g] = (300, 700, 100, 90)
    ln = p.line([p.edge_point(core, (300, 700)), p.edge_point(g, (700, 430))], glue=(core, c1))
    link("CORE-SW", "SRV-DB")
    # a pasted picture with a loose caption under it
    nas = p.sid()
    p.shapes.append(Sh(nas, *P(520, 720), 0.8, 0.6, kind="Foreign", image="img1", geom=None))
    p.geo[nas] = (520, 720, 80, 60)
    p.text(520, 765, "NAS01", w=60)
    p.link(core, nas)
    link("CORE-SW", "NAS01")
    # a Visio container around both (membership is stored in the file, the heading is its text)
    cont = p.sid()
    p.shapes.insert(0, Sh(cont, *P(410, 715), 4.0, 2.0, text="Serverraum", master=MCONT, geom="rect", user={"msvStructureType": "Container"},
                          rel=f"SUM(DEPENDSON(1,Sheet.{g}!SheetRef(),Sheet.{nas}!SheetRef()))", fill="#f2f2f2"))
    t["zones"] = {"SRV-DB": "Serverraum", "NAS01": "Serverraum", "RTR-2": "DMZ"}
    ap = p.dev(MAP, 950, 700, text="AP-1", size=(50, 50))
    p.link(core, ap, master=MCONN)
    link("CORE-SW", "AP-1")
    pc = p.dev(MPC, 1250, 700, text="PC-01", size=(50, 50))
    p.link(ap, pc, master=MCOMM)                                                          # the wireless "lightning" line
    link("AP-1", "PC-01")
    prn = p.dev(MPRN, 1250, 430, text="PRN-1", size=(50, 50))
    p.link(core, prn, arrows=(4, 4))                                                      # a line with arrow heads at both ends
    link("CORE-SW", "PRN-1")
    # a Visio callout: far away from the firewall, next to the printer, but attached to the firewall
    co = p.sid()
    p.shapes.append(Sh(co, *P(1330, 330), 1.5, 0.4, text="Mgmt: 10.0.0.2", master=MCALL, geom="rect",
                       user={"msvStructureType": "Callout"}, rel=f"SUM(DEPENDSON(6,Sheet.{fw}!SheetRef()))"))
    # switched off in Visio: an old switch and its cable on an invisible layer
    old = p.sid()
    p.shapes.append(Sh(old, *P(420, 430), None, None, master=MSW, text="OLD-SW", layer="1", geom=None))
    p.geo[old] = (420, 430, 80, 40)
    ol = p.line([p.edge_point(old, (700, 430)), p.edge_point(core, (420, 430))], glue=(old, core))
    next(sh for sh in p.shapes if sh.sid == ol).layer = "1"
    t["types"] = {"Internet": "cloud", "RT-EDGE": "router", "FW-EDGE": "firewall", "RTR-2": "router", "CORE-SW": "switch",
                  "SRV-DB": "server", "NAS01": "storage", "AP-1": "wireless", "PC-01": "client", "PRN-1": "printer"}
    t["fields"] = {"FW-EDGE": {"mgmt_ip": "10.0.0.2"}}
    t["link_types"] = {("AP-1", "PC-01"): "wireless"}
    _pages(path, MIX, [("Netz", p, {"layers": ["Netz", ("Alt (ausgeblendet)", False)]})], media={"img1.png": _png()})
    return t


def build(outdir):
    os.makedirs(outdir, exist_ok=True)
    return {"bubble_campus": bubble_campus(os.path.join(outdir, "bubble_campus.vsdx")),
            "crypto_sites": crypto_sites(os.path.join(outdir, "crypto_sites.vsdx")),
            "mixed_styles": mixed_styles(os.path.join(outdir, "mixed_styles.vsdx"))}


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "examples", "diagrams")
    for name, t in build(out).items():
        print(name, {k: len(v) for k, v in t.items()})
