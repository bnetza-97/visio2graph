"""Things that go wrong with real files: damaged content, odd values, several unrelated networks in one file,
the same file name twice, hostile text - and that the same input always gives the same result."""
import collections
import json
import os
import random
import sys

import pytest

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

import fuzz                                                     # noqa: E402
import make_examples3 as mk                                     # noqa: E402
from make_examples import Page                                  # noqa: E402
from vsdx_builder import Sh, write_vsdx                         # noqa: E402
from visio2graph.app import run, write_outputs, enrich_links, load_overrides, clean_overrides, safe_key   # noqa: E402
from visio2graph.cli import main as cli                         # noqa: E402
from visio2graph.config import load_config, merge               # noqa: E402
from visio2graph.extract import extract, to_mbps                # noqa: E402
from visio2graph.readers.common import fnum                     # noqa: E402
from visio2graph import export                                  # noqa: E402

EX = os.path.join(ROOT, "examples", "diagrams")
FILES = sorted(os.path.join(EX, f) for f in os.listdir(EX) if f.endswith(".vsdx"))


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def devices(g):
    return sorted((n["uid"], n["props"].get("name"), tuple(n["props"].get("ips") or ()), len(n["props"].get("pages") or []))
                  for n in g.nodes.values() if n["label"] == "Device")


def save(tmp_path, pages, name="m.vsdx"):
    path = str(tmp_path / name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_vsdx(path, mk.M, [{"name": n, "w": p.w, "h": p.h, "shapes": p.shapes, "connects": p.connects} for n, p in pages])
    return path


# =============================================================== same input, same result; output always well-formed
def test_examples_exist_and_convert_cleanly(tmp_path, cfg):
    assert len(FILES) == 7
    res = run(FILES, cfg)
    assert res.errors == [] and fuzz.check(res, cfg, str(tmp_path / "out")) == []
    # seven unrelated networks in one graph: what only looks the same is kept apart, and said so
    by_kind = {k: [r["message"] for r in res.graph.review if r["kind"] == k] for k in ("same-name", "duplicate-ip", "type-conflict")}
    assert len(by_kind["same-name"]) == 1 and by_kind["same-name"][0].startswith("'DMZ' stands for 2 different areas")
    assert len(by_kind["duplicate-ip"]) == 1 and "10.0.0.2 is used by devices of different kinds, kept separate" in by_kind["duplicate-ip"][0]
    assert by_kind["type-conflict"] == []


def test_the_example_command_of_the_manual(tmp_path):
    """examples/demo.yaml: all example drawings at once, nothing joined across files."""
    res = run(FILES, load_config(os.path.join(ROOT, "examples", "demo.yaml")))
    assert res.errors == []
    assert not [r for r in res.graph.review if r["kind"] in ("same-name", "duplicate-ip", "type-conflict")]
    for n in res.graph.nodes.values():
        if n["label"] in ("Device", "Zone"):
            assert len({k.rsplit("#", 2)[0] for k in n["props"]["sources"]}) == 1, n["uid"]


def test_areas_follow_the_merge_settings_like_devices(cfg):
    dmz = lambda **m: [n for n in run(FILES, {**cfg, "merge": {**cfg["merge"], **m}}).graph.nodes.values()
                       if n["label"] == "Zone" and n["props"]["name"] == "DMZ"]
    assert len(dmz()) == 2 and len(dmz(on_conflict="merge")) == 1 and len(dmz(scope="file")) == 2
    assert {tuple(n["props"]["cidrs"]) for n in dmz()} == {("172.16.5.0/24",), ("192.0.2.0/27",)}


def test_two_areas_with_the_same_caption_on_one_page_stay_two(tmp_path, cfg):
    """Found by looking at a real hub-and-spoke drawing: both links went to the same 'Spoke network'."""
    def spokes(name, gap=500):
        p = Page(1200, 400)
        fw = p.dev(mk.FW, 600, 200, text="fw-hub", size=(60, 60))
        for i, x in enumerate((600 - gap, 600 + gap)):
            p.box(x - 130, 80, x + 130, 320, text=name, fill="#e8eef4")
            p.link(fw, p.dev(mk.RTR, x, 200, text=f"rtr-{i}", size=(60, 60)))
        f = str(tmp_path / "hub.vsdx")
        write_vsdx(f, mk.M, [{"name": "Hub", "w": p.w, "h": p.h, "shapes": p.shapes, "connects": p.connects}])
        g = run([f], cfg).graph
        zones = [n["uid"] for n in g.nodes.values() if n["label"] == "Zone"]
        return len(zones), len({r["b"] for r in g.rels.values() if r["type"] == "IN_ZONE" and "rtr" in r["a"]}), [r["kind"] for r in g.review]
    n, used, kinds = spokes("Spoke network")
    assert (n, used) == (2, 2) and "repeated-name" in kinds
    n, used, kinds = spokes("OSPF Area 0")                       # here the name says what it is, wherever it is drawn
    assert (n, used) == (1, 1) and "repeated-name" not in kinds


def test_inside_and_outside_are_red_and_black_only_where_a_gateway_is_drawn(cfg):
    for n in run(FILES, cfg).graph.nodes.values():
        if n["label"] == "Device" and n["props"].get("security_domain"):
            assert any(k.startswith("crypto_sites.vsdx") for k in n["props"]["sources"]), n["uid"]


def test_a_word_a_setting_does_not_know_is_refused(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("context: {scope: file}\n", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        cli(["convert", FILES[0], "-o", str(tmp_path / "o"), "-c", str(f)])
    assert "context.scope: 'file' is not one of document, page" in str(e.value)


def test_a_port_in_use_is_a_clear_message(tmp_path):
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        with pytest.raises(SystemExit) as e:
            cli(["review", FILES[0], "-o", str(tmp_path / "o"), "--port", str(port)])
    assert f"Cannot open the review page on 127.0.0.1:{port}" in str(e.value) and "--port" in str(e.value)


def test_result_does_not_depend_on_run_or_file_order(cfg):
    a = run(FILES, cfg).graph.to_dict()
    b = run(FILES, cfg).graph.to_dict()
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    c = run(FILES[::-1], cfg).graph.to_dict()
    assert {n["uid"] for n in a["nodes"]} == {n["uid"] for n in c["nodes"]}
    key = lambda r: (r["type"], r["a"], r["b"], r["props"].get("uid", ""))
    assert collections.Counter(map(key, a["rels"])) == collections.Counter(map(key, c["rels"]))


def test_damaged_files_never_crash_the_conversion(tmp_path, cfg):
    rng = random.Random(7)
    outcomes = collections.Counter()
    for i in range(70):
        dst = str(tmp_path / f"d{i}.vsdx")
        fuzz.damaged_copy(rng.choice(FILES), dst, rng)
        res = run([dst], cfg)                                   # must not raise, whatever is in the file
        outcomes["rejected" if res.errors else "converted"] += 1
        assert fuzz.check(res, cfg, str(tmp_path / "out")) == []
        os.remove(dst)
    assert outcomes["converted"] > 40


@pytest.mark.parametrize("raw,want", [("NaN", 0.0), ("inf", 0.0), ("-inf", 0.0), ("1e309", 0.0), ("1e9", 0.0), ("abc", 0.0), ("", 0.0),
                                      (None, 0.0), ("2.5", 2.5), ("-3", -3.0), (" 12 ", 12.0)])
def test_numbers_from_the_file_are_finite_and_sane(raw, want):
    assert fnum(raw) == want


def test_odd_values_do_not_become_wrong_data(cfg):
    assert to_mbps("0G") is None and extract("0G uplink", cfg).get("speed_mbps") == []
    assert extract("Vlans 0, 10", cfg).get("vlans") == [10]
    assert safe_key("lat ms/π") == "lat_ms" and safe_key("95th %") == "p_95th" and safe_key("!!") == "prop"
    assert clean_overrides({"a": "x", "b": {"props": "y", "role": "node"}, "c": {"props": {"my key": 1, "e": ""}}, 5: {"type": "router"}}) == \
        {"b": {"role": "node"}, "c": {"props": {"my_key": 1}}, "5": {"type": "router"}}
    assert clean_overrides(["nonsense"]) == {} and clean_overrides(None) == {}


def test_broken_corrections_file_is_a_clear_message(tmp_path):
    p = tmp_path / "overrides.json"
    p.write_text("{not json", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        load_overrides(str(p))
    assert "corrections file" in str(e.value)
    p.write_text('["a list"]', encoding="utf-8")
    assert load_overrides(str(p)) == {}


def test_hostile_text_cannot_break_report_or_exports(tmp_path, cfg):
    p = Page(700, 400)
    a = p.dev(mk.RTR, 150, 200, text="r1</script><script>alert(1)</script>", size=(60, 60))
    b = p.dev(mk.L2, 500, 200, text="sw'1\\\n<!-- x", size=(60, 60))
    ln = p.link(a, b, text="it's \"quoted\" `tick` \\ back")
    path = save(tmp_path, [("p<1>&", p)])
    res = run([path], cfg)
    enrich_links(res.graph, [{"a": "r1</script><script>alert(1)</script>", "b": "sw'1\\", "lat ms": "nan", "a`b": "x'; MATCH (n) DETACH DELETE n //"}], cfg)
    assert fuzz.check(res, cfg, str(tmp_path / "out")) == []
    link = next(r["props"] for r in res.graph.rels.values() if r["type"] == "CONNECTED_TO")
    assert link["lat_ms"] == "nan" and link["a_b"].startswith("x'")                  # "nan" stays text, keys are made safe
    cy = open(tmp_path / "out" / "neo4j" / "import.cypher", encoding="utf-8").read()
    assert "x\\'; MATCH" in cy and "`a_b`" in cy and "`a`b`" not in cy             # the quote is escaped: still one string
    html = open(tmp_path / "out" / "report.html", encoding="utf-8").read()
    data = html[html.index("window.DATA"):]
    assert "<script>alert(1)" not in data and data.count("</script>") == 1 and "<\\/script><\\script>alert(1)" in data


def test_custom_relationship_type_is_made_safe(tmp_path, cfg):
    p = Page(600, 300)
    a, b = p.dev(mk.RTR, 100, 150, text="a1", size=(60, 60)), p.dev(mk.RTR, 500, 150, text="b1", size=(60, 60))
    p.link(a, b, color="#00b050")
    path = save(tmp_path, [("p", p)])
    c = merge(cfg, {"link_rules_prepend": [{"name": "green", "when": {"line_color_name": "green"}, "set": {"type": "fibre", "rel": "dark fibre`) DELETE"}}]})
    res = run([path], c)
    assert [r["type"] for r in res.graph.rels.values() if r["props"].get("type") == "fibre"] == ["DARK_FIBRE___DELETE"]
    assert "MERGE (a)-[e:`DARK_FIBRE___DELETE` {uid: row.props.uid}]->(b)" in "\n".join(export.cypher_statements(res.graph))


# =============================================================== several networks in one file / several files
def site(n, plan=True, pc=".7"):
    p = Page(900, 600)
    if plan:
        p.text(700, 60, f"Notes\nLAN: 10.{n}.0.x /24", w=160)
    sw = p.dev(mk.L2, 300, 300, text=f"SW1\n10.{n}.0.2", size=(60, 60))
    r = p.dev(mk.RTR, 600, 300, text="R1", size=(60, 60))
    ln = p.link(sw, r, master=mk.CONN)
    p.end_label(ln, "b", f"Gi0/0 10.{n}.0.1/24", dist=70, off=-14)
    fw = p.dev(mk.FW, 600, 480, text="FW-HQ\n192.0.2.1", size=(60, 60))
    p.link(r, fw)
    c = p.dev(mk.CLOUD, 300, 480, text="MPLS", size=(90, 60))
    p.link(fw, c)
    pcu = p.dev(mk.PC, 120, 300, text=f"PC\n{pc}", size=(50, 50))
    p.link(pcu, sw)
    return p


@pytest.fixture(scope="module")
def sites(tmp_path_factory):
    d = tmp_path_factory.mktemp("sites")
    return save(d, [(f"Site {x}", site(i + 1)) for i, x in enumerate("ABC")])


def test_every_site_page_has_its_own_sw1_but_one_shared_firewall(sites, cfg):
    g = run([sites], cfg).graph
    dev = devices(g)
    names = collections.Counter(d[1] for d in dev)
    assert names == {"SW1": 3, "R1": 3, "PC": 3, "FW-HQ": 1, "MPLS": 1}
    assert [d for d in dev if d[1] == "FW-HQ"] == [("dev:fw-hq", "FW-HQ", ("192.0.2.1",), 3)]           # same address everywhere: one device
    assert sorted(d[0] for d in dev if d[1] == "SW1") == [f"dev:sw1@{os.path.basename(sites)}#{i}" for i in (1, 2, 3)]
    assert sorted(d[2] for d in dev if d[1] == "R1") == [("10.1.0.1",), ("10.2.0.1",), ("10.3.0.1",)]     # Gi0/0 differs per page
    rv = [r for r in g.review if r["kind"] == "same-name"]
    assert len(rv) == 2 and all(r["severity"] == "warn" for r in rv)
    assert "10.1.0.2" in next(r["message"] for r in rv if "'SW1'" in r["message"]) and "Gi0/0 10.1.0.1" in next(r["message"] for r in rv if "'R1'" in r["message"])
    pcs = sorted(d[2] for d in dev if d[1] == "PC")
    assert pcs == [("10.1.0.7",), ("10.2.0.7",), ("10.3.0.7",)]                                          # ".7" completed per page


def test_merging_by_name_is_a_setting(sites, cfg):
    joined = devices(run([sites], merge(cfg, {"merge": {"on_conflict": "merge"}})).graph)
    assert [d for d in joined if d[1] == "SW1"] == [("dev:sw1", "SW1", ("10.1.0.2", "10.2.0.2", "10.3.0.2"), 3)]
    per_page = devices(run([sites], merge(cfg, {"merge": {"scope": "page"}})).graph)
    assert len(per_page) == 15 and all(d[3] == 1 for d in per_page)
    # the same device drawn on two pages with different parts of its addresses is still one device
    p, q = Page(600, 300), Page(600, 300)
    a = p.dev(mk.RTR, 300, 150, text="edge-1\nGi0/0 198.51.100.2/30\nLo0: 10.255.0.1", size=(60, 60))
    b = q.dev(mk.RTR, 300, 150, text="edge-1\nGi0/1 10.1.0.1/24\nLo0: 10.255.0.1", size=(60, 60))
    import tempfile
    d = tempfile.mkdtemp()
    path = os.path.join(d, "two.vsdx")
    write_vsdx(path, mk.M, [{"name": n, "w": x.w, "h": x.h, "shapes": x.shapes, "connects": x.connects} for n, x in (("WAN", p), ("LAN", q))])
    g = run([path], cfg).graph
    assert [(d[0], d[3]) for d in devices(g)] == [("dev:edge-1", 2)] and not [r for r in g.review if r["kind"] == "same-name"]
    assert sorted(n["props"]["address"] for n in g.nodes.values() if n["label"] == "IPAddress") == ["10.1.0.1", "10.255.0.1", "198.51.100.2"]


def test_address_plan_of_another_page_is_used_but_said_so(tmp_path, cfg):
    plan, net = Page(600, 300), Page(600, 300)
    plan.text(300, 100, "IP plan\nServers: 10.77.5.x /24", w=200)
    net.dev(mk.SRV, 300, 150, text="srv-9\n.44", size=(50, 60))
    path = save(tmp_path, [("Plan", plan), ("Rack 3", net)])
    g = run([path], cfg).graph
    ip = [n["props"] for n in g.nodes.values() if n["label"] == "IPAddress"]
    assert [(i["address"], i["derived_by"]) for i in ip] == [("10.77.5.44", "document")]
    note = [r for r in g.review if r["kind"] == "address-plan-other-page"]
    assert len(note) == 1 and note[0]["severity"] == "info" and "10.77.5.0/24" in note[0]["message"]
    g = run([path], merge(cfg, {"context": {"scope": "page"}})).graph
    assert not [n for n in g.nodes.values() if n["label"] == "IPAddress"] and [r["kind"] for r in g.review if r["severity"] == "warn"] == ["unresolved-ip"]


def test_same_file_name_in_two_folders(tmp_path, cfg):
    a = save(tmp_path, [("p", site(1))], "berlin/netz.vsdx")
    b = save(tmp_path, [("p", site(2))], "bonn/netz.vsdx")
    res = run([a, b], cfg)
    names = [d.name for d in res.docs]
    assert len(set(names)) == 2 and names[0] == "netz.vsdx" and names[1].endswith("bonn/netz.vsdx")
    keys = [u.key for _, _, us in res.pages for u in us]
    assert len(keys) == len(set(keys))                                           # corrections stay addressable per shape
    assert collections.Counter(d[1] for d in devices(res.graph))["SW1"] == 2


def test_empty_pages_and_drawing_aids(tmp_path, cfg):
    empty, p = Page(600, 300), Page(600, 300)
    a, b = p.dev(mk.RTR, 100, 150, text="a1", size=(60, 60)), p.dev(mk.RTR, 500, 150, text="b1", size=(60, 60))
    p.link(a, b)
    g1, g2 = p.sid(), p.sid()
    p.shapes.append(Sh(g1, *p.P(300, 150), 0.0, 0.0, kind="Guide", geom=None))
    p.shapes.append(Sh(g2, one_d=(p.P(0, 150), p.P(600, 150)), kind="Guide"))       # a guide line across both routers
    path = save(tmp_path, [("empty", empty), ("net", p), ("also empty", Page(100, 100))])
    res = run([path], cfg)
    assert res.errors == [] and len(res.pages) == 3
    assert [(a, b) for a, b in ((res.graph.nodes[r["a"]]["props"]["name"], res.graph.nodes[r["b"]]["props"]["name"])
                                for r in res.graph.rels.values() if r["type"] == "CONNECTED_TO")] == [("a1", "b1")]
    assert {u.rule for _, _, us in res.pages for u in us if u.s.kind == "Guide"} == {"guide"}
    state = write_outputs(res, cfg, str(tmp_path / "o"))
    assert [len(pg["units"]) for pg in state["docs"][0]["pages"]] == [0, 5, 0]


@pytest.mark.parametrize("text", ["a\x00b\x0bc\x1f", "a\ud800b", "a\r\nb", "a￾b￿", "<&>\"']]>"])
def test_every_output_file_stays_readable_whatever_the_text(tmp_path, text):
    """Shape text is clean XML, but names also come from CSV files, LLM answers and the review page."""
    import csv
    import json
    import xml.etree.ElementTree as ET
    from visio2graph.export import write_graphml, write_json, write_neo4j
    from visio2graph.graph import Graph
    g = Graph()
    g.node("a" + text, "Device", name=text, **{'odd "<&> key': text})
    g.node("b", "Device", name="b")
    g.rel("CONNECTED_TO", "a" + text, "b", uid="l" + text, **{'odd "<&> key': text})
    write_json(g, str(tmp_path / "g.json"))
    write_graphml(g, str(tmp_path / "g.graphml"))
    write_neo4j(g, str(tmp_path / "n"))
    root = ET.parse(tmp_path / "g.graphml").getroot()
    ns = "{http://graphml.graphdrawing.org/xmlns}"
    ids = [n.get("id") for n in root.iter(ns + "node")]
    edge = next(root.iter(ns + "edge"))
    assert len(ids) == 2 and edge.get("source") in ids and edge.get("target") == "b"
    keys = {k.get("id") for k in root.iter(ns + "key")}
    assert {d.get("key") for d in root.iter(ns + "data")} <= keys
    assert len(json.loads((tmp_path / "g.json").read_text(encoding="utf-8"))["nodes"]) == 2
    with open(tmp_path / "n" / "nodes_Device.csv", encoding="utf-8", newline="") as f:
        assert len(list(csv.reader(f))) == 3
