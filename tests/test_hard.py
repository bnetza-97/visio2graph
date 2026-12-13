"""Connections that are not drawn (bubbles), crypto gateways with a red and a black side, and one network
drawn in every style people use - each against a drawing with a known right answer."""
import collections
import os
import sys

import pytest

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

import make_examples3 as mk                                     # noqa: E402
from make_examples import Page                                  # noqa: E402
from vsdx_builder import Sh, write_vsdx                         # noqa: E402
from visio2graph.app import run, build_state                    # noqa: E402
from visio2graph.config import load_config, merge               # noqa: E402
from visio2graph.extract import extract, norm_interface         # noqa: E402
from visio2graph.rules import first_match                       # noqa: E402


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def links(g, rel="CONNECTED_TO"):
    N = g.nodes
    return [(N[r["a"]]["props"].get("name") or r["a"], N[r["b"]]["props"].get("name") or r["b"], r["props"])
            for r in g.rels.values() if r["type"] == rel]


def devices(g):
    return {n["props"].get("name"): n["props"] for n in g.nodes.values() if n["label"] == "Device"}


def norm(a, pa, b, pb, via):
    return ((a, pa), (b, pb), via) if (a, str(pa)) <= (b, str(pb)) else ((b, pb), (a, pa), via)


def bubble_score(g, truth):
    got = [(a, p.get("a_interface") or None, b, p.get("b_interface") or None, p.get("via_reference")) for a, b, p in links(g)]
    want = collections.Counter(norm(*t) for t in truth["links"])
    have = collections.Counter(norm(*t) for t in got)
    pw = collections.Counter((frozenset((t[0], t[2])), t[4]) for t in truth["links"])
    ph = collections.Counter((frozenset((t[0], t[2])), t[4]) for t in got)
    return sum((pw & ph).values()), sum(pw.values()), sum((ph - pw).values()), sum((want & have).values())


# =============================================================== bubbles
@pytest.fixture(scope="module")
def campus(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("bub") / "bubble_campus.vsdx")
    truth = mk.bubble_campus(path)
    return path, truth, run([path], load_config())


def test_every_undrawn_link_is_recovered_with_its_ports(campus):
    _, truth, res = campus
    ok, want, extra, with_ports = bubble_score(res.graph, truth)
    assert (ok, extra, with_ports) == (want, 0, want) and want == 25
    assert not [n for n in res.graph.nodes.values() if n["label"] == "Segment"]
    L = {(frozenset((a, b)), p.get("via_reference")): p for a, b, p in links(res.graph)}
    for (a, b), (ia, ib) in truth["ips"].items():               # addresses written beside the bubbles end up on the link ends
        p = L[(frozenset((a, b)), "1" if b == "br-1" else "2")]
        assert {p["a_ip"], p["b_ip"]} == {ia, ib}
    assert all(p["how_a"] and p["how_b"] for (_, via), p in L.items() if via)


def test_bubble_content_is_case_sensitive_and_numbering_restarts_per_page(campus):
    _, _, res = campus
    via = collections.defaultdict(set)
    for a, b, p in links(res.graph):
        if p.get("via_reference"):
            via[p["via_reference"]].add(frozenset((a, b)))
    assert via["a"] == {frozenset(("fw-1", "core-1"))} and via["A"] == {frozenset(("core-2", "asw-01"))}
    assert via["b"] == {frozenset(("fw-2", "core-2"))} and via["B"] == {frozenset(("core-2", "asw-02"))}
    # "1" and "2" exist on both pages and mean different cables there
    assert via["1"] == {frozenset(("core-1", "asw-01")), frozenset(("wan-rtr", "br-1"))}
    assert via["2"] == {frozenset(("core-1", "asw-02")), frozenset(("wan-rtr", "br-2"))}
    assert via["W1"] == {frozenset(("core-1", "wan-rtr"))}                     # one bubble on each page: across pages
    assert via["x7"] == {frozenset(("core-2", "nas-1"))} and via["S1"] == {frozenset(("asw-01", "srv-1"))}
    assert via["M"] == {frozenset(x) for x in (("core-1", "core-2"), ("core-1", "mgmt-sw"), ("core-2", "mgmt-sw"))}


def test_bubble_variants_and_reports(campus):
    _, _, res = campus
    units = [u for _, _, us in res.pages for u in us]
    refs = [u for u in units if u.role == "ref"]
    assert len(refs) == 44 and collections.Counter(u.rule for u in refs)["page-reference"] == 4      # stencil reference shapes
    assert sum(1 for u in units if getattr(u, "virtual", False)) == 42                               # bubbles without a line
    assert sum(1 for u in units if u.role == "edge" and not getattr(u, "virtual", False)) == 4       # 2 links + 2 drawn stubs
    assert {u.text for u in refs} >= {"4", "5", "a", "A", "x7", "W1", "Z9"}                          # overlay text and grouped circle included
    kinds = collections.Counter((r["kind"], r["severity"]) for r in res.graph.review)
    assert kinds[("unmatched-reference", "warn")] == 1 and kinds[("reference-group", "info")] == 1
    assert "Z9" in next(r["message"] for r in res.graph.review if r["kind"] == "unmatched-reference")
    assert not [r for r in res.graph.review if r["severity"] == "warn" and r["kind"] != "unmatched-reference"]
    st = build_state(res, load_config())
    stub = [u for u in st["docs"][0]["pages"][0]["units"] if u["key"].endswith("~stub")]
    assert len(stub) >= 30 and all(u["role"] == "edge" and u["ends"]["a"]["how"] == "adjacent" for u in stub)


def test_three_bubbles_policy_and_scope_are_settings(campus):
    path, _, _ = campus
    g = run([path], merge(load_config(), {"references": {"multi": "star"}})).graph
    m = {frozenset((a, b)) for a, b, p in links(g) if p.get("via_reference") == "M"}
    assert m == {frozenset(("core-1", "mgmt-sw")), frozenset(("core-1", "core-2"))} or \
        m == {frozenset(("core-2", "mgmt-sw")), frozenset(("core-1", "core-2"))} or len(m) == 3      # star around a core, or mesh if undecided
    g = run([path], merge(load_config(), {"references": {"multi": "segment"}})).graph
    seg = [n for n in g.nodes.values() if n["label"] == "Segment"]
    assert len(seg) == 1 and seg[0]["props"]["reference"] == "M"
    g = run([path], merge(load_config(), {"references": {"scope": "file"}})).graph             # one numbering for the whole file
    one = {frozenset((a, b)) for a, b, p in links(g) if p.get("via_reference") == "1"}
    assert len(one) == 6 and frozenset(("core-1", "br-1")) in one                                # 4 bubbles "1": every pair
    g = run([path], merge(load_config(), {"references": {"case_sensitive": False}})).graph
    assert len({frozenset((a, b)) for a, b, p in links(g) if (p.get("via_reference") or "").lower() == "a"}) == 6
    g = run([path], merge(load_config(), {"references": {"scope": "page"}})).graph
    assert not [1 for a, b, p in links(g) if p.get("via_reference") == "W1"]
    assert sum(1 for r in g.review if r["kind"] == "unmatched-reference") == 3                   # Z9 and both W1


@pytest.mark.parametrize("jitter,min_ports", [(4, 1.0), (8, 0.96), (12, 0.93)])
def test_bubbles_placed_sloppily(tmp_path, cfg, jitter, min_ports):
    ok = want = extra = ports = 0
    for seed in range(5):
        path = str(tmp_path / f"b{seed}.vsdx")
        t = mk.bubble_campus(path, jitter=jitter, seed=seed)
        a, b, c, d = bubble_score(run([path], cfg).graph, t)
        ok, want, extra, ports = ok + a, want + b, extra + c, ports + d
    assert ok == want and extra == 0 and ports >= min_ports * want


def test_small_bubble_cases(tmp_path, cfg):
    def build(p):
        a = p.dev(mk.L2, 200, 200, text="sw-a", size=(60, 60))
        b = p.dev(mk.L2, 700, 200, text="sw-b", size=(60, 60))
        c = p.dev(mk.RTR, 450, 420, text="R9", size=(60, 60))
        for dev, x in ((a, 247), (b, 653)):
            s = p.bubble(x, 200, "12", r=15)
        p.bubble(450, 373, "Q", r=15)                       # no partner, beside R9
        p.bubble(1000, 600, "Q2", r=15)                     # no partner, beside nothing: just a text
        big = p.sid()                                       # a big circle with links is a device, not a bubble
        p.shapes.append(Sh(big, *p.P(450, 200), 0.9, 0.9, text="12", geom="ellipse"))
        p.geo[big] = (450, 200, 90, 90)
        p.link(big, c)
    p = Page(1200, 700)
    build(p)
    path = str(tmp_path / "s.vsdx")
    write_vsdx(path, mk.M, [{"name": "p", "w": p.w, "h": p.h, "shapes": p.shapes, "connects": p.connects}])
    res = run([path], cfg)
    L = [(a, b, p.get("via_reference")) for a, b, p in links(res.graph)]
    assert sorted(L) == [("12", "R9", None), ("sw-a", "sw-b", "12")]                # the big "12" is a device called 12
    rv = collections.Counter(r["kind"] for r in res.graph.review if r["severity"] == "warn")
    assert rv == {"unmatched-reference": 1, "unknown-type": 1}          # "Q" has no partner; the circle "12" is a device of unknown kind
    roles = {u.text: u.role for _, _, us in res.pages for u in us if u.text in ("Q", "Q2")}
    assert roles == {"Q": "ref", "Q2": "label"}


@pytest.mark.parametrize("raw,want", [("eth0", "eth0"), ("ETH0", "eth0"), ("e0a", "e0a"), ("port1", "port1"), ("ens192", "ens192"),
                                      ("bond0", "bond0"), ("Eth1/1", "Eth1/1"), ("gi0/1", "Gi0/1"), ("ge-0/0/1", "ge-0/0/1"), ("wan1", "wan1")])
def test_host_style_port_names_stay_as_written(cfg, raw, want):
    assert norm_interface(raw, cfg) == want
    assert extract(raw, cfg).get("interfaces") == [want]


# =============================================================== crypto gateways
@pytest.fixture(scope="module")
def crypto(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("cr") / "crypto_sites.vsdx")
    truth = mk.crypto_sites(path)
    return path, truth, run([path], load_config())


def test_crypto_gateways_are_recognised_whatever_they_are_drawn_with(crypto):
    _, t, res = crypto
    dev = devices(res.graph)
    for name, typ in t["types"].items():
        assert dev[name]["type"] == typ, name                       # server icon, firewall icon, plain boxes
    for name, layer in t["layer"].items():
        assert dev[name]["crypto_layer"] == layer and isinstance(dev[name]["crypto_layer"], int)
    assert dev["sina-a"]["tier"] == 2 and "kb-x" in dev and "Kryptobox" not in dev      # the kind word is not the name


def test_red_and_black_side_of_every_link(crypto):
    _, t, res = crypto
    sides = {}
    for a, b, p in links(res.graph):
        if p.get("a_side"):
            sides[(a, b)] = (p.get("a_interface") or None, p["a_side"], p["a_side_by"])
        if p.get("b_side"):
            sides[(b, a)] = (p.get("b_interface") or None, p["b_side"], p["b_side_by"])
    for k, (port, side) in t["side"].items():
        assert sides[k][1] == side and (port is None or sides[k][0] == port), k
    by = {k: v[2] for k, v in sides.items()}
    assert by[("sina-a", "sw-a1")] == "colour" and by[("sina-a", "IP-WAN")] in ("peer", "colour")       # red lines
    assert by[("sina-b", "sw-b1")] == by[("sina-b", "IP-WAN")] == "word"                                 # "eth1 rot", "eth0 schwarz"
    assert by[("kb-c", "IP-WAN")] == "peer" and by[("kb-c", "sw-c1")] == "elimination"                   # nothing said at all
    assert by[("l2-dc1", "l2-dc2")] == "peer" and by[("l2-dc1", "dc1-sw")] == "area"                     # "RZ 1 - rotes Netz"
    g = res.graph
    assert g.nodes["if:dev:sina-a:eth0"]["props"]["side"] == "black" and g.nodes["if:dev:sina-a:eth3"]["props"]["side"] == "red"
    dev = devices(g)
    for name, (nb, nr) in t["counts"].items():
        assert (dev[name]["black_links"], dev[name]["red_links"]) == (nb, nr), name


def test_security_domain_of_every_device_and_the_two_mistakes(crypto):
    _, t, res = crypto
    dev = devices(res.graph)
    for name, d in t["domain"].items():
        assert dev[name].get("security_domain") == d, name
    red = [p for a, b, p in links(res.graph) if {a, b} == {"sw-a1", "pc-a1"}][0]
    assert red["security_domain"] == "red"
    assert [p["security_domain"] for a, b, p in links(res.graph) if {a, b} == {"l2-dc1", "l2-dc2"}] == ["black"]
    rv = collections.defaultdict(list)
    for r in res.graph.review:
        rv[r["kind"]].append(r["message"])
    assert len(rv["crypto-sides"]) == 1 and "kb-x" in rv["crypto-sides"][0] and "2 links on its black side" in rv["crypto-sides"][0]
    assert sorted(m.split("'")[1] for m in rv["mixed-domain"]) == ["rtr-black", "sw-red"]              # the cable past the crypto box
    assert dev["sw-red"]["security_domain"] == "mixed" and dev["rtr-black2"]["security_domain"] == "black"


def test_crypto_words_and_counts_are_configuration(crypto, cfg):
    path, _, _ = crypto
    e = extract("eth1 rot", cfg)
    assert e.get("interfaces") == ["eth1"] and e.get("sides") == ["rot"] and not e.hostname
    assert extract("red-sw1", cfg).hostname == "red-sw1" and not extract("red-sw1", cfg).get("sides")
    off = run([path], merge(cfg, {"crypto": {"types": []}})).graph
    assert not [1 for n in off.nodes.values() if n["props"].get("security_domain")]
    two = run([path], merge(cfg, {"crypto": {"black_ports": 2}})).graph
    assert not [r for r in two.review if r["kind"] == "crypto-sides" and r["severity"] == "warn"]
    for text in ("SINA L3 Box H", "Kryptogerät 7", "TACLANE-Micro", "KG-175D", "R&S SITLine ETH", "Ethernet Encryptor", "L2-Box"):
        rule, _ = first_match(cfg["type_rules"], {"role": "node", "master": "Server", "text": text, "props": {}})
        assert rule["set"]["type"] == "crypto_gateway", text
    for text, typ in (("SINA Management", "controller"), ("SINA Workstation S", "client"), ("SINA One Way", "data_diode")):
        rule, _ = first_match(cfg["type_rules"], {"role": "node", "master": "", "text": text, "props": {}})
        assert rule["set"]["type"] == typ, text


# =============================================================== every drawing habit at once
@pytest.fixture(scope="module")
def mixed(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("mx") / "mixed_styles.vsdx")
    truth = mk.mixed_styles(path)
    return path, truth, run([path], load_config())


def test_one_network_drawn_ten_ways(mixed):
    _, t, res = mixed
    g, dev = res.graph, devices(res.graph)
    assert sorted(dev) == sorted(t["types"])                       # nothing missing, nothing extra, the hidden switch is gone
    for name, typ in t["types"].items():
        assert dev[name]["type"] == typ, name
    got = collections.Counter(frozenset((a, b)) for a, b, _ in links(g))
    assert got == collections.Counter(frozenset(l) for l in t["links"])
    zone = {g.nodes[r["a"]]["props"]["name"]: g.nodes[r["b"]]["props"]["name"] for r in g.rels.values() if r["type"] == "IN_ZONE"}
    assert zone == t["zones"]
    assert dev["FW-EDGE"]["mgmt_ip"] == "10.0.0.2" and not dev["PRN-1"].get("ips")      # the callout knows where it belongs
    assert [p["type"] for a, b, p in links(g) if {a, b} == {"AP-1", "PC-01"}] == ["wireless"]
    assert g.nodes[next(u for u, n in g.nodes.items() if n["label"] == "Zone" and n["props"]["name"] == "DMZ")]["props"]["cidrs"] == ["172.16.5.0/24"]


def test_how_each_oddly_drawn_thing_was_read(mixed):
    _, _, res = mixed
    units = [u for _, _, us in res.pages for u in us]
    by_text = {u.text.split("\n")[0]: u for u in units if u.text}
    assert (by_text["FW-EDGE"].role, by_text["FW-EDGE"].s.master) == ("node", "")              # plain rectangle
    assert (by_text["RTR-2"].role, by_text["RTR-2"].geom) == ("node", "ellipse")               # a circle that is a device
    assert by_text["SRV-DB"].role == "node" and by_text["SRV-DB"].rule == "hand-drawn-group"
    assert by_text["OLD-SW"].role == "ignore" and by_text["OLD-SW"].rule == "hidden-layer"
    assert by_text["Serverraum"].role == "container" and by_text["Serverraum"].rule == "visio-container"
    assert by_text["DMZ 172.16.5.0/24"].rule in ("area-box", "area-box-named", "area-box-plain")
    arrow = next(u for u in units if u.rule == "block-arrow")
    assert arrow.role == "edge" and {arrow.ends["a"]["unit"].name, arrow.ends["b"]["unit"].name} == {"FW-EDGE", "CORE-SW"}
    pic = next(u for u in units if u.image)
    assert pic.role == "node" and pic.name == "NAS01"                                          # the caption lies under the picture
    hows = collections.Counter(i["how"] for u in units if u.role == "edge" for i in u.ends.values())
    assert hows["glue"] >= 10 and hows["snap"] >= 4 and not hows["dangling"]
    assert not [r for r in res.graph.review if r["severity"] == "warn"]
    off = run([mixed[0]], merge(load_config(), {"disable_rules": ["hidden-layer"]})).graph     # ... if hidden layers should count
    assert "OLD-SW" in devices(off)


GERMAN = {"Wolke": "cloud", "Drucker": "printer", "Brandmauer": "firewall", "WLAN-Zugangspunkt": "wireless", "Speichersystem": "storage",
          "Arbeitsplatzrechner": "client", "Telefon": "phone", "Netzwerkbrücke": "switch", "Verschlüsselungsgerät": "crypto_gateway"}
GENERIC = {"Notebook": "client", "Fabric Extender": "switch", "MLS": "switch", "Network Packet Broker": "monitoring", "WAF": "security_service",
           "SSL Decryptor": "security_service", "Uninterruptible power supply": "power", "2 Node Cluster": "server", "Smart Device": "client",
           "NAC": "security_service", "UPS": "power", "Data diode": "data_diode"}


@pytest.mark.parametrize("master,want", sorted({**GERMAN, **GENERIC}.items()))
def test_more_stencil_names(cfg, master, want):
    rule, _ = first_match(cfg["type_rules"], {"role": "node", "master": master, "text": "", "props": {}})
    assert rule and rule["set"]["type"] == want


def test_icon_without_text_is_described_by_its_stencil(tmp_path, cfg):
    p = Page(600, 400)
    a = p.dev(mk.RTR, 150, 200, size=(60, 60))
    b = p.dev(mk.NAS, 450, 200, size=(50, 60))
    p.link(a, b)
    path = str(tmp_path / "n.vsdx")
    write_vsdx(path, mk.M, [{"name": "p", "w": p.w, "h": p.h, "shapes": p.shapes, "connects": p.connects}])
    g = run([path], cfg).graph
    d = sorted((n["props"]["display"], n["props"]["type"], n["props"].get("name")) for n in g.nodes.values() if n["label"] == "Device")
    assert d == [("File server (2)", "server", ""), ("Router (1)", "router", "")] or \
        [x[:2] for x in d] == [("File server (2)", "server"), ("Router (1)", "router")]
