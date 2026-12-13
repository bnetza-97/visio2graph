"""Application cases and regression tests distilled from real diagrams.

Three groups:
  1. example diagrams shipped with the project (always run)
  2. small purpose-built drawings for individual behaviours (always run)
  3. public real-world files (run when tests/corpus exists - see tests/fetch_corpus.sh)
"""
import glob
import os
import sys

import pytest

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

import make_examples                                    # noqa: E402
from make_examples import Page, MASTERS, SW, PC, RTR, L3, CONN   # noqa: E402
from vsdx_builder import Sh, write_vsdx                 # noqa: E402
from drawio2vsdx import convert as drawio_convert, score as drawio_score   # noqa: E402
from visio2graph.app import run                         # noqa: E402
from visio2graph.config import load_config, merge       # noqa: E402
from visio2graph.extract import extract, norm_interface  # noqa: E402
from visio2graph.rules import validate                  # noqa: E402

CASES = os.path.join(ROOT, "examples", "cases")
CORPUS = os.environ.get("V2G_CORPUS", os.path.join(HERE, "corpus"))
needs_corpus = pytest.mark.skipif(not os.path.isdir(CORPUS), reason="run tests/fetch_corpus.sh to enable")


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def ex(tmp_path_factory):
    d = str(tmp_path_factory.mktemp("examples"))
    return d, make_examples.build(d)


def G(res):
    g = res.graph
    by = g.nodes
    dev = {n["props"].get("name"): n for n in by.values() if n["label"] == "Device" and n["props"].get("name")}
    zone_of = {r["a"]: by[r["b"]]["props"].get("name") for r in g.rels.values() if r["type"] == "IN_ZONE"}
    links = [r for r in g.rels.values() if r["type"] == "CONNECTED_TO"]
    return g, dev, zone_of, links


def find_link(res, a, b, page=None):
    """Link between two devices given by name or uid; returned oriented a -> b."""
    g = res.graph
    def ident(uid):
        return {uid, g.nodes[uid]["props"].get("name")}
    for r in g.rels.values():
        if r["type"] != "CONNECTED_TO" or (page and not r["props"].get("page", "").endswith("#" + page)):
            continue
        p = r["props"]
        if a in ident(r["a"]) and b in ident(r["b"]):
            return p.get("a_interface"), p.get("b_interface"), p
        if a in ident(r["b"]) and b in ident(r["a"]):
            return p.get("b_interface"), p.get("a_interface"), p
    return None


def one_page(tmp_path, build, name="t.vsdx", w=1200, h=800):
    p = Page(w, h)
    build(p)
    path = str(tmp_path / name)
    write_vsdx(path, MASTERS, [{"name": "p", "w": p.w, "h": p.h, "shapes": p.shapes, "connects": p.connects}])
    return path


# =============================================================== 1. shipped example diagrams
def test_all_case_configs_are_valid():
    files = sorted(glob.glob(os.path.join(CASES, "*.yaml")))
    assert len(files) >= 4
    for f in files:
        assert validate(load_config(f)) == [], f


def test_case_branch_addressing(ex):
    d, truth = ex
    res = run([os.path.join(d, "branch_wan.vsdx")], load_config(os.path.join(CASES, "branch_addressing.yaml")))
    g, dev, zone_of, links = G(res)
    assert len([n for n in g.nodes.values() if n["label"] == "Device"]) == len(truth["devices"]) + 1    # + Internet
    for name, t in truth["devices"].items():
        n = dev[name]
        # the gateway and the mask in each caption must not be mistaken for addresses of the device
        assert n["props"]["ips"] == [t["ip"]], name
        assert n["props"]["type"] == t["type"], name
        assert zone_of.get(n["uid"]) == t["zone"], name
    assert dev["CT-PC1"]["props"]["gateways"] == ["10.93.2.1"] and dev["CT-PC1"]["props"]["cidrs"] == ["10.93.2.0/28"]
    zones = {n["props"]["name"]: n["props"] for n in g.nodes.values() if n["label"] == "Zone"}
    assert {k: v.get("cidrs", [None])[0] if v.get("cidrs") else None for k, v in zones.items()} == truth["zones"]
    assert zones["IT DEPARTMENT"]["type"] == "department" and zones["CAPE TOWN"]["type"] == "site"
    part_of = {(g.nodes[r["a"]]["props"]["name"], g.nodes[r["b"]]["props"]["name"]) for r in g.rels.values() if r["type"] == "PART_OF"}
    assert part_of == {("IT DEPARTMENT", "GAUTENG"), ("HR DEPARTMENT", "GAUTENG"), ("PROCUREMENT", "GAUTENG")}
    # PCs that meet their switch on a shared line (one of them through a line that is not glued at all)
    for pc in ("CT-PC1", "CT-PC2", "CT-PC3", "CT-PC4", "CT-PC5", "CT-R1"):
        assert find_link(res, pc, "CT-SW1"), pc
    assert find_link(res, "EC-PC5", "EC-SW1")            # two separately drawn lines meeting tip to tip
    assert find_link(res, "FW1", "SW1-GAUTENG") and find_link(res, "INTERNET", "R1-GAUTENG")
    assert not [n for n in g.nodes.values() if n["label"] == "Segment"]
    assert not [r for r in g.review if r["severity"] == "warn"]


def test_case_cisco_ports(ex):
    d, _ = ex
    res = run([os.path.join(d, "cisco_ports.vsdx")], load_config(os.path.join(CASES, "cisco_ports.yaml")))
    g, dev, _, links = G(res)
    devices = [n for n in g.nodes.values() if n["label"] == "Device"]
    assert len(devices) == 10 and len(links) == 13
    unnamed = [n for n in devices if not n["props"].get("name")]
    assert len(unnamed) == 7                                         # most devices have no host name ...
    assert not any(r["kind"] in ("unnamed-device", "unknown-type") for r in g.review)   # ... which is fine
    core1 = next(n for n in devices if n["props"].get("ips") == ["10.0.0.1"])
    core2 = next(n for n in devices if n["props"].get("ips") == ["10.0.0.2"])
    assert len(core1["props"]["pages"]) == 2                         # nameless core recognised on page 2 by its address
    c1, c2 = core1["uid"], core2["uid"]
    # one label per end; twin parallel links each keep their own pair
    twins = sorted((p.get("a_interface"), p.get("b_interface")) for r in links for p in [r["props"]]
                   if {r["a"], r["b"]} == {c1, c2})
    assert twins == [("Te1/1/1", "Te1/1/1"), ("Te1/1/2", "Te1/1/2")]
    assert any(r["props"].get("interfaces") == ["Po1"] for r in links if {r["a"], r["b"]} == {c1, c2})
    # a pair written on the connector, top device first
    assert find_link(res, c1, "DSW-A", "Core")[:2] == ("Gi1/0/1", "Gi0/1")
    assert find_link(res, c1, "DSW-A", "Core")[2]["interface_order_guessed"] is True
    assert find_link(res, c2, "DSW-B")[:2] == ("Gi1/0/1", "Gi0/1")
    # unglued cross links with single-letter spellings ("G1/0/2")
    assert find_link(res, c1, "DSW-B")[:2] == ("Gi1/0/2", "Gi0/2")
    assert find_link(res, c2, "DSW-A")[:2] == ("Gi1/0/2", "Gi0/2")
    # long spellings are normalised; bare port numbers are accepted; dashed link typed by the case config
    acc = sorted((find_link(res, "DSW-A", n["uid"]) or find_link(res, "DSW-B", n["uid"]) or (None, None, {}))[:2]
                 for n in unnamed if n["props"]["type"] == "switch" and n["uid"] not in (c1, c2))
    assert acc == [("Fa0/1", "1/1/1"), ("Fa0/1", "Gi0/1"), ("Fa0/2", "Gi0/1"), ("Fa0/2", "Gi0/1")]
    assert sum(1 for r in links if r["props"].get("type") == "standby") == 1
    # the same link drawn again on page 2 with other spellings maps onto the same Interface nodes
    assert find_link(res, c1, "DSW-A", "Server access")[:2] == ("Gi1/0/1", "Gi0/1")
    ifs = [n["uid"] for n in g.nodes.values() if n["label"] == "Interface"]
    assert ifs.count("if:dev:dsw-a:gi0/1") == 1 and "if:dev:dsw-a:gi0/10" in ifs and "if:dev:esx01:vmnic0" in ifs
    # a single port name in the middle of a link stays a property of the link
    assert any(r["props"].get("interfaces") == ["Gi0/5"] and not r["props"].get("a_interface") for r in links)
    assert next(n for n in devices if n["props"].get("ips") == ["192.168.40.2"])["props"]["type"] == "switch"


# =============================================================== 2. individual behaviours
@pytest.mark.parametrize("raw,want", [
    ("GigabitEthernet1/0/1", "Gi1/0/1"), ("Gig 0/1", "Gi0/1"), ("G0/1", "Gi0/1"), ("gi1/0/24", "Gi1/0/24"),
    ("TenGigabitEthernet1/1/1", "Te1/1/1"), ("Te1/1/1", "Te1/1/1"), ("FastEthernet0/24", "Fa0/24"), ("f0/1", "Fa0/1"),
    ("Port-channel10", "Po10"), ("Po10", "Po10"), ("Serial0/0/0", "Se0/0/0"), ("s0/0/1", "Se0/0/1"),
    ("Ethernet1/1", "Eth1/1"), ("E1/1", "Eth1/1"), ("Loopback0", "Lo0"), ("Hu1/0/49", "Hu1/0/49"),
    ("ge-0/0/1", "ge-0/0/1"), ("xe-0/0/0.100", "xe-0/0/0.100"), ("ae0", "ae0"), ("mgmt0", "mgmt0"),
    ("port1", "port1"), ("1/0/24", "1/0/24"), ("Gi0/0.10", "Gi0/0.10"), ("vmnic0", "vmnic0")])
def test_port_name_spellings(cfg, raw, want):
    assert extract(raw, cfg).get("interfaces") == [want]
    assert norm_interface(raw, cfg) == want


@pytest.mark.parametrize("text", ["Core Switch 1", "SW1", "E1", "S1", "T1 line", "Rev 1.2", "Server 2", "db01",
                                  "10.1.1.1", "Building 7", "Rack 12", "Floor 3", "DMZ"])
def test_ordinary_text_is_not_a_port(cfg, text):
    assert extract(text, cfg).get("interfaces") == []


def test_caption_with_mask_and_gateway(cfg):
    e = extract("CT-PC1\n10.93.2.5\n255.255.255.240\nGateway:10.93.2.1", cfg)
    assert (e.hostname, e.get("ips"), e.get("gateways"), e.get("cidrs")) == ("CT-PC1", ["10.93.2.5"], ["10.93.2.1"], ["10.93.2.0/28"])
    e = extract("FREE STATE\n10.93.3.0/28\n255.255.255.240", cfg)
    assert (e.residual, e.get("cidrs"), e.get("ips")) == (["FREE STATE"], ["10.93.3.0/28"], [])
    assert extract("default gw 192.168.1.254", cfg).get("ips") == []
    assert "hostname" not in extract("Vlan10", cfg).kinds and extract("Vlan10", cfg).get("vlans") == [10]


def test_switches_can_be_turned_off_by_name(cfg):
    off = merge(cfg, {"disable_extractors": ["port-number"], "disable_rules": ["sw"]})
    assert extract("1/1/1", off).get("interfaces") == [] and extract("1/1/1", cfg).get("interfaces") == ["1/1/1"]


def test_connector_text_order_options(tmp_path, cfg):
    def build(p):
        a, b = p.dev(SW, 800, 300, text="right"), p.dev(SW, 200, 300, text="left")
        p.line([(777, 300), (223, 300)], glue=(a, b), master=CONN, text="Gi0/1 - Gi0/2")     # drawn right-to-left
    path = one_page(tmp_path, build)
    assert find_link(run([path], cfg), "left", "right")[:2] == ("Gi0/1", "Gi0/2")            # reading order
    r = run([path], merge(cfg, {"edges": {"text_interface_order": "begin_end"}}))
    assert find_link(r, "right", "left")[:2] == ("Gi0/1", "Gi0/2")                            # Visio begin point
    r = run([path], merge(cfg, {"edges": {"text_interface_order": "none"}}))
    assert find_link(r, "left", "right")[2]["interfaces"] == ["Gi0/1", "Gi0/2"]


def test_port_label_goes_to_nearest_end_not_to_the_device(tmp_path, cfg):
    """A port label right beside a nameless device must not become that device's name."""
    def build(p):
        a, b = p.dev(SW, 200, 300), p.dev(SW, 900, 300)
        p.line([(223, 300), (877, 300)], glue=(a, b), master=CONN)
        p.text(262, 288, "Gi1/0/48")
        p.text(840, 288, "Te1/1/4")
    res = run([one_page(tmp_path, build)], cfg)
    g, dev, _, links = G(res)
    assert dev == {} and len(links) == 1
    assert {links[0]["props"]["a_interface"], links[0]["props"]["b_interface"]} == {"Gi1/0/48", "Te1/1/4"}


def test_column_of_switches_with_captions_between(tmp_path, cfg):
    """Captions sit above each switch; every caption is as close to the switch above as to the one below.
    Only the end of the column disambiguates - the joint matching must propagate that."""
    def build(p):
        up = p.dev(L3, 250, 400, text="dist")
        for i in range(6):
            y = 150 + i * 80
            s = p.dev(SW, 600, y)
            p.text(560, y - 38, f"bldg-{i + 1}", w=140)
            p.line([(290, 400), (577, y)], glue=(up, s), master=CONN)
    res = run([one_page(tmp_path, build)], cfg)
    units = res.pages[0][2]
    got = {u.name: round(u.c[1], 2) for u in units if u.role == "node" and u.name.startswith("bldg")}
    want = {f"bldg-{i + 1}": round(8 - (150 + i * 80) / 100, 2) for i in range(6)}
    assert got == want
    assert res.pages[0][1].learned_direction == {"above": 6}


def test_legend_is_ignored(tmp_path, cfg):
    def build(p):
        p.box(50, 50, 330, 260, fill="#ffffff")
        p.text(190, 70, "Legend")
        for i, (m, t) in enumerate(((RTR, "Router"), (SW, "Switch"), (PC, "Workstation"))):
            p.dev(m, 90, 110 + i * 50)
            p.text(200, 110 + i * 50, t)
        a, b = p.dev(RTR, 600, 300, text="r1"), p.dev(SW, 900, 300, text="s1")
        p.line([(643, 300), (877, 300)], glue=(a, b), master=CONN)
    res = run([one_page(tmp_path, build)], cfg)
    g, dev, _, links = G(res)
    assert set(dev) == {"r1", "s1"} and len([n for n in g.nodes.values() if n["label"] == "Device"]) == 2
    assert not [n for n in g.nodes.values() if n["label"] == "Zone"]


def test_link_that_ends_on_an_area_box(tmp_path, cfg):
    def build(p):
        box = p.box(600, 150, 1000, 450, text="Users\n172.16.0.0/20")
        p.dev(PC, 700, 300)
        p.dev(PC, 850, 300)
        sw = p.dev(SW, 250, 300, text="acc-1")
        p.line([(273, 300), (600, 300)], glue=(sw, box), master=CONN, text="172.16.0.0/20")       # glued to the box
        sw2 = p.dev(SW, 250, 500, text="acc-2")
        p.line([(273, 500), (598, 440)])                                                           # stops at its border
    res = run([one_page(tmp_path, build)], cfg)
    g, dev, _, links = G(res)
    ends = {(g.nodes[r["a"]]["props"]["name"], g.nodes[r["b"]]["label"], r["props"]["how_b"]) for r in links}
    assert ends == {("acc-1", "Zone", "glue"), ("acc-2", "Zone", "snap-area")}


def test_same_caption_on_one_page_is_not_one_device(tmp_path, cfg):
    def build(p):
        a = p.dev(SW, 200, 300, text="Distribution")
        b = p.dev(SW, 800, 300, text="Distribution")
        p.line([(223, 300), (777, 300)], glue=(a, b), master=CONN)
    res = run([one_page(tmp_path, build)], cfg)
    g, _, _, links = G(res)
    assert len([n for n in g.nodes.values() if n["label"] == "Device"]) == 2 and links[0]["a"] != links[0]["b"]
    assert any(r["kind"] == "repeated-name" for r in g.review)
    merged = run([one_page(tmp_path, build)], merge(cfg, {"merge": {"same_page": True}}))
    assert len([n for n in merged.graph.nodes.values() if n["label"] == "Device"]) == 1


def test_names_in_other_scripts_stay_distinct(tmp_path, cfg):
    def build(p):
        for i, name in enumerate(("คณะเกษตรศาสตร์", "หอพักชาย", "Вокзал", "機房一", "機房二")):
            p.dev(SW, 150 + i * 200, 300, text=name)
    res = run([one_page(tmp_path, build)], cfg)
    uids = [n["uid"] for n in res.graph.nodes.values() if n["label"] == "Device"]
    assert len(set(uids)) == 5 and "dev:หอพักชาย" in uids
    from visio2graph import export
    assert "dev:機房一" in "\n".join(export.cypher_statements(res.graph))


def test_empty_shape_data_is_not_the_string_zero(tmp_path, cfg):
    """Visio stores an unset Shape Data field as V="0" F="No Formula"."""
    import zipfile
    def build(p):
        p.dev(SW, 300, 300, props={"NetworkName": "PLACEHOLDER", "IPAddress": "PLACEHOLDER2"})
        p.dev(SW, 600, 300, props={"NetworkName": "PLACEHOLDER", "IPAddress": "PLACEHOLDER2"})
    path = one_page(tmp_path, build)
    out = str(tmp_path / "nf.vsdx")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(out, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename.endswith("page1.xml"):
                data = data.replace(b'V="PLACEHOLDER2"', b'V="0" F="No Formula"').replace(b'V="PLACEHOLDER"', b'V="0" F="No Formula"')
            zout.writestr(item, data)
    res = run([out], cfg)
    devs = [n for n in res.graph.nodes.values() if n["label"] == "Device"]
    assert len(devs) == 2 and all(not n["props"].get("name") and "sd_networkname" not in n["props"] for n in devs)


def test_plain_boxes_case(tmp_path):
    def build(p):
        a = p.sid(); p.shapes.append(Sh(a, 3, 5, 1.6, 0.7, text="edge-1\ncisco ISR4451"))
        b = p.sid(); p.shapes.append(Sh(b, 7, 5, 1.6, 0.7, text="dist-1\ncisco WS-C6509"))
        c = p.sid(); p.shapes.append(Sh(c, 7, 2.5, 1.6, 0.7, text="perimeter\nPA-3220"))
        p.line([(380, 300), (620, 300)], text="GE1/2 - GE0/10")
        p.line([(700, 337), (700, 513)])
    res = run([one_page(tmp_path, build)], load_config(os.path.join(CASES, "plain_boxes.yaml")))
    g, dev, _, links = G(res)
    assert {k: v["props"]["type"] for k, v in dev.items()} == {"edge-1": "router", "dist-1": "switch", "perimeter": "firewall"}
    assert find_link(res, "edge-1", "dist-1")[:2] == ("Gi1/2", "Gi0/10") and find_link(res, "dist-1", "perimeter")


DRAWIO = """<mxfile><diagram name="p"><mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>
<mxCell id="a" value="core-1" style="shape=mxgraph.cisco19.rect;prIcon=l3_switch;verticalLabelPosition=bottom;" vertex="1" parent="1"><mxGeometry x="100" y="100" width="80" height="80" as="geometry"/></mxCell>
<mxCell id="b" value="acc-1" style="shape=mxgraph.cisco19.rect;prIcon=workgroup_switch;" vertex="1" parent="1"><mxGeometry x="600" y="100" width="80" height="80" as="geometry"/></mxCell>
<mxCell id="c" value="acc-2" style="shape=mxgraph.cisco19.rect;prIcon=workgroup_switch;" vertex="1" parent="1"><mxGeometry x="600" y="400" width="80" height="80" as="geometry"/></mxCell>
<mxCell id="e1" style="endArrow=none;" edge="1" parent="1" source="a" target="b"><mxGeometry relative="1" as="geometry"/></mxCell>
<mxCell id="e1s" value="Gi1/0/1" style="edgeLabel;" vertex="1" connectable="0" parent="e1"><mxGeometry x="-0.6" relative="1" as="geometry"/></mxCell>
<mxCell id="e1t" value="Gi0/49" style="edgeLabel;" vertex="1" connectable="0" parent="e1"><mxGeometry x="0.6" relative="1" as="geometry"/></mxCell>
<mxCell id="e2" style="endArrow=none;" edge="1" parent="1" source="a" target="c"><mxGeometry relative="1" as="geometry"/></mxCell>
<mxCell id="e2s" value="Gi1/0/2" style="edgeLabel;" vertex="1" connectable="0" parent="e2"><mxGeometry x="-0.6" relative="1" as="geometry"/></mxCell>
<mxCell id="e2t" value="Gi0/49" style="edgeLabel;" vertex="1" connectable="0" parent="e2"><mxGeometry x="0.6" relative="1" as="geometry"/></mxCell>
</root></mxGraphModel></diagram></mxfile>"""


def test_drawio_scoring_tool(tmp_path, cfg):
    """The tool used for the corpus evaluation: draw.io in, untidy Visio + ground truth out, scored."""
    src = tmp_path / "s.drawio"
    src.write_text(DRAWIO)
    for kw in ({}, {"unglue": 1.0}, {"detach": 1.0}, {"unglue": 1.0, "detach": 1.0, "masters": "none"}):
        truth = drawio_convert(str(src), str(tmp_path / "s.vsdx"), **kw)
        r = drawio_score(truth, run([str(tmp_path / "s.vsdx")], cfg).pages[0][2], cfg)
        assert (r["nodes_found"], r["names_ok"], r["links_ok"], r["end_labels_ok"], r["links_extra"]) == (3, 3, 2, 4, 0), kw


# =============================================================== 3. public real-world files
def _corpus(pattern):
    return sorted(glob.glob(os.path.join(CORPUS, pattern), recursive=True))


@needs_corpus
def test_real_visio_files_all_parse(cfg, tmp_path):
    """Every genuine Visio file must be read without an exception. Deliberately damaged files (fuzzer
    output in the Apache POI set) may be rejected, but only with a clean per-file error."""
    files = [f for pat in ("dave-howard_vsdx/**/*.vsd[xm]", "LibreOffice_libvisio/**/*.vsdx", "apache_poi/**/*.vsd[xm]",
                           "pondzod/**/*.vsdx") for f in _corpus(pat)]
    assert len(files) >= 40
    bad = []
    for f in files:
        res = run([f], cfg, outdir=str(tmp_path))
        if res.errors and "clusterfuzz" not in f:
            bad.append(res.errors[0])
    assert bad == []


@needs_corpus
def test_real_legacy_vsd_files_via_libreoffice(cfg, tmp_path):
    import shutil
    if not (shutil.which("soffice") or shutil.which("libreoffice")):
        pytest.skip("LibreOffice not installed")
    files = [f for f in _corpus("LibreOffice_libvisio/**/*.vsd") + _corpus("apache_poi/**/*.vsd") if "clusterfuzz" not in f]
    assert len(files) >= 25
    shapes = 0
    for f in files:
        res = run([f], cfg, outdir=str(tmp_path))
        assert not res.errors, f
        shapes += sum(len(p.shapes) for p in res.docs[0].pages)
    assert shapes > 2000


@needs_corpus
def test_real_hand_drawn_campus_diagram():
    f = _corpus("pondzod/file_temp/network diagram.vsdx")[0]
    res = run([f], load_config(os.path.join(CASES, "campus_captions.yaml")))
    g, dev, _, links = G(res)
    devices = [n for n in g.nodes.values() if n["label"] == "Device"]
    types = {}
    for n in devices:
        types[n["props"]["type"]] = types.get(n["props"]["type"], 0) + 1
    assert len(devices) == 60 and not any(n["props"]["type"] == "unknown" for n in devices)
    assert types["access_switch"] == 22 and types["firewall"] == 3 and types["server"] == 10 and types["router"] == 2
    acc = [n for n in devices if n["props"]["type"] == "access_switch"]
    assert sum(1 for n in acc if n["props"].get("name")) >= 20            # building captions found their switch
    assert len({n["props"]["name"] for n in acc if n["props"].get("name")}) >= 20   # ... one each
    assert not any(n["props"].get("name") == "0" or "sd_manufacturer" in n["props"] for n in devices)
    assert len([n for n in g.nodes.values() if n["label"] == "Subnet"]) == 27
    assert len([n for n in g.nodes.values() if n["label"] == "Zone"]) == 4
    assert 65 <= len(links) <= 80
    assert sum(1 for r in links if g.nodes[r["b"]]["label"] == "Zone" and r["props"].get("cidrs")) >= 15   # access subnet -> user area
    # servers hang off the DMZ / Data Center bars, which carry exactly one switch each
    assert sum(1 for r in links if r["props"].get("segment") in ("DMZ", "Data Center")) >= 7
    assert sum(1 for r in g.review if r["kind"] == "dangling-link") == 1


def _score_set(files, cfg, tmp_path, **kw):
    tot = {}
    for f in files:
        out = str(tmp_path / "x.vsdx")
        try:
            truth = drawio_convert(f, out, **kw)
        except Exception:
            continue
        r = drawio_score(truth, run([out], cfg).pages[0][2], cfg)
        for k, v in r.items():
            if k != "wrong":
                tot[k] = tot.get(k, 0) + v
    return tot


MODES = {"tidy": {}, "no glue": {"unglue": 1.0}, "loose captions": {"detach": 1.0},
         "messy": {"unglue": 0.5, "detach": 0.5, "drop_names": 0.3, "label_shift": 0.1},
         "no stencils, messy": {"unglue": 0.5, "detach": 0.5, "drop_names": 0.3, "masters": "none"}}


@needs_corpus
@pytest.mark.parametrize("mode", list(MODES))
def test_port_labelled_diagrams_from_cdp_data(cfg, tmp_path, mode):
    files = _corpus("netasservice_nettopo/examples/**/*.drawio") + _corpus("gwoodwa1_netdiag/examples/round-trip/*.drawio")
    t = _score_set(files, cfg, tmp_path, **MODES[mode])
    assert t["links"] >= 75 and t["end_labels"] >= 120
    assert t["links_ok"] == t["links"] and t["links_extra"] == 0
    assert t["nodes_found"] == t["nodes"] and t["names_ok"] == t["names"]
    assert t["end_labels_ok"] >= 0.97 * t["end_labels"]


@needs_corpus
@pytest.mark.parametrize("mode", list(MODES))
def test_hand_made_network_templates(cfg, tmp_path, mode):
    files = _corpus("jgraph_drawio/src/main/webapp/templates/network/*.xml")
    t = _score_set(files, cfg, tmp_path, **MODES[mode])
    assert t["links"] >= 450
    assert t["links_ok"] >= 0.98 * t["links"]
    assert t["nodes_found"] >= 0.96 * t["nodes"]
    assert t["names_ok"] >= 0.88 * t["names"]
