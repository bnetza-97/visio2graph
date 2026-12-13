import json
import math
import os
import shutil
import sys
import threading
import urllib.request

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from make_fixtures import build                       # noqa: E402
from vsdx_builder import Sh, write_vsdx               # noqa: E402
from visio2graph.app import run, write_outputs        # noqa: E402
from visio2graph.config import load_config, merge     # noqa: E402
from visio2graph.extract import extract, resolve_partial   # noqa: E402
from visio2graph.readers import read_document         # noqa: E402
from visio2graph.rules import matches, validate       # noqa: E402
from visio2graph import export                        # noqa: E402


@pytest.fixture(scope="session")
def fx(tmp_path_factory):
    return build(str(tmp_path_factory.mktemp("fx")))


@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture(scope="session")
def res(fx, cfg):
    return run([fx], cfg)


def by_sid(res, doc, page):
    return {u.s.sid: u for d, p, us in res.pages if d.name == doc and p.index == page for u in us}


def devices(res):
    return {n["props"].get("name") or n["uid"]: n for n in res.graph.nodes.values() if n["label"] == "Device"}


def link(res, a, b, page=None):
    g = res.graph
    for r in g.rels.values():
        if r["type"] != "CONNECTED_TO":
            continue
        names = {g.nodes[r["a"]]["props"].get("name"), g.nodes[r["b"]]["props"].get("name")}
        if names == {a, b} and (page is None or r["props"]["page"].endswith("#" + page)):
            return r
    return None


# ---------------------------------------------------------------- unit level
def test_default_config_is_valid(cfg):
    assert validate(cfg) == []
    assert validate({"role_rules": [{"when": {"master": "("}}]})  # bad regex + missing set are reported


def test_rule_engine():
    f = {"master": "Workgroup switch", "area": 2.5, "is_1d": False, "layers": ["Network", "Notes"],
         "props": {"IP Address": "10.0.0.1"}, "fill_name": "yellow"}
    assert matches({"master": "switch"}, f)
    assert matches({"area": {"gt": 2, "lte": 2.5}, "is_1d": False}, f)
    assert matches({"layers": "^notes$"}, f)
    assert matches({"props": {"ip": r"^10\."}}, f)
    assert matches({"any": [{"master": "router"}, {"fill_name": {"in": ["yellow", "red"]}}]}, f)
    assert not matches({"not": {"master": "switch"}}, f)
    assert not matches({"master": "switch", "is_1d": True}, f)


def test_config_merge_prepend():
    c = merge({"a": {"x": 1, "y": 2}, "rules": [1, 2]}, {"a": {"y": 3}, "rules_prepend": [0], "rules_append": [9]})
    assert c == {"a": {"x": 1, "y": 3}, "rules": [0, 1, 2, 9]}


def test_text_extraction(cfg):
    ex = extract("sw-core-01\n10.1.2.3/24  Vlan 30\nGi1/0/24 .254 1Gbps", cfg)
    assert ex.hostname == "sw-core-01"
    assert ex.get("ips") == ["10.1.2.3"] and ex.get("cidrs") == ["10.1.2.0/24"]
    assert ex.get("vlans") == [30] and ex.get("interfaces") == ["Gi1/0/24"]
    assert ex.get("partial_ips") == [".254"] and ex.get("speed_mbps") == [1000]
    assert extract("999.1.1.1", cfg).get("ips") == []
    assert extract("192.168.1.0 255.255.255.0", cfg).get("cidrs") == ["192.168.1.0/24"]
    assert extract("Core Switch 1", cfg).residual == ["Core Switch 1"]
    assert "hostname" not in extract("Core Switch 1", cfg).kinds


def test_partial_resolution():
    assert resolve_partial(".254", ["10.1.2.0/24"]) == ("10.1.2.254", "10.1.2.0/24")
    assert resolve_partial(".3.7", ["172.16.0.0/16"]) == ("172.16.3.7", "172.16.0.0/16")
    assert resolve_partial(".254", ["10.1.2.0/30", "10.9.9.0/24"]) == ("10.9.9.254", "10.9.9.0/24")  # must fit
    assert resolve_partial(".5", []) == (None, None)


def test_group_transform_with_rotation_and_flip(tmp_path):
    """A child at local (1, 0.5) inside a group rotated 90 degrees must land at the right page position."""
    grp = Sh(1, 5, 5, 4, 2, angle=math.pi / 2, geom=None, children=[Sh(2, 1, 0.5, 0.4, 0.2), Sh(3, one_d=((0, 0), (4, 0)))])
    p = str(tmp_path / "rot.vsdx")
    write_vsdx(p, [], [{"name": "p", "shapes": [grp]}])
    page = read_document(p).pages[0]
    c = page.shapes["2"].center        # local offset from pin: (-1, -0.5) -> rotated 90deg: (0.5, -1)
    assert c == pytest.approx((5.5, 4.0), abs=1e-6)
    assert page.shapes["2"].width == pytest.approx(0.2) and page.shapes["2"].height == pytest.approx(0.4)
    assert page.shapes["3"].begin == pytest.approx((6.0, 3.0)) and page.shapes["3"].end == pytest.approx((6.0, 7.0))


# ---------------------------------------------------------------- reader level
def test_vsdx_reader_inheritance(fx):
    doc = read_document(os.path.join(fx, "campus.vsdx"))
    assert [p.name for p in doc.pages] == ["Core", "DMZ", "Frame"] and doc.pages[2].background
    core = doc.pages[0]
    rtr = core.shapes["1"]
    assert rtr.master == "Router" and rtr.bbox == pytest.approx((1.5, 8.0, 2.5, 9.0))   # size from master
    assert core.shapes["11"].fill == "#00aa00"                                           # sub-shape inherits fill
    assert core.shapes["2"].image                                                        # picture hash via master
    assert core.shapes["6"].props["IPAddress"] == "10.20.0.10"
    assert core.shapes["51"].center == pytest.approx((11.5, 2.5))                        # nested in a group
    assert core.shapes["31"].is_1d and not core.shapes["35"].is_1d and core.shapes["35"].open_path
    assert len(core.connects) == 10


def test_vdx_reader(fx):
    doc = read_document(os.path.join(fx, "legacy_wan.vdx"))
    page = doc.pages[0]
    assert doc.fmt == "vdx" and page.shapes["1"].master == "Router"
    assert page.shapes["1"].fill == "#00ff00" and page.shapes["1"].props["IP Address"] == "192.168.50.1"
    assert page.shapes["3"].is_1d and page.shapes["3"].begin == pytest.approx((2.5, 5))
    assert page.shapes["4"].no_fill and page.shapes["4"].no_line


# ---------------------------------------------------------------- pipeline level
def test_roles(res):
    u = by_sid(res, "campus.vsdx", 1)
    assert {s: u[s].role for s in ("100", "101", "1", "2", "4", "8", "20", "30", "35", "90", "91")} == {
        "100": "container", "101": "container", "1": "node", "2": "node", "4": "node", "8": "bus",
        "20": "label", "30": "edge", "35": "edge", "90": "ignore", "91": "label"}
    assert "50" not in u and "51" in u and "53" in u          # user-made group was opened up


def test_device_types_and_names(res):
    d = devices(res)
    expect = {"rtr-edge-01": "router", "fw-dmz-01": "firewall", "sw-core-01": "switch", "sw-dist-01": "switch",
              "srv-app-01": "server", "srv-db-01": "server", "Internet": "cloud", "sw-acc-01": "switch",
              "srv-backup-01": "server", "web01.example.com": "server", "legacy-box": "unknown",
              "rtr-wan-01": "router", "rtr-wan-02": "router", "mystery-box": "unknown"}
    for name, typ in expect.items():
        assert d[name]["props"]["type"] == typ, name
    assert len(d) == len(expect) + 1           # + the one unnamed, unknown stencil
    assert d["srv-app-01"]["props"]["sd_manufacturer"] == "Dell"      # Shape Data kept


def test_loose_labels_are_attached(res):
    u = by_sid(res, "campus.vsdx", 1)
    assert u["20"].target["key"].endswith("#2") and u["20"].target["kind"] == "node"     # name crossing a line
    assert u["21"].target["key"].endswith("#9")
    assert (u["40"].target["kind"], u["40"].target["end"]) == ("edge_end", "a")
    assert (u["42"].target["kind"], u["42"].target["key"][-3:], u["42"].target["end"]) == ("edge_end", "#32", "b")
    assert u["102"].target["kind"] == "container" and u["102"].target["key"].endswith("#101")
    assert u["91"].target is None


def test_links_glue_snap_polyline_group(res):
    assert link(res, "Internet", "rtr-edge-01")["props"]["how_a"] == "glue"
    l = link(res, "fw-dmz-01", "sw-core-01", "Core")
    assert l["props"]["how_a"] == "snap" and l["props"]["b_interface"] == "Gi1/0/1"
    assert link(res, "sw-core-01", "sw-dist-01")                       # freeform polyline
    assert link(res, "sw-acc-01", "srv-backup-01")                     # inside a user-made group
    assert link(res, "rtr-edge-01", "legacy-box")["props"]["line_pattern"] == 2
    assert link(res, "rtr-wan-01", "rtr-wan-02")["props"]["cidrs"] == ["172.16.0.0/30"]   # vdx file
    # the Ethernet bus carries exactly one switch, so both servers are plugged into that switch
    for srv in ("srv-app-01", "srv-db-01"):
        assert link(res, srv, "sw-dist-01")["props"]["via_segment"] is True
    assert not [n for n in res.graph.nodes.values() if n["label"] == "Segment"]


def test_segment_kept_when_collapse_is_off(fx, cfg):
    r = run([fx], merge(cfg, {"edges": {"collapse_segment_to_switch": False}}))
    seg = [n for n in r.graph.nodes.values() if n["label"] == "Segment"]
    assert len(seg) == 1
    members = {r.graph.nodes[x["b"]]["props"]["name"] for x in r.graph.rels.values()
               if x["type"] == "CONNECTED_TO" and x["a"] == seg[0]["uid"]}
    assert members == {"srv-app-01", "srv-db-01", "sw-dist-01"}


def test_partial_ips_completed_from_link_and_area(res):
    l = link(res, "rtr-edge-01", "fw-dmz-01")
    assert (l["props"]["a_ip"], l["props"]["b_ip"]) == ("10.99.0.1", "10.99.0.2")       # from the link's /30
    assert link(res, "fw-dmz-01", "sw-core-01", "Core")["props"]["b_ip"] == "10.10.0.254"   # from the area box
    d = devices(res)
    assert d["srv-db-01"]["props"]["ips"] == ["10.20.0.11"]            # ".11" + subnet from a loose text in the box
    ip = res.graph.nodes["ip:10.20.0.11"]["props"]
    assert ip["derived"] is True and ip["derived_from"] == "10.20.0.0/24"
    assert ("IN_SUBNET", "ip:10.99.0.1", "net:10.99.0.0/30", "") in res.graph.rels


def test_zones(res):
    g = res.graph
    z = {n["props"]["name"]: n for n in g.nodes.values() if n["label"] == "Zone"}
    assert set(z) == {"Core Network", "Server VLAN 20"}
    assert z["Server VLAN 20"]["props"]["cidrs"] == ["10.20.0.0/24"] and z["Server VLAN 20"]["props"]["vlans"] == [20]
    inz = {(g.nodes[r["a"]]["props"].get("name"), g.nodes[r["b"]]["props"]["name"]) for r in g.rels.values() if r["type"] == "IN_ZONE"}
    assert ("fw-dmz-01", "Core Network") in inz and ("srv-db-01", "Server VLAN 20") in inz
    assert not any(a == "Internet" for a, _ in inz)


def test_merge_across_pages_and_files(res):
    d = devices(res)
    sw = d["sw-core-01"]["props"]
    assert sw["pages"] == ["campus.vsdx#Core", "campus.vsdx#DMZ"] and sw["masters"] == ["Workgroup switch", "Switch"]
    assert sw["ips"] == ["10.10.0.254"]
    assert len(d["fw-dmz-01"]["props"]["sources"]) == 2
    shown = [r for r in res.graph.rels.values() if r["type"] == "SHOWN_ON" and r["a"] == "dev:sw-core-01"]
    assert len(shown) == 2


def test_review_items(res):
    kinds = {(r["key"], r["kind"]) for r in res.graph.review}
    assert ("campus.vsdx#1#34", "dangling-link") in kinds
    assert ("campus.vsdx#1#60", "unknown-type") in kinds and ("campus.vsdx#1#60", "unnamed-device") not in kinds
    assert ("campus.vsdx#1#91", "orphan-text") in kinds
    assert not any(k[0] == "campus.vsdx#1#3" for k in kinds)           # clean shapes are not flagged


# ---------------------------------------------------------------- configurability
def test_everything_style_specific_is_config(fx, cfg):
    custom = merge(cfg, {
        "type_rules_prepend": [{"name": "acme", "when": {"master": "acme gizmo"}, "set": {"type": "load_balancer"}},
                               {"name": "icon", "when": {"image": "^511b0f"}, "set": {"type": "ngfw"}},
                               {"name": "yellow", "when": {"role": "container", "fill_name": "yellow"}, "set": {"type": "core"}}],
        "link_rules": [{"name": "dashed", "when": {"line_pattern": {"gte": 2}}, "set": {"type": "backup"}}],
        "role_rules_prepend": [{"name": "drafts", "when": {"text": "^draft"}, "set": {"role": "ignore"}}],
        "extractors_append": [{"name": "rack", "kind": "rack", "property": "racks", "pattern": r"\brack\s?(\w+)"}],
        "merge": {"devices": False},
    })
    assert validate(custom) == []
    r = run([fx], custom)
    d = devices(r)
    assert d["mystery-box"]["props"]["type"] == "load_balancer"
    assert [n for n in d.values() if n["props"]["type"] == "ngfw"]
    assert link(r, "rtr-edge-01", "legacy-box")["props"]["type"] == "backup"
    assert by_sid(r, "campus.vsdx", 1)["91"].role == "ignore"
    zones = {n["props"]["name"]: n["props"]["type"] for n in r.graph.nodes.values() if n["label"] == "Zone"}
    assert zones["Core Network"] == "core"
    assert sum(1 for n in r.graph.nodes.values() if n["label"] == "Device" and n["props"].get("name", "").lower() == "sw-core-01") == 2


def test_page_filters(fx, cfg):
    r = run([fx], merge(cfg, {"pages": {"exclude": "^dmz$", "background": "skip"}}))
    assert [(d.name, p.name) for d, p, _ in r.pages] == [("campus.vsdx", "Core"), ("legacy_wan.vdx", "Legacy WAN")]


def test_overrides(fx, cfg):
    ov = {"campus.vsdx#1#60": {"type": "firewall", "name": "fw-new-01"},
          "campus.vsdx#1#91": {"attach_to": "campus.vsdx#1#5"},
          "campus.vsdx#1#34": {"connect": {"b": "60"}},
          "campus.vsdx#2#6": {"ignore": True}}
    r = run([fx], cfg, ov)
    d = devices(r)
    assert d["fw-new-01"]["props"]["type"] == "firewall"
    assert link(r, "sw-core-01", "fw-new-01")["props"]["how_b"] == "override"
    assert "Draft - do not distribute" in d["Internet"]["props"]["description"]
    assert "mystery-box" not in d
    assert not any(x["kind"] == "dangling-link" for x in r.graph.review if x["key"] == "campus.vsdx#1#34")


# ---------------------------------------------------------------- LLM hook
MOCK = '''import json, sys
req = json.load(sys.stdin)
out = []
for it in req["items"]:
    if it["task"] == "classify_device":
        out.append({"id": it["id"], "type": "storage" if "gizmo" in it["master"].lower() else "not-a-type"})
    else:
        out.append({"id": it["id"], "attach_to": "made-up-id"})
print("Sure! " + json.dumps({"decisions": out}))
'''


def test_llm_hook_only_fills_gaps_and_is_validated(fx, cfg, tmp_path):
    mock = tmp_path / "mock_llm.py"
    mock.write_text(MOCK)
    out = str(tmp_path / "out")
    os.makedirs(out)
    c = merge(cfg, {"llm": {"enabled": True, "provider": "command", "command": f"{sys.executable} {mock}"}})
    r = run([fx], c, {"campus.vsdx#2#6": {"type": "printer"}}, outdir=out)
    d = devices(r)
    unnamed = [n for n in d.values() if not n["props"].get("name")][0]
    assert unnamed["props"]["type"] == "storage" and unnamed["props"]["confidence"] == 0.7
    assert d["legacy-box"]["props"]["type"] == "unknown"        # answer outside allowed_types was discarded
    assert d["mystery-box"]["props"]["type"] == "printer"       # the user's correction beats the LLM
    cache = json.load(open(os.path.join(out, "llm_overrides.json")))
    assert cache["campus.vsdx#1#60"]["source"] == "llm"
    r2 = run([fx], c, {}, outdir=out)                           # second run answers from the cache
    assert "0 item(s) sent" not in r2.llm_log[0] and "cached" in r2.llm_log[0]


def test_llm_failure_does_not_break_conversion(fx, cfg):
    c = merge(cfg, {"llm": {"enabled": True, "provider": "command", "command": f"{sys.executable} -c \"raise SystemExit(3)\""}})
    r = run([fx], c)
    assert any("failed" in line for line in r.llm_log) and len(devices(r)) == 15


# ---------------------------------------------------------------- outputs
def test_exports(res, cfg, tmp_path):
    out = str(tmp_path / "out")
    state = write_outputs(res, cfg, out)
    for f in ("graph.json", "graph.graphml", "report.html", "review.csv", "state.json", "neo4j/import.cypher",
              "neo4j/nodes_Device.csv", "neo4j/rels_CONNECTED_TO.csv"):
        assert os.path.getsize(os.path.join(out, f)) > 0, f
    g = json.load(open(os.path.join(out, "graph.json")))
    uids = {n["uid"] for n in g["nodes"]}
    assert all(r["a"] in uids and r["b"] in uids for r in g["rels"])          # no dangling relationships
    import xml.etree.ElementTree as ET
    ET.parse(os.path.join(out, "graph.graphml"))                               # well-formed
    cy = open(os.path.join(out, "neo4j", "import.cypher"), encoding="utf-8").read()
    assert "MERGE (n:`Device` {uid: row.uid})" in cy and "MERGE (a)-[e:`CONNECTED_TO` {uid: row.props.uid}]->(b)" in cy
    assert "CREATE CONSTRAINT `device_uid` IF NOT EXISTS" in cy
    assert cy.count("(") == cy.count(")") and cy.count("[") == cy.count("]") and cy.count("{") == cy.count("}")
    assert state["stats"]["Device"] == 15 and "window.DATA" in open(os.path.join(out, "report.html"), encoding="utf-8").read()


def test_cypher_escaping():
    assert export._cy("O'Brien \\ \n x") == "'O\\'Brien \\\\ \\n x'"
    assert export._cy(["a", 1, True]) == "['a', '1', 'true']"          # a list property holds one type only
    assert export._map({"sd.weird key!": "v", "none": None}) == "{`sd_weird_key_`: 'v'}"


def test_cli(fx, tmp_path, capsys):
    from visio2graph.cli import main
    out = str(tmp_path / "o")
    assert main(["convert", fx, "-o", out]) == 0
    assert "15 devices" in capsys.readouterr().out
    assert main(["inspect", os.path.join(fx, "campus.vsdx")]) == 0
    assert "Workgroup switch" in capsys.readouterr().out
    assert main(["init-config", str(tmp_path / "c.yaml")]) == 0
    assert main(["convert", fx, "-o", out, "-c", str(tmp_path / "c.yaml")]) == 0


def test_unreadable_file_does_not_stop_batch(fx, cfg, tmp_path):
    bad = tmp_path / "broken.vsdx"
    bad.write_bytes(b"PK\x03\x04 not really a zip")
    r = run([str(bad), os.path.join(fx, "legacy_wan.vdx")], cfg)
    assert len(r.errors) == 1 and len(devices(r)) == 2


# ---------------------------------------------------------------- review server
def test_review_server_roundtrip(fx, tmp_path):
    from visio2graph.review import ReviewApp, make_server
    out = str(tmp_path / "rv")
    app = ReviewApp([fx], [], out)
    srv = make_server(app, port=0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{port}"
        assert b"visio2graph" in urllib.request.urlopen(base + "/").read()
        st = json.load(urllib.request.urlopen(base + "/api/state"))
        assert st["stats"]["Device"] == 15

        def post(path, body):
            req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                         headers={"content-type": "application/json", "X-V2G-Token": app.token})
            return json.load(urllib.request.urlopen(req))
        st = post("/api/override", {"key": "campus.vsdx#1#60", "patch": {"type": "router", "name": "rtr-x", "role": None}})
        assert any(n["props"].get("name") == "rtr-x" and n["props"]["type"] == "router" for n in st["graph"]["nodes"])
        assert json.load(open(os.path.join(out, "overrides.json"))) == {"campus.vsdx#1#60": {"type": "router", "name": "rtr-x"}}
        st = post("/api/override", {"key": "campus.vsdx#1#60", "patch": None})
        assert not any(n["props"].get("name") == "rtr-x" for n in st["graph"]["nodes"])
        assert post("/api/rerun", {})["stats"]["links"] == st["stats"]["links"]
    finally:
        srv.shutdown()


# ---------------------------------------------------------------- legacy .vsd path
def test_legacy_command_converter(fx, cfg, tmp_path):
    """No real .vsd can be generated here, so the conversion chain is exercised with a stand-in converter."""
    fake = tmp_path / "old.vsd"
    fake.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 64)
    src = os.path.join(fx, "campus.vsdx")
    c = merge(cfg, {"legacy": {"converters": ["command"], "command": f'{sys.executable} -c "import shutil;shutil.copy(r\'{src}\', r\'{{output}}\')"'}})
    doc = read_document(str(fake), c, str(tmp_path / "work"))
    assert doc.name == "old.vsd" and doc.fmt == "vsd>vsdx" and len(doc.pages) == 3


@pytest.mark.skipif(not (shutil.which("soffice") or shutil.which("libreoffice")), reason="LibreOffice not installed")
def test_libreoffice_fallback_reader(fx, cfg, tmp_path):
    """LibreOffice imports Visio via libvisio (same importer for .vsd and .vsdx), so the degraded
    geometry-only path is tested by sending the synthetic file through it."""
    from visio2graph.readers.legacy import convert_legacy
    out, fmt, notes = convert_legacy(os.path.join(fx, "campus.vsdx"), {"converters": ["libreoffice"]}, str(tmp_path))
    assert fmt == "fodg" and notes
    r = run([out], cfg)
    d = devices(r)
    assert {"rtr-edge-01", "sw-core-01", "Internet", "srv-db-01", "sw-dist-01"} <= set(d)
    assert d["rtr-edge-01"]["props"]["type"] == "router"            # typed from its name, stencil is gone
    assert link(r, "Internet", "rtr-edge-01")["props"]["how_a"] == "snap"
    zones = {n["props"]["name"] for n in r.graph.nodes.values() if n["label"] == "Zone"}
    assert "Core Network" in zones
