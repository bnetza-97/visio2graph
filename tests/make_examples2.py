"""More example Visio diagrams: inconsistent styles, short addresses, colour codes, bubbles.

enterprise_lab   re-drawn from a published, fully documented lab design
                 (github.com/briangeis/cisco-enterprise-network: topology picture + VLAN table +
                 interface/address table). Device names, links, ports, VLANs and every address are
                 taken from that documentation, so the expected result is known. HOW it is drawn
                 is deliberately untidy and mixed, the way such drawings grow over time:
                   - addresses mostly as last octets; the prefixes stand in a notes box
                   - a VLAN table whose lines are colour coded; short addresses in a VLAN's colour
                   - several addresses per device (sub-interfaces, SVIs, firewall interface roles)
                   - port names on ends, as pairs on the connector, or missing
                   - EtherChannels as double lines with the bundle name somewhere near
                   - lines that are not glued, stop short of the symbol, or end in a lettered
                     bubble that continues elsewhere on the page or on the other page
                   - device data as shape text, as loose captions, or as Shape Data fields
policy_routing   written for this project: firewall policy (zones, interface roles, permitted
                 flows drawn as arrows) and routing (OSPF areas, AS numbers, loopbacks, costs,
                 IPv6, typed hardware fields).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from vsdx_builder import Sh, write_vsdx          # noqa: E402
from make_examples import Page                    # noqa: E402

LAB = [
    (0, "Router", [Sh(5, 0.3, 0.3, 0.6, 0.6)]), (1, "Layer 3 Switch", [Sh(5, 0.3, 0.3, 0.6, 0.6)]),
    (2, "Workgroup Switch", [Sh(5, 0.3, 0.3, 0.6, 0.6)]), (3, "Firewall", [Sh(5, 0.3, 0.3, 0.6, 0.6)]),
    (4, "Server", [Sh(5, 0.25, 0.3, 0.5, 0.6)]), (5, "Laptop", [Sh(5, 0.25, 0.25, 0.5, 0.5)]),
    (6, "Cloud", [Sh(5, 0.45, 0.3, 0.9, 0.6)]), (7, "Dynamic connector", [Sh(5, one_d=((0, 0), (1, 0)))]),
    (8, "NAT", [Sh(5, 0.3, 0.3, 0.6, 0.6)]), (9, "User", [Sh(5, 0.25, 0.25, 0.5, 0.5)]),
    (10, "Off-page reference", [Sh(5, 0.16, 0.16, 0.32, 0.32, geom="ellipse")]),
]
RTR, L3, L2, FW, SRV, PC, CLOUD, CONN, NAT, USER, OFFPAGE = range(11)
SIZE = {RTR: (60, 60), L3: (60, 60), L2: (60, 60), FW: (60, 60), SRV: (50, 60), PC: (50, 50), CLOUD: (90, 60),
        NAT: (60, 60), USER: (50, 50)}
VC = {10: "#7030a0", 20: "#0070c0", 30: "#00b050", 40: "#ed7d31", 50: "#ff0000", 60: "#00b0b0", 70: "#ff33cc", 80: "#808000"}
VLANS = {10: ("Server", "10.1.10.0/24"), 20: ("NetAdmin", "10.1.20.0/24"), 30: ("Sales", "10.1.30.0/24"),
         40: ("Marketing", "10.1.40.0/24"), 50: ("Accounting", "10.1.50.0/24"), 60: ("Management", "10.1.60.0/24"),
         70: ("Shipping", "10.1.70.0/24"), 80: ("Receiving", "10.1.80.0/24")}


def enterprise_lab(path, jitter=0, unglue=0.0, seed=0):
    """jitter / unglue: draw the same content more sloppily (loose texts moved, line ends pulled back, glue lost)."""
    import random
    Page.jitter, Page.unglue, Page.rng = jitter, unglue, random.Random(seed)
    try:
        return _enterprise_lab(path)
    finally:
        Page.jitter, Page.unglue, Page.rng = 0, 0.0, None


def _enterprise_lab(path):
    p = Page(1760, 1080)

    def S(x, y):                       # picture coordinates -> page pixels
        return x * 1.3 + 150, y * 1.3 + 170

    d = {}

    def dev(name, master, x, y, text="name", **kw):
        d[name] = p.dev(master, *S(x, y), text=name if text == "name" else text, size=SIZE[master], **kw)
        return d[name]

    # ---------------- what the drawing states once
    p.box(20, 20, 330, 118, text="Notes\nP2P links: 172.16.1.x /30\nMain site VLANs: 10.1.x.x\nOutside: see link labels")
    p.box(1380, 20, 1740, 190, runs=[("VLANs", None)] + [(f"VLAN {v} {n} {c}", VC[v]) for v, (n, c) in VLANS.items()])

    # ---------------- devices (three different ways of giving their data)
    dev("CLOUD", CLOUD, 605, 135)
    dev("Web-Client", USER, 458, 77)
    dev("GNS3-NAT", NAT, 755, 77)
    dev("ASA-MAIN", FW, 446, 185, text="ASA-MAIN\nOS: ASA 9.22(1)1\noutside 172.20.1.2/29\ninside 172.16.1.1/30")
    dev("EDGE", RTR, 355, 293)
    dev("R1", RTR, 275, 405, text=None,
        runs=[("R1\n", None)] + [(f"G0/3.{v} .2\n", VC[v]) for v in (20, 30, 40, 50)] + [("G0/3.60 .2", VC[60])])
    dev("R2", RTR, 435, 405)
    # R2's sub-interface addresses: a loose block, no port names, only the VLAN colours tell them apart
    p.text(S(435, 405)[0] + 62, S(435, 405)[1] + 6, runs=[(".1", VC[v]) for v in (20, 30, 40, 50, 60)], w=30)
    dev("SW-EDGE", L3, 165, 243, text="SW-EDGE\nVLAN 10 GW .1\nG0/0 .13")
    dev("Server-01", SRV, 275, 153, text="Server-01\n.10", text_color=VC[10])
    dev("Server-02", SRV, 55, 183, text=None)
    p.text(S(55, 183)[0], S(55, 183)[1] - 52, "Server-02\n10.1.10.20/24")
    dev("Server-03", SRV, 65, 353, text="Server-03\nIP: .30\nVLAN 10")
    dev("SW-WAREHOUSE", L3, 205, 523, text="SW-WAREHOUSE\nVlan70 .1\nVlan80 .1")
    dev("SW-FLOOR-1", L2, 605, 523, text="SW-FLOOR-1\nVLAN 20: .11")
    dev("SW-FLOOR-2", L2, 725, 433, text="SW-FLOOR-2\nVlan20 10.1.20.12")
    dev("SW-FLOOR-3", L2, 605, 345, text=None, props={"Network Name": "SW-FLOOR-3", "IP Address": "10.1.20.13",
                                                      "Subnet Mask": "255.255.255.0", "Manufacturer": "Cisco",
                                                      "Product Number": "IOSvL2", "Serial Number": "9K3LQ0B7XY2"})
    for name, x, y in (("Management-PC", 722, 293), ("Accounting-PC", 832, 373), ("Marketing-PC", 832, 493),
                       ("NetAdmin-PC", 490, 573), ("Sales-PC", 725, 573), ("Shipping-PC", 87, 573), ("Receiving-PC", 320, 573)):
        dev(name, PC, x, y, text=None if name in ("Sales-PC", "Receiving-PC") else "name")
    p.text(S(725, 573)[0], S(725, 573)[1] + 40, "Sales-PC")
    p.text(S(320, 573)[0], S(320, 573)[1] + 40, "Receiving-PC")
    # HSRP gateways of the user VLANs, written once between the two routers
    p.text(S(355, 462)[0], S(355, 462)[1] + 8, runs=[(f"VLAN {v} VIP .3", VC[v]) for v in (20, 30, 40, 50, 60)], w=110)

    # ---------------- links, in every style
    k = p.link(d["Web-Client"], d["CLOUD"], master=CONN, text="172.30.1.0/24")
    p.end_label(k, "a", ".2")
    p.end_label(k, "b", ".1")
    p.link(d["GNS3-NAT"], d["CLOUD"], master=CONN)
    k = p.link(d["CLOUD"], d["ASA-MAIN"], master=CONN, text="172.20.1.0/29")
    p.end_label(k, "a", "G0/1 .1", dist=60)
    p.end_label(k, "b", "outside", dist=48)
    k = p.link(d["ASA-MAIN"], d["EDGE"], master=CONN, text="172.16.1.0/30")
    p.end_label(k, "a", "G0/1", dist=36)
    p.end_label(k, "b", "G0/0 .2", dist=40)
    k = p.link(d["EDGE"], d["R1"], glue=(True, False), gap=(0, 5))            # loose end, no subnet on the link
    p.end_label(k, "a", "G0/1", off=-14, dist=30)
    p.end_label(k, "a", ".6", off=13, dist=34)
    p.end_label(k, "b", "G0/0 .5", off=-18)
    k = p.link(d["EDGE"], d["R2"], master=CONN, text="G0/2 - G0/0")           # port pair on the connector
    p.end_label(k, "a", ".10", off=-13, dist=34)
    p.end_label(k, "b", ".9", off=-13, dist=34)
    k = p.link(d["EDGE"], d["SW-EDGE"], glue=(False, False), gap=(4, 3))
    p.mid_label(k, "172.16.1.12/30", off=-12)
    p.end_label(k, "a", "G0/3 .14", dist=62, off=12)
    k = p.link(d["R1"], d["R2"], master=CONN, text="OSPF cost 10")
    p.end_label(k, "a", "G0/1 .17", off=12, dist=46)
    p.end_label(k, "b", "G0/1 .18", off=12, dist=46)
    for s_name in ("Server-01", "Server-02", "Server-03"):
        p.link(d["SW-EDGE"], d[s_name], glue=(s_name != "Server-03", True), gap=(18 if s_name == "Server-03" else 0, 0))
    # R1 / R2 -> warehouse switch: not drawn through, lettered bubbles instead
    ax, ay = S(275, 405)
    wx, wy = S(205, 523)
    ba = p.bubble(ax - 70, ay + 50, "A")
    k = p.line([p.edge_point(d["R1"], (ax - 70, ay + 50)), p.edge_point(ba, (ax, ay))], glue=(d["R1"], None))
    p.end_label(k, "a", "G0/2 .21", off=-16, dist=30)
    bb = p.bubble(wx - 62, wy - 78, "A")
    k = p.line([p.edge_point(bb, (wx, wy)), p.edge_point(d["SW-WAREHOUSE"], (wx - 62, wy - 78))], glue=(None, d["SW-WAREHOUSE"]))
    p.end_label(k, "b", "G0/0 .22", off=20, dist=24)
    rx, ry = S(435, 405)
    bc = p.bubble(rx + 10, ry + 92, "B", master=OFFPAGE)
    k = p.line([p.edge_point(d["R2"], (rx + 10, ry + 92)), p.edge_point(bc, (rx, ry))], glue=(d["R2"], bc), master=CONN)
    p.end_label(k, "a", "G0/3 .25", off=-34, dist=22)
    bd = p.bubble(wx + 92, wy - 40, "B", master=OFFPAGE)
    k = p.line([p.edge_point(bd, (wx, wy)), p.edge_point(d["SW-WAREHOUSE"], (wx + 92, wy - 40))], glue=(bd, d["SW-WAREHOUSE"]), master=CONN)
    p.end_label(k, "b", "G0/1 .26", off=-16, dist=34)
    p.link(d["SW-WAREHOUSE"], d["Shipping-PC"], master=CONN)
    p.link(d["SW-WAREHOUSE"], d["Receiving-PC"], glue=(True, False), gap=(0, 22))        # stops short of the PC
    k = p.link(d["R1"], d["SW-FLOOR-1"], master=CONN, text="Trunk VLAN 20-60")
    p.end_label(k, "a", "G0/3", dist=70, off=-12)
    p.end_label(k, "b", "G0/1", dist=60, off=-12)
    k = p.link(d["R2"], d["SW-FLOOR-1"], master=CONN, text="Trunk")
    p.end_label(k, "a", "G0/2", dist=40, off=12)
    p.end_label(k, "b", "G0/0", dist=44, off=12)
    # EtherChannels: double lines, bundle named three different ways
    k1 = p.link(d["SW-FLOOR-1"], d["SW-FLOOR-2"], shift=(-5, -5))
    p.link(d["SW-FLOOR-1"], d["SW-FLOOR-2"], shift=(5, 5))
    p.mid_label(k1, "Po1", off=-16)
    p.end_label(k1, "a", "G3/2-3", off=-16, dist=30)
    p.end_label(k1, "b", "G3/2-3", off=16, dist=30)
    p.link(d["SW-FLOOR-1"], d["SW-FLOOR-3"], shift=(-5, 0), master=CONN, text="Po2 LACP")
    p.link(d["SW-FLOOR-1"], d["SW-FLOOR-3"], shift=(5, 0), master=CONN)
    k3 = p.link(d["SW-FLOOR-2"], d["SW-FLOOR-3"], shift=(-4, -5))
    p.link(d["SW-FLOOR-2"], d["SW-FLOOR-3"], shift=(4, 5))
    p.mid_label(k3, "Po3 (G3/0-1)", off=-18)
    for sw, pc in (("SW-FLOOR-3", "Management-PC"), ("SW-FLOOR-2", "Accounting-PC"), ("SW-FLOOR-2", "Marketing-PC"),
                   ("SW-FLOOR-1", "NetAdmin-PC"), ("SW-FLOOR-1", "Sales-PC")):
        p.link(d[sw], d[pc], master=CONN, glue=(True, pc != "Marketing-PC"))
    p.text(S(832, 373)[0] + 8, S(832, 373)[1] - 38, "VLAN 50", color=VC[50])
    # to the remote site: an off-page bubble
    cx, cy = S(605, 135)
    b1 = p.bubble(cx + 150, cy + 55, "1", master=OFFPAGE)
    k = p.line([p.edge_point(d["CLOUD"], (cx + 150, cy + 55)), p.edge_point(b1, (cx, cy))], glue=(d["CLOUD"], b1), master=CONN)
    p.end_label(k, "a", "G0/2 .1", off=-14, dist=44)
    p.text(cx + 235, cy + 58, "to Remote Site", w=100)
    p.text(880, 60, "Main Site - physical / L3", w=220)

    # ================= page 2: the remote site, drawn by someone else: boxes, no stencils, other VLAN notation
    q = Page(1100, 700)
    q.box(40, 40, 400, 150, text="Addressing\nRemote site VLANs: 10.2.x.x\nVLAN 20 = 10.2.20.0/24\nVLAN 30 = 10.2.30.0/24\nVLAN 70 = 10.2.70.0/24")
    e = {}
    for name, x, y, text in (("ASA-REMOTE", 300, 330, "ASA-REMOTE\noutside 172.25.1.2/24\ninside G0/1 172.16.2.1/30"),
                             ("SW-REMOTE", 600, 330, "SW-REMOTE\nG0/0 172.16.2.2/30\nVLAN 20 .1\nVLAN 30 .1\nVLAN 70 .1"),
                             ("Shipping-RM", 900, 180, "Shipping-RM"), ("Sales-RM", 930, 340, "Sales-RM"),
                             ("NetAdmin-RM", 880, 500, "NetAdmin-RM"), ("ASA-MAIN", 300, 560, "ASA-MAIN")):
        s = q.sid()
        cxp, cyp = q.P(x, y)
        w, h = (170, 80) if "\n" in text else (110, 44)
        q.shapes.append(Sh(s, cxp, cyp, w / 100, h / 100, text=text))
        q.geo[s] = (x, y, w, h)
        e[name] = s
    b2 = q.bubble(110, 330, "1")
    k = q.line([q.edge_point(b2, (300, 330)), q.edge_point(e["ASA-REMOTE"], (110, 330))])
    q.mid_label(k, "172.25.1.0/24", off=-12)
    k = q.link(e["ASA-REMOTE"], e["SW-REMOTE"], glue=(False, False), gap=(2, 2))
    q.mid_label(k, "172.16.2.0/30", off=-12)
    for pc in ("Shipping-RM", "Sales-RM", "NetAdmin-RM"):
        q.link(e["SW-REMOTE"], e[pc], glue=(False, False), gap=(3, 14 if pc == "Sales-RM" else 2))
    q.link(e["ASA-REMOTE"], e["ASA-MAIN"], glue=(False, False), gap=(3, 3), pattern=2, text="IKEv2 IPsec VPN")
    q.text(700, 60, "Remote Site", w=120)

    write_vsdx(path, LAB, [{"name": "Main Site", "w": p.w, "h": p.h, "shapes": p.shapes, "connects": p.connects},
                           {"name": "Remote Site", "w": q.w, "h": q.h, "shapes": q.shapes, "connects": q.connects}])
    # ---- expected result, from the design's interface / address table
    return {
        "addresses": {      # device -> {address: (port or None, vlan or None)}
            "CLOUD": {"172.20.1.1": ("Gi0/1", None), "172.25.1.1": ("Gi0/2", None), "172.30.1.1": (None, None)},
            "Web-Client": {"172.30.1.2": (None, None)},
            "ASA-MAIN": {"172.20.1.2": (None, None), "172.16.1.1": (None, None)},
            "EDGE": {"172.16.1.2": ("Gi0/0", None), "172.16.1.6": ("Gi0/1", None), "172.16.1.10": ("Gi0/2", None), "172.16.1.14": ("Gi0/3", None)},
            "R1": {"172.16.1.5": ("Gi0/0", None), "172.16.1.17": ("Gi0/1", None), "172.16.1.21": ("Gi0/2", None),
                   **{f"10.1.{v}.2": (f"Gi0/3.{v}", v) for v in (20, 30, 40, 50, 60)}},
            "R2": {"172.16.1.9": ("Gi0/0", None), "172.16.1.18": ("Gi0/1", None), "172.16.1.25": ("Gi0/3", None),
                   **{f"10.1.{v}.1": (None, v) for v in (20, 30, 40, 50, 60)}},
            "SW-EDGE": {"10.1.10.1": ("Vlan10", 10), "172.16.1.13": ("Gi0/0", None)},
            "Server-01": {"10.1.10.10": (None, 10)}, "Server-02": {"10.1.10.20": (None, 10)}, "Server-03": {"10.1.10.30": (None, 10)},
            "SW-WAREHOUSE": {"10.1.70.1": ("Vlan70", 70), "10.1.80.1": ("Vlan80", 80), "172.16.1.22": ("Gi0/0", None), "172.16.1.26": ("Gi0/1", None)},
            "SW-FLOOR-1": {"10.1.20.11": ("Vlan20", 20)}, "SW-FLOOR-2": {"10.1.20.12": ("Vlan20", 20)}, "SW-FLOOR-3": {"10.1.20.13": (None, 20)},
            "ASA-REMOTE": {"172.25.1.2": (None, None), "172.16.2.1": ("Gi0/1", None)},
            "SW-REMOTE": {"172.16.2.2": ("Gi0/0", None), "10.2.20.1": ("Vlan20", 20), "10.2.30.1": ("Vlan30", 30), "10.2.70.1": ("Vlan70", 70)},
        },
        "vips": [f"10.1.{v}.3" for v in (20, 30, 40, 50, 60)],
        "links": [("Web-Client", "CLOUD"), ("GNS3-NAT", "CLOUD"), ("CLOUD", "ASA-MAIN"), ("ASA-MAIN", "EDGE"), ("EDGE", "R1"),
                  ("EDGE", "R2"), ("EDGE", "SW-EDGE"), ("R1", "R2"), ("SW-EDGE", "Server-01"), ("SW-EDGE", "Server-02"),
                  ("SW-EDGE", "Server-03"), ("R1", "SW-WAREHOUSE"), ("R2", "SW-WAREHOUSE"), ("SW-WAREHOUSE", "Shipping-PC"),
                  ("SW-WAREHOUSE", "Receiving-PC"), ("R1", "SW-FLOOR-1"), ("R2", "SW-FLOOR-1"),
                  ("SW-FLOOR-1", "SW-FLOOR-2"), ("SW-FLOOR-1", "SW-FLOOR-2"), ("SW-FLOOR-1", "SW-FLOOR-3"), ("SW-FLOOR-1", "SW-FLOOR-3"),
                  ("SW-FLOOR-2", "SW-FLOOR-3"), ("SW-FLOOR-2", "SW-FLOOR-3"), ("SW-FLOOR-3", "Management-PC"),
                  ("SW-FLOOR-2", "Accounting-PC"), ("SW-FLOOR-2", "Marketing-PC"), ("SW-FLOOR-1", "NetAdmin-PC"), ("SW-FLOOR-1", "Sales-PC"),
                  ("CLOUD", "ASA-REMOTE"), ("ASA-REMOTE", "SW-REMOTE"), ("SW-REMOTE", "Shipping-RM"), ("SW-REMOTE", "Sales-RM"),
                  ("SW-REMOTE", "NetAdmin-RM"), ("ASA-REMOTE", "ASA-MAIN")],
        "ports": {("ASA-MAIN", "EDGE"): ("Gi0/1", "Gi0/0"), ("EDGE", "R1"): ("Gi0/1", "Gi0/0"), ("EDGE", "R2"): ("Gi0/2", "Gi0/0"),
                  ("R1", "R2"): ("Gi0/1", "Gi0/1"), ("R1", "SW-WAREHOUSE"): ("Gi0/2", "Gi0/0"), ("R2", "SW-WAREHOUSE"): ("Gi0/3", "Gi0/1"),
                  ("R1", "SW-FLOOR-1"): ("Gi0/3", "Gi0/1"), ("R2", "SW-FLOOR-1"): ("Gi0/2", "Gi0/0")},
        "lags": {("SW-FLOOR-1", "SW-FLOOR-2"): "Po1", ("SW-FLOOR-1", "SW-FLOOR-3"): "Po2", ("SW-FLOOR-2", "SW-FLOOR-3"): "Po3"},
        "types": {"CLOUD": "cloud", "ASA-MAIN": "firewall", "EDGE": "router", "R1": "router", "R2": "router", "SW-EDGE": "switch",
                  "Server-01": "server", "SW-FLOOR-3": "switch", "Accounting-PC": "client", "ASA-REMOTE": "firewall", "SW-REMOTE": "switch"},
        "vlans": {v: (n, c) for v, (n, c) in VLANS.items()},
    }


def policy_routing(path):
    # ================= page 1: firewall policy
    p = Page(1500, 900)
    p.box(60, 120, 480, 560, text="OUTSIDE", fill="#ffe0e0")
    p.box(540, 120, 960, 420, text="DMZ\n192.0.2.0/27", fill="#fff2cc")
    p.box(540, 470, 1440, 840, text="INSIDE\n10.50.0.0/16", fill="#e2f0d9")
    fw = p.dev(FW, 500, 610, size=SIZE[FW],
               text="fw-01\nModel: PA-3220\nS/N: 0123456789AB\nOS: 10.2.4\nMgmt: 10.50.0.5\nethernet1/1 outside 198.51.100.2/29\nethernet1/2 dmz .1\nethernet1/3 inside 10.50.0.1/24")
    inet = p.dev(CLOUD, 260, 300, text="Internet", size=SIZE[CLOUD])
    web = p.dev(SRV, 700, 260, text="web01\n.10", size=SIZE[SRV])
    mail = p.dev(SRV, 860, 260, text="mx01\n.11\nMAC: 00:50:56:AB:CD:EF", size=SIZE[SRV])
    app = p.dev(SRV, 900, 660, text="app01\n10.50.10.20", size=SIZE[SRV])
    db = p.dev(SRV, 1200, 660, text="db01\n10.50.10.30\nRole: database", size=SIZE[SRV])
    adm = p.dev(PC, 1200, 560, text="admin-ws", size=SIZE[PC])
    k = p.link(inet, fw, master=CONN)
    p.end_label(k, "b", "outside", dist=50)
    k = p.link(fw, web, master=CONN)
    k = p.link(fw, app, master=CONN, text="1G copper")
    # permitted / denied flows as arrows (dashed), with service labels - not cables
    p.link(inet, web, master=CONN, pattern=2, arrows=(0, 4), text="tcp/443", shift=(0, -14))
    p.link(inet, mail, master=CONN, pattern=2, arrows=(0, 4), text="permit tcp/25", shift=(0, -30))
    p.link(web, app, master=CONN, pattern=2, arrows=(0, 4), text="TCP 8443", shift=(16, 0))
    p.link(app, db, master=CONN, pattern=2, arrows=(0, 4), text="tcp/5432")
    p.link(db, adm, master=CONN, pattern=2, arrows=(4, 0), text="ssh", shift=(14, 0))      # arrow at the begin: admin -> db
    p.link(inet, app, master=CONN, pattern=2, arrows=(0, 4), text="deny any", color="#ff0000", shift=(0, 22))
    p.text(1250, 60, "Firewall policy overview", w=220)

    # ================= page 2: routing
    q = Page(1500, 900)
    q.box(60, 320, 700, 840, text="OSPF Area 0", fill="#deebf7")
    q.box(760, 320, 1440, 840, text="Area 10\n10.10.0.0/16", fill="#fbe5d6")
    q.box(60, 40, 1440, 250, text="AS 64512  -  ISP", fill="#f2f2f2")
    isp = q.dev(CLOUD, 750, 150, text="ISP-A", size=SIZE[CLOUD])
    r1 = q.dev(RTR, 250, 480, text="core-r1\nLo0: 10.255.0.1\nAS 65001\nModel: ASR1001-X", size=SIZE[RTR])
    r2 = q.dev(RTR, 560, 480, text="core-r2\nLoopback0 10.255.0.2\nRouter-ID: 10.255.0.2\n2001:db8:0:ff::2/128", size=SIZE[RTR])
    r3 = q.dev(RTR, 900, 480, text="abr-r3\nLo0: 10.255.0.3", size=SIZE[RTR])
    r4 = q.dev(RTR, 1250, 660, text="branch-r4\nLo0: 10.255.0.4\nVRF: CUSTOMER-A", size=SIZE[RTR])
    k = q.link(r1, r2, master=CONN, text="10.0.12.0/30  cost 10")
    q.end_label(k, "a", "Te0/0/0 .1", dist=60)
    q.end_label(k, "b", "Te0/0/0 .2", dist=60)
    q.mid_label(k, "2001:db8:0:12::/64", off=30)
    k = q.link(r2, r3, master=CONN, text="10.0.23.0/31 10G fibre")
    q.end_label(k, "a", ".0", dist=44)
    q.end_label(k, "b", ".1", dist=44)
    k = q.link(r3, r4, master=CONN, text="10.10.34.0/30 cost 100")
    q.end_label(k, "a", "Gi0/0/1 .1", dist=70)
    q.end_label(k, "b", "Gi0/0/0 .2", dist=70)
    k = q.link(r1, isp, master=CONN, pattern=2, text="eBGP 203.0.113.0/30 100M")
    q.end_label(k, "a", ".2", dist=44)
    q.end_label(k, "b", ".1", dist=60)
    q.text(1250, 870, "Routing design", w=140)
    write_vsdx(path, LAB, [{"name": "Firewall policy", "w": p.w, "h": p.h, "shapes": p.shapes, "connects": p.connects},
                           {"name": "Routing", "w": q.w, "h": q.h, "shapes": q.shapes, "connects": q.connects}])


def build(outdir):
    os.makedirs(outdir, exist_ok=True)
    truth = enterprise_lab(os.path.join(outdir, "enterprise_lab.vsdx"))
    policy_routing(os.path.join(outdir, "policy_routing.vsdx"))
    return truth


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "examples", "diagrams")
    build(out)
    print(os.path.abspath(out))
