"""Typed recognition, drawing-wide context (address plan, VLAN table, colour key), reference bubbles,
sloppy positioning - on a documented real design re-drawn untidily and on purpose-built drawings."""
import collections
import os
import sys

import pytest

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

import make_examples2                                           # noqa: E402
from make_examples import Page                                  # noqa: E402
from make_examples2 import LAB, RTR, L2, L3, FW, SRV, PC, CONN, OFFPAGE, SIZE   # noqa: E402
from vsdx_builder import Sh, write_vsdx                         # noqa: E402
from visio2graph.app import run                                 # noqa: E402
from visio2graph.config import load_config, merge               # noqa: E402
from visio2graph.extract import extract                         # noqa: E402
from visio2graph.rules import first_match                       # noqa: E402
from visio2graph import export                                  # noqa: E402

CASES = os.path.join(ROOT, "examples", "cases")


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def owners(g):
    """device name -> {address: (port, vlan, IPAddress props)}"""
    N, out = g.nodes, {}
    for r in g.rels.values():
        if r["type"] == "HAS_IP":
            o = N[r["a"]]
            d = o["props"].get("device") if o["label"] == "Interface" else o["props"].get("name")
            ip = N[r["b"]]["props"]
            out.setdefault(d, {})[ip["address"]] = (o["props"]["name"] if o["label"] == "Interface" else None, ip.get("vlan"), ip)
    return out


def named_links(g, rel="CONNECTED_TO"):
    N, out = g.nodes, []
    for r in g.rels.values():
        if r["type"] == rel:
            out.append((N[r["a"]]["props"].get("name") or r["a"], N[r["b"]]["props"].get("name") or r["b"], r["props"]))
    return out


def draw(tmp_path, build, name="t.vsdx", pages=1, w=1200, h=800):
    ps = [Page(w, h) for _ in range(pages)]
    build(*ps)
    path = str(tmp_path / name)
    write_vsdx(path, LAB, [{"name": f"p{i + 1}", "w": p.w, "h": p.h, "shapes": p.shapes, "connects": p.connects}
                           for i, p in enumerate(ps)])
    return path


# =============================================================== typed values
@pytest.mark.parametrize("text,prop,want", [
    ("Vlans 10,20,30-33", "vlans", [10, 20, 30, 31, 32, 33]), ("VLAN 10 - 10.1.10.0/24", "vlans", [10]),
    ("Vl20", "vlans", [20]), ("AS 65001", "asns", [65001]), ("AS4200000001", "asns", [4200000001]),
    ("10G", "speed_mbps", [10000]), ("2x10G", "speed_mbps", [20000]), ("100 Mbit/s", "speed_mbps", [100]),
    ("1Gbps", "speed_mbps", [1000]), ("0011.2233.4455", "macs", ["00:11:22:33:44:55"]),
    ("AA-BB-CC-DD-EE-FF", "macs", ["aa:bb:cc:dd:ee:ff"]), ("TCP 80,443", "services", ["tcp/80,443"]),
    ("udp 53", "services", ["udp/53"]), ("permit tcp/22", "actions", ["permit"]), ("deny any", "services", ["any"]),
    ("OSPF Area 0", "ospf_areas", ["0"]), ("Area 0.0.0.1", "ospf_areas", ["0.0.0.1"]), ("VRF RED", "vrfs", ["RED"]),
    ("cost 10", "costs", [10]), ("IKEv2 IPsec VPN", "protocols", ["ikev2", "ipsec"]), ("10.20.x.x", "cidrs", ["10.20.0.0/16"]),
    ("172.16.1.x", "cidrs", ["172.16.1.0/24"]), ("2001:db8:10::/48", "cidrs", ["2001:db8:10::/48"]),
    ("2001:db8::1/64", "ips", ["2001:db8::1"]), ("Gi1/0/1-4", "interfaces", ["Gi1/0/1", "Gi1/0/2", "Gi1/0/3", "Gi1/0/4"]),
    ("G3/0-1", "interfaces", ["Gi3/0", "Gi3/1"]), ("fibre OM4", "media", ["fibre", "om4"]),
    ("192.168.1.10 - 192.168.1.20", "ip_ranges", ["192.168.1.10 - 192.168.1.20"]), ("cisco WS-C6509", "models", ["WS-C6509"]),
    ("HSRP VIP 10.1.20.3", "vips", ["10.1.20.3"]), ("Trunk", "modes", ["trunk"])])
def test_typed_values(cfg, text, prop, want):
    assert extract(text, cfg).get(prop) == want


@pytest.mark.parametrize("text,field,want", [
    ("Model: C9300-48P", "model", "C9300-48P"), ("S/N: FOC1234X0AB", "serial", "FOC1234X0AB"), ("IOS: 17.3.4", "os_version", "17.3.4"),
    ("Mgmt: 10.1.1.5", "mgmt_ip", "10.1.1.5"), ("Lo0: 10.0.0.1", "loopback", "10.0.0.1"), ("Router-ID: 1.1.1.1", "router_id", "1.1.1.1"),
    ("ASN: 65010", "asn", 65010), ("MAC: 00:50:56:AB:CD:EF", "mac", "00:50:56:ab:cd:ef"), ("Standort: RZ1", "location", "RZ1"),
    ("Rack: A12", "rack", "A12"), ("Role: database", "role", "database"), ("Hersteller: Cisco", "vendor", "Cisco")])
def test_key_value_lines_become_typed_fields(cfg, text, field, want):
    assert extract("sw1\n" + text, cfg).fields[field] == want
    assert extract("sw1\n" + text, cfg).hostname == "sw1"


@pytest.mark.parametrize("text", ["mx01", "ASA-MAIN", "nat-gw01", "bgp-rr1", "Rev 1.2", "12:30:45", "Stack", "Core Switch 1"])
def test_ordinary_names_are_not_misread(cfg, text):
    e = extract(text, cfg)
    assert not e.get("models") and not e.get("ips") and not e.get("interfaces") and not e.addrs and not e.fields
    assert e.residual == [text]


def test_one_caption_several_addresses_keep_their_port_vlan_and_role(cfg):
    e = extract("fw1\nGi0/0 10.0.0.1/30\nVlan20: .11\ninside 192.168.1.1/24\nMgmt: .5\nVLAN 30 VIP .3\nGateway: 10.0.0.2", cfg)
    rows = [{k: v for k, v in a.items() if v is not None and k != "line"} for a in e.addrs]
    assert rows == [
        {"ip": "10.0.0.1", "prefixlen": 30, "network": "10.0.0.0/30", "interface": "Gi0/0"},
        {"partial": ".11", "vlan": 20},
        {"ip": "192.168.1.1", "prefixlen": 24, "network": "192.168.1.0/24", "label": "inside"},
        {"partial": ".5", "label": "mgmt_ip"},
        {"partial": ".3", "vlan": 30, "label": "vip", "virtual": True}]
    assert e.get("gateways") == ["10.0.0.2"] and e.hostname == "fw1" and "10.0.0.2" not in e.get("ips")
    e = extract("VLAN 20 NetAdmin 10.1.20.0 /24", cfg)
    assert e.vlan_nets == [{"vlan": 20, "cidr": "10.1.20.0/24", "name": "NetAdmin", "color": None}] and not e.addrs


CISCO_ICONS = {   # master names as they appear in a current Cisco stencil set (xeeva/Visio-Cisco)
    "ACI Leaf": "switch", "ACI Spine v2": "switch", "APIC": "controller", "Cisco DNA Center v2": "controller",
    "vManage": "controller", "vSmart v2": "controller", "ISE PAN MNT pxGrid": "controller", "Firepower": "firewall",
    "Border Node Control Plane Node Stack": "switch", "Edge Node SVL": "switch", "Fabric in a Box": "switch",
    "Stackwise Virtual": "switch", "Secure Email ESA": "security_service", "Umbrella": "security_service",
    "Secure Access Duo": "security_service", "Cameras": "iot", "Thermostat": "iot", "Telepresence": "collaboration",
    "DHCP DNS AD Services": "server", "Fabric Site": "logical", "Layer 3 Virtual Network": "logical", "Administrator": "client"}


@pytest.mark.parametrize("master,want", sorted(CISCO_ICONS.items()))
def test_current_cisco_icon_names(cfg, master, want):
    rule, _ = first_match(cfg["type_rules"], {"role": "node", "master": master, "text": "", "props": {}})
    assert rule and rule["set"]["type"] == want
    role, _ = first_match(cfg["role_rules"], {"master": "Policy Device Attribute Attr", "has_master": True})
    assert role["set"]["role"] == "ignore"         # attribute badges are decoration, not devices


# =============================================================== a documented real design, drawn untidily
@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    d = str(tmp_path_factory.mktemp("lab"))
    truth = make_examples2.build(d)
    res = run([os.path.join(d, "enterprise_lab.vsdx")], load_config(os.path.join(CASES, "mixed_enterprise.yaml")))
    return d, truth, res


def test_lab_every_address_with_port_and_vlan(lab):
    _, truth, res = lab
    own = owners(res.graph)
    for device, addrs in truth["addresses"].items():
        for ip, (port, vlan) in addrs.items():
            got = own.get(device, {}).get(ip)
            assert got is not None, (device, ip, sorted(own.get(device, {})))
            assert port is None or got[0] == port, (device, ip, got[0])
            assert vlan is None or got[1] == vlan, (device, ip, got[1])
    known = {ip for a in truth["addresses"].values() for ip in a} | set(truth["vips"])
    assert [(d, ip) for d, a in own.items() for ip in a if ip not in known] == []     # nothing invented
    vips = {n["props"]["address"]: n["props"] for n in res.graph.nodes.values() if n["label"] == "IPAddress" and n["props"].get("virtual")}
    assert sorted(vips) == sorted(truth["vips"]) and vips["10.1.20.3"]["vlan"] == 20 and vips["10.1.20.3"]["role"] == "vip"


def test_lab_how_short_addresses_were_completed(lab):
    _, _, res = lab
    own = owners(res.graph)
    by = lambda d, ip: own[d][ip][2].get("derived_by")
    assert by("R1", "10.1.20.2") == "vlan"                # "G0/3.20 .2": sub-interface number = VLAN, subnet from the VLAN table
    assert by("R2", "10.1.30.1") == "colour"              # ".1" written in the colour of VLAN 30
    assert by("Server-01", "10.1.10.10") == "colour"      # whole caption in the VLAN's colour
    assert by("Server-03", "10.1.10.30") == "vlan"        # "IP: .30" + "VLAN 10" in the same caption
    assert by("EDGE", "172.16.1.2") == "link"             # subnet written on the connector
    assert by("EDGE", "172.16.1.6") == "note"             # no subnet on the link: "P2P links: 172.16.1.x" in the notes box
    assert by("SW-EDGE", "172.16.1.13") == "link"         # a port address in a caption, completed from the attached link
    assert by("CLOUD", "172.25.1.1") == "link"            # subnet stands on the other half of the link, behind bubble "1" on page 2
    assert by("SW-REMOTE", "10.2.20.1") == "vlan"         # page 2 has its own VLAN 20 -> another subnet than page 1
    assert by("Server-02", "10.1.10.20") is None and own["Server-02"]["10.1.10.20"][2]["prefixlen"] == 24
    ip = own["R1"]["10.1.20.2"][2]
    assert (ip["address_int"], ip["version"], ip["scope"], ip["private"], ip["network"], ip["derived"]) == \
        (167842818, 4, "private", True, "10.1.20.0/24", True)


def test_lab_links_including_bubbles_across_pages(lab):
    _, truth, res = lab
    links = named_links(res.graph)
    got = collections.Counter(frozenset((a, b)) for a, b, _ in links)
    assert got == collections.Counter(frozenset(l) for l in truth["links"])
    assert not [n for n in res.graph.nodes.values() if n["label"] == "Segment"]
    for (a, b), ports in truth["ports"].items():
        cand = [(p.get("a_interface"), p.get("b_interface")) for x, y, p in links if (x, y) == (a, b)] + \
               [(p.get("b_interface"), p.get("a_interface")) for x, y, p in links if (x, y) == (b, a)]
        assert ports in cand, (a, b, cand)
    via = {frozenset((a, b)): p.get("via_reference") for a, b, p in links if p.get("via_reference")}
    assert via == {frozenset(("R1", "SW-WAREHOUSE")): "A", frozenset(("R2", "SW-WAREHOUSE")): "B", frozenset(("CLOUD", "ASA-REMOTE")): "1"}
    how = {frozenset((a, b)): (p.get("how_a"), p.get("how_b")) for a, b, p in links}
    assert "aimed" in how[frozenset(("SW-WAREHOUSE", "Receiving-PC"))]      # line stops 22 px short of the PC


def test_lab_port_channels_trunks_tunnel(lab):
    _, truth, res = lab
    links = named_links(res.graph)
    for (a, b), po in truth["lags"].items():
        ps = [p for x, y, p in links if {x, y} == {a, b}]
        assert [(p.get("lag"), p.get("lag_size")) for p in ps] == [(po, 2), (po, 2)]
    g = res.graph
    members = collections.defaultdict(set)
    for r in g.rels.values():
        if r["type"] == "MEMBER_OF":
            members[(g.nodes[r["b"]]["props"]["device"], g.nodes[r["b"]]["props"]["name"])].add(g.nodes[r["a"]]["props"]["name"])
    assert members[("SW-FLOOR-2", "Po3")] == members[("SW-FLOOR-3", "Po3")] == {"Gi3/0", "Gi3/1"}     # "Po3 (G3/0-1)" on the line
    assert members[("SW-FLOOR-1", "Po1")] == members[("SW-FLOOR-2", "Po1")] == {"Gi3/2", "Gi3/3"}     # ports written at the ends
    assert g.nodes["if:dev:sw-floor-1:po1"]["props"]["kind"] == "port-channel"
    trunk = next(p for a, b, p in links if {a, b} == {"R1", "SW-FLOOR-1"})
    assert trunk["trunk"] is True and trunk["vlans"] == list(range(20, 61))
    tunnel = next(p for a, b, p in links if {a, b} == {"ASA-MAIN", "ASA-REMOTE"})
    assert tunnel["type"] == "tunnel" and tunnel["protocols"] == ["ikev2", "ipsec"] and tunnel["line_pattern"] == 2
    ospf = next(p for a, b, p in links if {a, b} == {"R1", "R2"})
    assert ospf["cost"] == 10 and ospf["protocols"] == ["ospf"] and ospf["speed_mbps"] == 1000 and ospf["speed_inferred"]


def test_lab_vlans_subnets_fields_positions(lab):
    _, truth, res = lab
    g = res.graph
    vl = {n["props"]["id"]: n for n in g.nodes.values() if n["label"] == "Vlan"}
    for v, (name, cidr) in truth["vlans"].items():
        assert vl[v]["props"]["name"] == name and isinstance(vl[v]["props"]["id"], int)
        assert ("HAS_SUBNET", f"vlan:{v}", f"net:{cidr}", "") in g.rels
    sn = g.nodes["net:10.1.20.0/24"]["props"]
    assert (sn["prefixlen"], sn["netmask"], sn["size"], sn["vlan"], sn["name"], sn["first_int"], sn["last_int"]) == \
        (24, "255.255.255.0", 256, 20, "NetAdmin", 167842816, 167843071)
    dev = {n["props"]["name"]: n["props"] for n in g.nodes.values() if n["label"] == "Device"}
    for name, typ in truth["types"].items():
        assert dev[name]["type"] == typ, name
    f3 = dev["SW-FLOOR-3"]                                   # everything from Shape Data, no text on the shape
    assert (f3["vendor"], f3["model"], f3["serial"], f3["ips"]) == ("Cisco", "IOSvL2", "9K3LQ0B7XY2", ["10.1.20.13"])
    assert dev["ASA-MAIN"]["os_version"] == "ASA 9.22(1)1" and len(dev["ASA-MAIN"]["pages"]) == 2
    roles = {n["props"]["address"]: n["props"].get("role") for n in g.nodes.values() if n["label"] == "IPAddress"}
    assert roles["172.20.1.2"] == "outside" and roles["172.16.1.1"] == "inside"
    assert dev["Sales-RM"]["type"] == "client"               # from the case config: plain boxes named *-RM / *-PC
    # the original position survives, in inches from the lower left corner of the page
    assert (dev["EDGE"]["x"], dev["EDGE"]["y"]) == pytest.approx((6.115, 5.291), abs=0.01) and dev["EDGE"]["page"].endswith("#Main Site")
    sub = g.nodes["if:dev:r1:gi0/3.20"]["props"]
    assert (sub["kind"], sub["vlan"], sub["speed_mbps"]) == ("subinterface", 20, 1000)
    assert ("SUBINTERFACE_OF", "if:dev:r1:gi0/3.20", "if:dev:r1:gi0/3", "") in g.rels
    assert g.nodes["if:dev:sw-edge:vlan10"]["props"]["kind"] == "svi"
    assert not [r for r in g.review if r["severity"] == "warn" and r["kind"] not in ("ambiguous-label",)]


def test_lab_context_is_reported(lab):
    _, _, res = lab
    ctx = res.pages[0][1].context.to_dict()
    assert ctx["vlan_nets"]["20"] == ["10.1.20.0/24"] and ctx["vlan_names"]["60"] == "Management"
    assert set(ctx["note_nets"]) >= {"172.16.1.0/24", "10.1.0.0/16"}
    keys = {k["color"]: k for k in ctx["color_keys"] if k["on"] == "text"}
    assert keys["#0070c0"]["vlans"] == [20] and keys["#0070c0"]["cidrs"] == ["10.1.20.0/24"]
    assert res.pages[1][1].context.to_dict()["vlan_nets"]["20"] == ["10.2.20.0/24"]


@pytest.mark.parametrize("jitter,unglue,min_addr", [(4, 0.3, 1.0), (8, 0.5, 0.97), (12, 0.7, 0.93)])
def test_lab_drawn_sloppily(tmp_path, cfg, jitter, unglue, min_addr):
    """Same content, every loose text moved by up to `jitter` px, most line ends unglued and pulled back."""
    ok = tot = links_ok = links_tot = invented = 0
    for seed in range(4):
        path = str(tmp_path / f"j{seed}.vsdx")
        truth = make_examples2.enterprise_lab(path, jitter=jitter, unglue=unglue, seed=seed)
        g = run([path], cfg).graph
        own = owners(g)
        for device, addrs in truth["addresses"].items():
            for ip, (port, vlan) in addrs.items():
                got = own.get(device, {}).get(ip)
                tot += 1
                ok += got is not None and (port is None or got[0] == port) and (vlan is None or got[1] == vlan)
        known = {ip for a in truth["addresses"].values() for ip in a} | set(truth["vips"])
        invented += sum(1 for d, a in own.items() for ip in a if ip not in known)
        got = collections.Counter(frozenset((a, b)) for a, b, _ in named_links(g))
        want = collections.Counter(frozenset(l) for l in truth["links"])
        links_ok += sum((got & want).values())
        links_tot += sum(want.values())
    assert links_ok == links_tot
    assert ok >= min_addr * tot and invented == 0


# =============================================================== firewall policy and routing
@pytest.fixture(scope="module")
def pr(lab):
    return run([os.path.join(lab[0], "policy_routing.vsdx")], load_config())


def test_policy_flows_are_not_cables(pr):
    flows = {(a, b): p for a, b, p in named_links(pr.graph, "FLOW")}
    assert {k: (v["services"], v.get("action")) for k, v in flows.items()} == {
        ("Internet", "web01"): (["tcp/443"], None), ("Internet", "mx01"): (["tcp/25"], "permit"),
        ("web01", "app01"): (["tcp/8443"], None), ("app01", "db01"): (["tcp/5432"], None),
        ("admin-ws", "db01"): (["ssh"], None),                 # the arrow head is at the line's BEGIN: direction follows the arrow
        ("Internet", "app01"): (["any"], "deny")}
    assert all(v["directed"] is True and v["type"] == "flow" for v in flows.values())
    cables = {frozenset((a, b)) for a, b, _ in named_links(pr.graph) if "fw-01" in (a, b)}
    assert cables == {frozenset(("Internet", "fw-01")), frozenset(("fw-01", "web01")), frozenset(("fw-01", "app01"))}


def test_policy_firewall_interfaces_zones_hardware(pr):
    g = pr.graph
    fw = next(n["props"] for n in g.nodes.values() if n["props"].get("name") == "fw-01")
    assert (fw["model"], fw["serial"], fw["os_version"], fw["mgmt_ip"], fw["type"]) == ("PA-3220", "0123456789AB", "10.2.4", "10.50.0.5", "firewall")
    own = owners(g)["fw-01"]
    assert {ip: (v[0], v[2].get("role")) for ip, v in own.items()} == {
        "10.50.0.5": (None, "mgmt_ip"), "198.51.100.2": ("Eth1/1", "outside"), "192.0.2.1": ("Eth1/2", "dmz"), "10.50.0.1": ("Eth1/3", "inside")}
    assert own["192.0.2.1"][2]["derived_by"] == "area-name"      # "ethernet1/2 dmz .1": the subnet of the box called DMZ
    assert own["198.51.100.2"][2]["scope"] == "documentation" and own["198.51.100.2"][2]["private"] is False
    assert g.nodes["if:dev:fw-01:eth1/1"]["props"]["zone"] == "outside"
    zones = {n["props"]["name"]: n["props"]["type"] for n in g.nodes.values() if n["label"] == "Zone"}
    assert zones["INSIDE"] == zones["DMZ"] == zones["OUTSIDE"] == "security_zone"
    assert owners(g)["web01"]["192.0.2.10"][2]["derived_by"] == "area"
    mx = next(n["props"] for n in g.nodes.values() if n["props"].get("name") == "mx01")
    assert mx["mac"] == "00:50:56:ab:cd:ef" and "model" not in mx
    assert next(p for a, b, p in named_links(g) if {a, b} == {"Internet", "fw-01"})["b_zone"] == "outside"
    copper = next(p for a, b, p in named_links(g) if {a, b} == {"fw-01", "app01"})
    assert copper["speed_mbps"] == 1000 and copper["media"] == ["copper"] and "speed_inferred" not in copper


def test_routing_areas_as_loopbacks_costs_ipv6(pr):
    g = pr.graph
    dev = {n["props"]["name"]: n["props"] for n in g.nodes.values() if n["label"] == "Device"}
    assert (dev["core-r1"]["asn"], dev["core-r1"]["loopback"], dev["core-r1"]["model"]) == (65001, "10.255.0.1", "ASR1001-X")
    assert dev["core-r2"]["router_id"] == "10.255.0.2" and "2001:db8:0:ff::2" in dev["core-r2"]["ips"]
    assert dev["branch-r4"]["vrf"] == "CUSTOMER-A"
    assert g.nodes["if:dev:core-r1:lo0"]["props"]["kind"] == "loopback"
    zones = {n["props"]["name"]: n["props"] for n in g.nodes.values() if n["label"] == "Zone"}
    assert zones["OSPF Area 0"]["type"] == "ospf_area" and zones["OSPF Area 0"]["ospf_areas"] == ["0"]
    assert zones["Area 10"]["ospf_areas"] == ["10"] and zones["AS 64512 - ISP"]["asn"] == 64512
    links = {frozenset((a, b)): p for a, b, p in named_links(g)}
    l12 = links[frozenset(("core-r1", "core-r2"))]
    assert (l12["cost"], l12["a_ip"], l12["b_ip"], l12["a_interface"]) == (10, "10.0.12.1", "10.0.12.2", "Te0/0/0")
    assert set(l12["cidrs"]) == {"10.0.12.0/30", "2001:db8:0:12::/64"} and l12["speed_mbps"] == 10000
    l23 = links[frozenset(("core-r2", "abr-r3"))]                     # a /31: ".0" and ".1" are both hosts
    assert (l23["a_ip"], l23["b_ip"], l23["media"], l23["speed_mbps"]) == ("10.0.23.0", "10.0.23.1", ["fibre"], 10000)
    bgp = links[frozenset(("core-r1", "ISP-A"))]
    assert bgp["protocols"] == ["ebgp"] and bgp["speed_mbps"] == 100 and bgp["a_ip"] == "203.0.113.2"
    v6 = g.nodes["net:2001:db8:0:12::/64"]["props"]
    assert (v6["version"], v6["prefixlen"]) == (6, 64)
    cy = "\n".join(export.cypher_statements(g))
    assert "`asn`: 65001" in cy and "`cost`: 10" in cy and "`address_int`: 167775233" in cy and "`private`: true" in cy
    assert "MERGE (a)-[e:`FLOW` {uid: row.props.uid}]->(b)" in cy


# =============================================================== bubbles, sloppy lines, context rules
def test_bubbles_pair_up_but_a_lone_circle_is_a_device(tmp_path, cfg):
    def build(p):
        a, b = p.dev(L2, 200, 200, text="sw-a", size=SIZE[L2]), p.dev(L2, 900, 600, text="sw-b", size=SIZE[L2])
        c = p.dev(L2, 900, 200, text="sw-c", size=SIZE[L2])
        b1, b2, b3 = p.bubble(320, 200, "7"), p.bubble(780, 600, "7"), p.bubble(780, 200, "7")
        k = p.line([p.edge_point(a, (320, 200)), p.edge_point(b1, (200, 200))])
        p.end_label(k, "a", "Gi0/1", dist=22, off=-14)
        k = p.line([p.edge_point(b2, (900, 600)), p.edge_point(b, (780, 600))])
        p.end_label(k, "b", "Gi0/2", dist=22, off=-14)
        p.line([p.edge_point(b3, (900, 200)), p.edge_point(c, (780, 200))])
        r1 = p.sid()
        p.shapes.append(Sh(r1, *p.P(500, 450), 0.6, 0.6, text="R1", geom="ellipse"))      # a router drawn as a circle
        p.geo[r1] = (500, 450, 60, 60)
        p.link(r1, a)
        p.bubble(1000, 100, "X")                                                           # circled label without a twin
    path = draw(tmp_path, build)
    g = run([path], cfg).graph
    # three bubbles "7": by default a link between every two of the devices, ports kept per end
    via = {frozenset((a, b)): p for a, b, p in named_links(g) if p.get("via_reference") == "7"}
    assert set(via) == {frozenset(x) for x in (("sw-a", "sw-b"), ("sw-a", "sw-c"), ("sw-b", "sw-c"))}
    ab = next(p for a, b, p in named_links(g) if (a, b) == ("sw-a", "sw-b"))
    assert (ab["a_interface"], ab["b_interface"], ab["reference_members"]) == ("Gi0/1", "Gi0/2", 3)
    assert not [n for n in g.nodes.values() if n["label"] == "Segment"]
    assert [r["kind"] for r in g.review if r["severity"] == "info" and r["kind"] == "reference-group"] == ["reference-group"]
    names = {n["props"].get("name") for n in g.nodes.values() if n["label"] == "Device"}
    assert names == {"sw-a", "sw-b", "sw-c", "R1"} and ("R1", "sw-a") in {(a, b) for a, b, _ in named_links(g)}
    # the other readings of "three or more" are a setting
    g = run([path], merge(cfg, {"references": {"multi": "segment"}})).graph
    seg = [n for n in g.nodes.values() if n["label"] == "Segment"]
    assert len(seg) == 1 and seg[0]["props"]["reference"] == "7"
    members = {g.nodes[r["a"] if r["b"] == seg[0]["uid"] else r["b"]]["props"]["name"] for r in g.rels.values()
               if r["type"] == "CONNECTED_TO" and seg[0]["uid"] in (r["a"], r["b"])}
    assert members == {"sw-a", "sw-b", "sw-c"}


def test_unmatched_bubble_is_reported(tmp_path, cfg):
    def build(p):
        a = p.dev(L2, 200, 200, text="sw-a", size=SIZE[L2])
        b = p.bubble(400, 200, "Z9", master=OFFPAGE)
        p.line([p.edge_point(a, (400, 200)), p.edge_point(b, (200, 200))])
    res = run([draw(tmp_path, build)], cfg)
    assert [r["kind"] for r in res.graph.review] == ["unmatched-reference"]
    assert not [n for n in res.graph.nodes.values() if n["label"] == "Segment"]


def test_colour_key_from_config_and_from_a_legend(tmp_path, cfg):
    def build(p):
        p.box(40, 40, 330, 150, text="Legend")
        p.line([(60, 90), (120, 90)], color="#ff0000")
        p.text(200, 90, "Storage VLAN 40", w=120)
        p.line([(60, 125), (120, 125)], color="#0070c0")
        p.text(210, 125, "vMotion 10.9.9.0/24", w=140)
        a, b = p.dev(SRV, 500, 400, text="esx01", size=SIZE[SRV]), p.dev(L2, 900, 400, text="sw1", size=SIZE[L2])
        p.link(a, b, color="#ff0000", shift=(0, -10))
        k = p.link(a, b, color="#0070c0", shift=(0, 10))
        p.end_label(k, "a", ".21", off=14)
        p.text(500, 480, ".77", color="#00b050", w=30)
    path = draw(tmp_path, build)
    res = run([path], merge(cfg, {"color_keys": [{"color": "#00b050", "on": "text", "set": {"vlan": 99, "cidr": "10.99.0.0/24"}}]}))
    links = sorted((p["line_color"], p.get("a_ip")) for a, b, p in named_links(res.graph))
    assert links == [("#0070c0", "10.9.9.21"), ("#ff0000", None)]          # ".21" on the blue line: the legend says blue = 10.9.9.0/24
    own = owners(res.graph)["esx01"]
    assert own["10.99.0.77"][1] == 99 and own["10.99.0.77"][2]["derived_by"] == "colour"
    keys = {(k["on"], k["color"]): k for k in res.pages[0][1].context.to_dict()["color_keys"]}
    assert keys[("line", "#ff0000")]["vlans"] == [40] and keys[("line", "#0070c0")]["cidrs"] == ["10.9.9.0/24"]


def test_address_plan_on_another_page_and_ambiguity_is_not_guessed(tmp_path, cfg):
    def build(p, q):
        p.box(40, 40, 420, 140, text="IP plan\nVLAN 10 Users 10.7.10.0/24\nVLAN 20 Voice 10.7.20.0/24")
        q.dev(L3, 300, 300, text="dsw1\nVlan10 .1\nVlan20 .1\n.250", size=SIZE[L3])
    res = run([draw(tmp_path, build, pages=2)], cfg)
    own = owners(res.graph)["dsw1"]
    assert {ip: (v[0], v[1]) for ip, v in own.items()} == {"10.7.10.1": ("Vlan10", 10), "10.7.20.1": ("Vlan20", 20)}
    amb = [r for r in res.graph.review if r["kind"] in ("ambiguous-address", "unresolved-ip")]
    assert len(amb) == 1 and ".250" in amb[0]["message"]                    # no VLAN, no colour, no area: reported, not guessed
    dev = next(n["props"] for n in res.graph.nodes.values() if n["props"].get("name") == "dsw1")
    assert dev["partial_ips"] == [".250"]
    single = run([draw(tmp_path, build, pages=2, name="s.vsdx")], merge(cfg, {"context": {"scope": "page"}}))
    assert not owners(single.graph).get("dsw1")                             # with page scope the plan on page 1 does not apply


def test_manual_typed_properties_on_devices_and_links(tmp_path, cfg):
    def build(p):
        a, b = p.dev(RTR, 200, 300, text="r1", size=SIZE[RTR]), p.dev(RTR, 800, 300, text="r2", size=SIZE[RTR])
        p.link(a, b, master=CONN)
    path = draw(tmp_path, build)
    ov = {"t.vsdx#1#3": {"props": {"latency_ms": "12.5", "provider": "ACME", "monitored": "true"}},
          "t.vsdx#1#1": {"props": {"rack_unit": "14"}}}
    res = run([path], cfg, ov)
    p = named_links(res.graph)[0][2]
    assert (p["latency_ms"], p["provider"], p["monitored"]) == (12.5, "ACME", True)
    assert next(n["props"] for n in res.graph.nodes.values() if n["props"].get("name") == "r1")["rack_unit"] == 14
