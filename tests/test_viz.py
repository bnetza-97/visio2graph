"""What is stored for visualising (positions, levels, link weights from outside) and the review page itself."""
import asyncio
import json
import math
import os
import sys

import pytest

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

import make_examples2                                           # noqa: E402
from visio2graph.app import run, write_outputs, enrich_links, build_state   # noqa: E402
from visio2graph.config import load_config, merge               # noqa: E402
from visio2graph import export                                  # noqa: E402

CASE = os.path.join(ROOT, "examples", "cases", "mixed_enterprise.yaml")
METRICS = os.path.join(ROOT, "examples", "data", "lab_link_metrics.csv")
CHROME = next((p for p in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser") if os.path.exists(p)), None)


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    d = str(tmp_path_factory.mktemp("viz"))
    make_examples2.build(d)
    cfg = merge(load_config(CASE), {"link_data": [METRICS]})
    res = run([os.path.join(d, "enterprise_lab.vsdx"), os.path.join(d, "policy_routing.vsdx")], cfg)
    state = write_outputs(res, cfg, os.path.join(d, "out"))
    return d, cfg, res, state


def links(g, a, b):
    name = lambda u: g.nodes[u]["props"].get("name")
    return [r["props"] for r in g.rels.values() if r["type"] == "CONNECTED_TO" and {name(r["a"]), name(r["b"])} == {a, b}]


def test_positions_and_levels_are_stored(lab):
    _, _, res, _ = lab
    g = res.graph
    dev = {n["props"]["name"]: n["props"] for n in g.nodes.values() if n["label"] == "Device"}
    assert all(isinstance(d.get("x"), float) and isinstance(d.get("y"), float) and d.get("page") for d in dev.values())
    assert dev["CLOUD"]["y"] > dev["EDGE"]["y"] > dev["SW-FLOOR-1"]["y"]          # as in the drawing: y grows upwards
    assert (dev["CLOUD"]["tier"], dev["EDGE"]["tier"], dev["ASA-MAIN"]["tier"], dev["SW-FLOOR-1"]["tier"], dev["Sales-PC"]["tier"]) == (0, 1, 2, 4, 6)
    shown = [r for r in g.rels.values() if r["type"] == "SHOWN_ON" and r["a"] == "dev:asa-main"]
    assert len(shown) == 2 and all({"x", "y", "width", "height"} <= set(r["props"]) for r in shown)   # one position per page it is drawn on
    zone = next(n["props"] for n in g.nodes.values() if n["label"] == "Zone" and n["props"]["name"] == "DMZ")
    assert zone["width"] > 1 and zone["height"] > 1
    cy = "\n".join(export.cypher_statements(g))
    assert "`tier`: 0" in cy and "`x`: " in cy and "`latency_ms`: 18.4" in cy
    gml = open(os.path.join(lab[0], "out", "graph.graphml"), encoding="utf-8").read()
    assert 'attr.name="x"' in gml and 'attr.name="latency_ms"' in gml


def test_own_device_kinds_inherit_their_level():
    from visio2graph.graph import tier_of
    tiers = load_config()["visualization"]["tiers"]
    assert (tier_of("core_switch", tiers), tier_of("access_switch", tiers), tier_of("edge_firewall", tiers)) == (4, 4, 2)
    assert tier_of("security_service", tiers) == 2 and tier_of("unknown", tiers) is None and tier_of(None, tiers) is None


def test_link_data_from_outside_is_merged_typed(lab):
    _, _, res, _ = lab
    g = res.graph
    wan = links(g, "CLOUD", "ASA-MAIN")[0]
    assert (wan["latency_ms"], wan["utilization_pct"], wan["provider"]) == (18.4, 41, "ISP-1")
    assert isinstance(links(g, "CLOUD", "Web-Client")[0]["latency_ms"], int)
    po1 = links(g, "SW-FLOOR-1", "SW-FLOOR-2")                     # the row names one port: only that member line gets the value
    assert sorted(("latency_ms" in p, p.get("a_interface") or "") for p in po1) == [(False, ""), (True, "Gi3/2")]
    assert all(p["latency_ms"] == 1.2 for p in links(g, "SW-FLOOR-1", "SW-FLOOR-3"))     # no port named: both lines of the bundle
    miss = [r for r in g.review if r["kind"] == "link-data-unmatched"]
    assert len(miss) == 1 and "NOT-THERE" in miss[0]["message"] and miss[0]["severity"] == "info"


def test_link_data_rows_and_semicolon_csv(tmp_path, lab):
    d, cfg, _, _ = lab
    p = tmp_path / "m.csv"
    p.write_text("a;b;latency_ms;monitored;note\nedge;r1;3,5;true;dark fibre\n", encoding="utf-8")
    res = run([os.path.join(d, "enterprise_lab.vsdx")], merge(load_config(CASE), {"link_data": [str(p)]}))
    l = links(res.graph, "EDGE", "R1")[0]
    assert (l["monitored"], l["note"], l["latency_ms"]) == (True, "dark fibre", "3,5")     # a decimal comma stays text: use a point
    assert enrich_links(res.graph, [{"a": "R1", "b": "R2", "distance_km": "0.2"}], cfg) == 1
    assert links(res.graph, "R1", "R2")[0]["distance_km"] == 0.2
    bad = run([os.path.join(d, "enterprise_lab.vsdx")], merge(load_config(CASE), {"link_data": [str(tmp_path / "missing.csv")]}))
    assert bad.graph is not None and any("link data" in e for e in bad.errors)


def test_subnet_size_stated_with_an_address_pool(lab):
    _, _, res, _ = lab
    ip = {n["props"]["address"]: n["props"] for n in res.graph.nodes.values() if n["label"] == "IPAddress"}
    # notes: "P2P links: 172.16.1.x /30" - the completed addresses get /30 subnets, not the /24 pool
    assert (ip["172.16.1.5"]["prefixlen"], ip["172.16.1.5"]["network"], ip["172.16.1.6"]["network"]) == (30, "172.16.1.4/30", "172.16.1.4/30")
    assert ip["172.16.1.5"]["derived_by"] == "note" and ip["172.16.1.5"]["derived_from"] == "172.16.1.0/24"
    assert ip["10.1.20.3"]["virtual"] and not [n for n in res.graph.nodes if n == "if:dev:r2:vlan20"]     # a VIP does not invent a port
    assert ip["10.1.10.30"].get("role") is None                                  # "IP: .30" is not a role
    assert res.pages[0][1].context.to_dict()["member_prefix"] == {"172.16.1.0/24": 30}


def test_state_for_the_review_page(lab):
    d, cfg, res, state = lab
    assert state["viz"]["tiers"]["router"] == 1 and state["viz"]["weights"]["latency_ms"] == "lower" and state["version"]
    page = state["docs"][0]["pages"][0]
    assert page["context"]["vlan_names"]["20"] == "NetAdmin" and page["context"]["color_keys"]
    r1 = next(u for u in page["units"] if u["name"] == "R1" and u["role"] == "node")
    assert {a["ip"]: (a.get("interface"), a.get("vlan"), a.get("rule")) for a in r1["addrs"]}["10.1.20.2"] == ("Gi0/3.20", 20, "vlan")
    assert {u["role"] for u in page["units"]} >= {"node", "edge", "label", "ref", "note"}
    html = open(os.path.join(d, "out", "report.html"), encoding="utf-8").read()
    assert "window.DATA = {" in html and "weight-based" in html and "</script>" in html
    json.dumps(build_state(res, cfg))                                            # everything in it is plain data


@pytest.mark.skipif(CHROME is None, reason="no Chrome/Chromium for the browser test")
def test_review_page_in_a_browser(lab):
    pw = pytest.importorskip("playwright.async_api")
    d = lab[0]

    async def go():
        async with pw.async_playwright() as p:
            b = await p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
            pg = await b.new_page(viewport={"width": 1400, "height": 900})
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            await pg.goto("file://" + os.path.join(d, "out", "report.html"))
            await pg.wait_for_selector("g.u")
            out = {"units": await pg.locator("g.u").count(), "bubbles": await pg.locator("g.u circle[stroke-width='2.5']").count()}
            await pg.click("#mode button[data-m=graph]")
            await pg.wait_for_selector("g.n")
            pos = "Object.fromEntries(GM.nodes.map(n => [n.props.name, GP[n.uid]]))"
            for lay in ("original", "force", "hierarchical", "weighted"):
                await pg.select_option("#gLayout", lay)
                if lay == "weighted":
                    await pg.select_option("#gWeight", "latency_ms")
                out[lay] = await pg.evaluate(pos)
            out["lens"] = await pg.evaluate("GM.edges.map((e, j) => [e.props.latency_ms ?? null, GM.W.len[j], Math.hypot(GP[e.a][0] - GP[e.b][0], GP[e.a][1] - GP[e.b][1])])")
            out["dir"] = await pg.input_value("#gDir")
            out["note"] = await pg.inner_text("#gNote")
            await pg.select_option("#gLayout", "hierarchical")
            await pg.select_option("#gHier", "kind")
            out["kind"] = await pg.evaluate(pos)
            await pg.click('g.n[data-uid="dev:r1"] .body')
            out["sel"] = await pg.inner_text("#p-sel")
            await pg.fill("#q", "10.1.20.")
            out["hits"] = await pg.locator("g.n.hit").count()
            await pg.fill("#q", "")
            await pg.select_option("#gScope", "all")
            await pg.select_option("#gLayout", "force")
            out["all"] = await pg.locator("g.n:not(.zone)").count()
            out["flows"] = await pg.locator("g.e path[marker-end]").count()
            await pg.click(".tabs button[data-t=data]")
            await pg.select_option("#dKind", "IPAddress")
            out["addr_rows"] = await pg.locator("#p-data tr.click").count()
            await pg.click(".tabs button[data-t=ctx]")
            out["ctx"] = await pg.inner_text("#p-ctx")
            await b.close()
            return out, errs

    out, errs = asyncio.run(go())
    assert errs == []
    assert out["units"] > 80 and out["bubbles"] == 5                       # bubbles A, A, B, B and 1 on the first page
    dist = lambda P, a, b: math.dist(P[a], P[b])
    for lay in ("original", "force", "hierarchical", "weighted", "kind"):
        P = out[lay]
        assert len(P) == 22 and all(math.isfinite(v) for p in P.values() for v in p), lay
        assert len({(round(p[0]), round(p[1])) for p in P.values()}) == 22, lay              # nobody on top of somebody else
    o = out["original"]
    assert o["CLOUD"][1] < o["EDGE"][1] < o["SW-FLOOR-1"][1] and o["SW-EDGE"][0] < o["EDGE"][0] < o["SW-FLOOR-2"][0]   # as in the drawing
    h = out["hierarchical"]                                                 # hops from the WAN
    assert h["CLOUD"][1] < h["ASA-MAIN"][1] < h["EDGE"][1] < h["R1"][1] < h["SW-FLOOR-1"][1] < h["SW-FLOOR-2"][1] < h["Marketing-PC"][1]
    assert h["R1"][1] == h["R2"][1]
    k = out["kind"]                                                         # levels by kind of device
    assert k["CLOUD"][1] < k["EDGE"][1] < k["ASA-MAIN"][1] < k["SW-FLOOR-1"][1] < k["Sales-PC"][1] and k["Server-01"][1] == k["Sales-PC"][1]
    w = out["weighted"]                                                     # low latency = close together
    assert out["dir"] == "lower" and "latency_ms" in out["note"]
    assert min(dist(w, "CLOUD", "Web-Client"), dist(w, "CLOUD", "ASA-MAIN")) > 3 * dist(w, "ASA-MAIN", "EDGE")
    assert dist(w, "R1", "SW-WAREHOUSE") > 1.5 * dist(w, "R1", "R2")
    have = [(want, got) for v, want, got in out["lens"] if v is not None]      # drawn length follows the intended one
    mw, mg = sum(a for a, _ in have) / len(have), sum(b for _, b in have) / len(have)
    corr = sum((a - mw) * (b - mg) for a, b in have) / math.sqrt(sum((a - mw) ** 2 for a, _ in have) * sum((b - mg) ** 2 for _, b in have))
    assert len(have) == 16 and corr > 0.9 and all(0.6 < got / want < 1.6 for want, got in have)
    assert "10.1.20.2/24" in out["sel"] and "Gi0/3.20" in out["sel"] and "VLAN table" in out["sel"] and "subinterface" in out["sel"]
    assert out["hits"] >= 4 and out["all"] > 30 and out["flows"] == 6 and out["addr_rows"] > 60
    assert "NetAdmin" in out["ctx"] and "172.16.1.0/24" in out["ctx"] and "colour key" in out["ctx"].lower()
