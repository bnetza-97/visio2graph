"""One small drawing for every fault that genuine Visio files brought to light. Needs no downloads."""
import collections
import math
import os
import re
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from make_examples import AP, CLOUD, CONN, FW, MASTERS, PC, RTR, SRV, SW, Page   # noqa: E402
from vsdx_builder import Sh, write_vsdx                  # noqa: E402
from visio2graph.app import run                          # noqa: E402
from visio2graph.config import load_config               # noqa: E402
from visio2graph.extract import extract, unwrap          # noqa: E402
from visio2graph.model import Page as MPage, Shape       # noqa: E402
from visio2graph.readers.fodg import read_fodg, regroup_symbols   # noqa: E402

BAR, OVAL, RACK, CHANNEL, BADGE = range(20, 25)
EXTRA = [(BAR, "Ethernet", [Sh(5, 2, 0.1, 4, 0.2)]), (OVAL, "Site link 3D", [Sh(5, 0.6, 0.4, 1.2, 0.8)]),
         (RACK, "C9200-24P Front", [Sh(5, 1, 0.1, 2, 0.2)]), (CHANNEL, "ver/hor channel", [Sh(5, 0.5, 0.1, 1, 0.2, geom=None)]),
         (BADGE, "Virtual Network", [Sh(5, 0.1, 0.1, 0.2, 0.2)])]
S = {SW: (46, 14), RTR: (86, 24), PC: (50, 50), SRV: (20, 40), CLOUD: (174, 84), FW: (90, 76), AP: (60, 60)}


@pytest.fixture(scope="module")
def cfg():
    return load_config()


class R:
    def __init__(self, res):
        self.res, n = res, res.graph.nodes
        self.dev = [v["props"] for v in n.values() if v["label"] == "Device"]
        self.zones = [v["props"].get("name") for v in n.values() if v["label"] == "Zone"]
        self.names = {p.get("name") for p in self.dev}
        self.type = {p.get("name"): p.get("type") for p in self.dev}
        self.links = [r for r in res.graph.rels.values() if r["type"] == "CONNECTED_TO"]

        def say(u):
            return n[u]["props"].get("name") or n[u]["props"].get("type")
        self.pairs = collections.Counter(tuple(sorted((say(r["a"]), say(r["b"])))) for r in self.links)
        self.zone = {say(r["a"]): say(r["b"]) for r in res.graph.rels.values() if r["type"] == "IN_ZONE"}
        self.kinds = {x["kind"] for x in res.graph.review}
        self.units = {u.s.sid: u for u in res.units()}

    def ips(self, name):
        return next(p.get("ips") or [] for p in self.dev if p.get("name") == name)


@pytest.fixture
def draw(tmp_path, cfg):
    def go(build, w=1100, h=850, **page):
        p = Page(w, h)
        build(p)
        path = str(tmp_path / "t.vsdx")
        write_vsdx(path, MASTERS + EXTRA, [{"name": "p", "w": p.w, "h": p.h, "shapes": p.shapes, "connects": p.connects, **page}])
        res = run([path], cfg)
        assert not res.errors
        return R(res)
    return go


def dev(p, master, x, y, name=None):
    s = p.dev(master, x, y, size=S[master])
    if name:
        p.text(x, y + S[master][1] / 2 + 12, name)
    return s


# ================================================================= names
@pytest.mark.parametrize("name,wrong", [("Paris", "firewall"), ("Partner", "firewall"), ("San Jose", "storage"), ("Sweden", "switch"),
                                        ("Application", "server"), ("Vancouver", "vpn")])
def test_ordinary_words_do_not_decide_the_type(draw, name, wrong):
    def build(p):
        p.link(p.box(300, 300, 450, 380, text=name, fill="#ffffff"), p.box(600, 300, 750, 380, text="x1", fill="#ffffff"))
    r = draw(build)
    assert name in r.names and r.type[name] != wrong


@pytest.mark.parametrize("name,kind", [("fw-paris-01", "firewall"), ("sw01", "switch"), ("core-sw1", "switch"), ("srv-db-2", "server"),
                                       ("rtr1", "router"), ("DC-FW", "firewall")])
def test_abbreviations_in_host_names_still_count(draw, name, kind):
    def build(p):
        a = p.box(300, 300, 450, 380, text=name, fill="#ffffff")
        p.link(a, p.box(600, 300, 750, 380, text="other", fill="#ffffff"))
    assert draw(build).type[name] == kind


@pytest.mark.parametrize("text,lines", [
    ("Azure Private \nLink", ["Azure Private Link"]), ("Load\nbalancer", ["Load balancer"]),
    ("core-sw1\nBuilding 4", ["core-sw1", "Building 4"]), ("User VM\n10.0.2.6", ["User VM", "10.0.2.6"]),
    ("Alpha\nBeta", ["Alpha", "Beta"]), ("Gi0/1 \nuplink", ["Gi0/1", "uplink"]),
])
def test_wrapped_captions(text, lines):
    assert [t for _, t in unwrap(text.split("\n"))] == lines


def test_zero_width_characters_are_dropped(draw):
    assert "Core​ Switch" not in draw(lambda p: dev(p, SW, 300, 300, "​Core Switch")).names
    assert "Core Switch" in draw(lambda p: dev(p, SW, 300, 300, "​Core Switch")).names


# ================================================================= addresses, speeds
@pytest.mark.parametrize("text,key,val", [
    ("10.01.02.0/24", "cidrs", ["10.1.2.0/24"]), ("10.22.59.01", "ips", ["10.22.59.1"]), ("10.0.10.100", "ips", ["10.0.10.100"]),
    ("010.001.001.001 255.255.255.0", "ips", ["10.1.1.1"]), ("0.0.0.0/0", "cidrs", ["0.0.0.0/0"]), ("10G-LWL", "speed_mbps", [10000]),
])
def test_padded_octets_and_speeds(cfg, text, key, val):
    assert extract(text, cfg).props[key] == val


def test_model_number_is_not_torn_apart_by_the_speed_in_it(cfg):
    ex = extract("CCR1009-8G-1S-PC", cfg)
    assert ex.residual == ["CCR1009-8G-1S-PC"] and "speed_mbps" not in ex.props


def test_host_address_goes_to_the_host_not_to_the_lan_bar(draw):
    def build(p):
        bar = p.dev(BAR, 500, 500, text="LAN", size=(400, 20))
        s = p.box(440, 340, 540, 440, text="DNS Server", fill="#ffffff")
        p.link(s, bar)
        p.text(560, 470, "Local DNS Server\n10.0.2.7")
    r = draw(build)
    assert r.ips("DNS Server") == ["10.0.2.7"]


# ================================================================= what is (not) a device
def test_page_fill_and_emptied_groups_are_nothing(draw):
    def build(p):
        a, b = dev(p, SW, 300, 300, "sw1"), dev(p, SW, 600, 300, "sw2")
        p.link(a, b)
        p.shapes.append(Sh(900, 4.5, 5.5, 8, 4, geom=None))         # no outline, no parts, no text: invisible
    r = draw(build)
    assert r.names == {"sw1", "sw2"} and r.zones == []


def test_lone_address_beside_a_device_is_its_address(draw):
    def build(p):
        a, b = dev(p, SRV, 300, 300), dev(p, SW, 600, 300, "sw1")
        p.link(a, b)
        p.shapes.append(Sh(901, *p.P(300, 335), 0.7, 0.16, text="10.0.2.7", pattern=0, geom="rect"))     # filled, no outline
    r = draw(build)
    assert len(r.dev) == 2 and any(d.get("ips") == ["10.0.2.7"] for d in r.dev)


def test_rack_equipment_is_a_device_although_it_is_one_dimensional(draw):
    def build(p):
        ids = []
        for y in (200, 600):
            s = p.sid()
            x0, yy = p.P(300, y)
            p.shapes.append(Sh(s, one_d=((x0, yy), (x0 + 2, yy)), master=RACK,
                               children=[Sh(s * 100 + 1, 1, 0.1, 2, 0.2), Sh(s * 100 + 2, 0.5, 0.1, 0.3, 0.1)]))
            p.geo[s] = (400, y, 200, 20)
            ids.append(s)
        p.link(*ids, master=CONN)
    r = draw(build)
    assert [d["type"] for d in r.dev] == ["switch", "switch"] and len(r.links) == 1


def test_symbol_of_loose_strokes_stays_one_device(draw):
    def build(p):
        s = p.sid()
        parts = [Sh(100 + i, 0.1 * i + 0.1, 0.3, 0.15, 0.4) for i in range(4)]
        parts += [Sh(110 + i, one_d=((0.1 * i, 0.1), (0.1 * i + 0.2, 0.5))) for i in range(4)]
        p.shapes.append(Sh(s, *p.P(300, 300), 0.6, 0.6, children=parts))
        p.geo[s] = (300, 300, 60, 60)
        p.text(300, 345, "host-a")
        p.link(s, dev(p, SW, 600, 300, "sw1"), glue=(False, True))
    r = draw(build)
    assert r.names == {"host-a", "sw1"} and r.pairs == {("host-a", "sw1"): 1}


# ================================================================= titles and captions
def test_text_above_an_area_is_its_title(draw):
    def build(p):
        p.box(200, 200, 700, 500, line="#000000")
        p.text(270, 190, "Web tier")
        dev(p, SRV, 300, 350, "web1")
        dev(p, SRV, 500, 350, "web2")
    r = draw(build)
    assert r.zones == ["Web tier"] and r.zone == {"web1": "Web tier", "web2": "Web tier"}


def test_large_heading_is_the_page_title(draw):
    def build(p):
        for x, n in ((200, "a1"), (400, None), (600, "c1"), (800, "d1")):
            s = p.dev(FW if n is None else SRV, x, 200, size=(40, 40))
            if n:
                p.shapes.append(Sh(p.sid(), *p.P(x, 240), 0.5, 0.16, text=n, font=8, pattern=0, fill_pattern=0, geom=None))
        p.shapes.append(Sh(p.sid(), *p.P(420, 110), 3, 0.4, text="Office Network Plan", font=20, pattern=0, fill_pattern=0, geom=None))
    r = draw(build)
    assert "Office Network Plan" not in r.names
    page = next(v["props"] for v in r.res.graph.nodes.values() if v["label"] == "Page")
    assert page["title"] == "Office Network Plan"


def test_overlapping_areas_the_deeper_one_counts(draw):
    def build(p):
        p.box(100, 100, 900, 420, text="North", line="#000000")
        p.box(120, 380, 920, 720, text="South", line="#000000")
        dev(p, SRV, 300, 250, "n1")
        dev(p, SRV, 500, 405, "s1")
        dev(p, SRV, 300, 600, "s2")
    assert draw(build).zone == {"n1": "North", "s1": "South", "s2": "South"}


# ================================================================= links
def circles(p, marks):
    for x, y, n in marks:
        p.bubble(x, y, str(n))


def test_step_numbers_along_arrows_are_no_connection_bubbles(draw):
    def build(p):
        xs = [100, 300, 500, 700, 900]
        for row, y in enumerate((200, 500)):                        # the same steps explained twice
            ids = [dev(p, SRV, x, y, f"h{row}{i}") for i, x in enumerate(xs)]
            for i, (a, b) in enumerate(zip(ids, ids[1:])):
                p.link(a, b, arrows=(0, 4))
                p.bubble(xs[i] + 35, y - 14, str(i + 1), r=10)
    r = draw(build)
    assert len(r.links) == 8 and not any(x["props"].get("via_reference") for x in r.links)


def test_real_connection_bubbles_still_connect(draw):
    def build(p):
        for i in range(1, 4):
            a, b = dev(p, SRV, 100, 180 * i, f"a{i}"), dev(p, SW, 900, 180 * i, f"b{i}")
            p.link(a, p.bubble(250, 180 * i, str(i)))
            p.link(b, p.bubble(700, 180 * i, str(i)))
    assert draw(build).pairs == {("a1", "b1"): 1, ("a2", "b2"): 1, ("a3", "b3"): 1}


def test_people_drawn_as_circles_are_not_joined(draw):
    def build(p):
        for y in (200, 500):
            u = p.bubble(150, y, "User", r=25)
            p.link(u, dev(p, SRV, 500, y, f"web{y}"))
    r = draw(build)
    assert not any(x["props"].get("via_reference") for x in r.links) and len(r.links) == 2


def test_site_link_with_two_arms_is_a_link(draw):
    def build(p):
        for x, n in ((150, "Seattle"), (850, "Toronto")):
            dev(p, CLOUD, x, 300, n)
        s = p.sid()
        cx, cy = p.P(500, 300)
        p.shapes.append(Sh(s, cx, cy, 1.2, 0.8, master=OVAL, text="Seattle-Toronto\nCost 100", children=[
            Sh(501, one_d=((0.1, 0.4), (-2.0, 0.4))), Sh(502, one_d=((1.1, 0.4), (3.2, 0.4))), Sh(503, 0.6, 0.4, 1.2, 0.8)]))
    r = draw(build)
    assert r.pairs == {("Seattle", "Toronto"): 1} and r.links[0]["props"]["cost"] == 100


def test_unglued_arms_of_an_ethernet_bar(draw):
    def build(p):
        for x, n in ((300, "pc1"), (500, "pc2"), (700, "pc3")):
            dev(p, PC, x, 300)
            p.text(x, 262, n)
        cx, cy = p.P(500, 500)
        # two arms end at pc1 and pc2; a third one is not pulled out of the bar; nothing points at pc3
        p.shapes.append(Sh(p.sid(), cx, cy, 5, 0.2, master=BAR, children=[
            Sh(601, 2.5, 0.1, 5, 0.2), Sh(602, 2.5, 0.1, 5, 0.2, geom=[(0.5, 0.1), (0.5, 1.75)]),
            Sh(603, 2.5, 0.1, 5, 0.2, geom=[(2.5, 0.1), (2.5, 1.75)]), Sh(604, 2.5, 0.1, 5, 0.2, geom=[(1, 0.1), (2, 0.1)])]))
    r = draw(build)
    assert sorted(n for pair in r.pairs for n in pair if n.startswith("pc")) == ["pc1", "pc2"]


def test_connector_drawn_by_its_parts(draw):
    """The end cells of the group point into empty space, the line people see ends at the server."""
    def build(p):
        a, b = dev(p, PC, 300, 200, None), dev(p, SRV, 300, 600, "http")
        p.text(345, 200, "web")
        s = p.sid()
        (x0, y0), (x1, y1) = p.P(300, 225), p.P(520, 580)            # stale end: 220 px right of the server
        ang, L = math.atan2(y1 - y0, x1 - x0), math.dist((x0, y0), (x1, y1))

        def loc(x, y):
            px, py = p.P(x, y)
            return ((px - x0) * math.cos(ang) + (py - y0) * math.sin(ang), -(px - x0) * math.sin(ang) + (py - y0) * math.cos(ang))
        g = Sh(s, one_d=((x0, y0), (x1, y1)), master=CHANNEL, children=[
            Sh(701, one_d=(loc(300, 225), loc(300, 390))), Sh(702, one_d=(loc(300, 410), loc(300, 578))), Sh(703, *loc(300, 400), 0.2, 0.2)])
        xml = g.xml                                                 # the group itself has no outline
        g.xml = lambda: re.sub('<Section N="Geometry".*?</Section>', "", xml(), count=1, flags=re.S)
        p.shapes.append(g)
        p.connects.append((s, "BeginX", a, "PinX"))
    assert draw(build).pairs == {("http", "web"): 1}


def test_loose_end_near_its_own_device_is_not_a_loop(draw):
    def build(p):
        a = dev(p, FW, 300, 300, "fw1")
        dev(p, SW, 700, 300, "sw1")
        p.line([(345, 300), (352, 300)], glue=(a, None))             # a stub that leads nowhere
    r = draw(build)
    assert not any(x["a"] == x["b"] for x in r.links)


def test_glued_loop_is_kept_and_reported(draw):
    def build(p):
        a = dev(p, SW, 300, 300, "sw1")
        dev(p, SW, 700, 300, "sw2")
        p.line([(280, 293), (280, 240), (320, 240), (320, 293)], glue=(a, a))
    assert "self-loop" in draw(build).kinds


# ================================================================= converted binary files
def test_loose_pieces_of_a_converted_symbol_are_put_together():
    page = MPage(index=1, name="p", width=11, height=8.5)

    def add(x0, y0, x1, y1, text="", one_d=False, hidden=False):
        s = Shape(sid=str(len(page.shapes) + 1), parent=None, bbox=(x0, y0, x1, y1), text=text, is_1d=one_d, hidden=hidden)
        s.z = len(page.shapes) + 1
        page.shapes[s.sid] = s
        page.roots.append(s.sid)
    for ox in (1, 4):                                               # two symbols, one right after the other
        add(ox, 1, ox + 1, 2)
        add(ox + 0.1, 1.1, ox + 0.9, 1.5)
        add(ox + 0.2, 1.4, ox + 0.8, 1.9)
        add(ox + 0.3, 1.2, ox + 0.5, 1.6, one_d=True)
        add(ox + 0.1, 1.0, ox + 0.4, 1.3)
    add(2.0, 1.5, 4.0, 1.5, one_d=True)                             # the cable between them
    add(1, 0.6, 2, 0.8, text="host-a")
    regroup_symbols(page)
    groups = [page.shapes[r] for r in page.roots if page.shapes[r].children]
    assert [len(g.children) for g in groups] == [5, 5]
    assert [g.bbox for g in groups] == [(1, 1, 2, 2), (4, 1, 5, 2)]
    assert len(page.roots) == 4


def test_invisible_shapes_of_a_converted_file(tmp_path):
    f = tmp_path / "x.fodg"
    line = '<draw:line draw:layer="layout" {} svg:x1="1cm" svg:y1="1cm" svg:x2="5cm" svg:y2="1cm"/>'
    f.write_text('<?xml version="1.0"?><o:document xmlns:o="urn:o" xmlns:draw="urn:d" xmlns:svg="urn:s" xmlns:x="urn:x"><draw:page draw:name="p">'
                 + line.format('x:display="none"') + line.format("") + '</draw:page></o:document>', encoding="utf-8")
    assert [s.hidden for s in read_fodg(str(f)).pages[0].shapes.values()] == [True, False]
