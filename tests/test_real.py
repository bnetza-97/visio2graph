"""Genuine Visio network drawings compared with what a person reads in the picture.

The expectations below were written down from rendered pictures of the files, not from the output of the tool. The
files themselves are not part of the repository: tests/fetch_corpus.sh downloads them, real_network.tsv lists their
sources. A file that has changed at its source since then is skipped."""
import collections
import hashlib
import os
import re
import shutil
import sys
import xml.etree.ElementTree as ET

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from visio2graph.app import run                          # noqa: E402
from visio2graph.config import load_config               # noqa: E402
from visio2graph.export import write_graphml                # noqa: E402

REAL = os.path.join(os.environ.get("V2G_CORPUS", os.path.join(HERE, "corpus")), "real_network")
SOURCES = [l.rstrip("\n").split("\t") for l in open(os.path.join(HERE, "real_network.tsv"), encoding="utf-8")
           if l.strip() and not l.startswith("#")]
pytestmark = pytest.mark.skipif(not os.path.isdir(REAL), reason="run tests/fetch_corpus.sh to enable")
OFFICE = shutil.which("soffice") or shutil.which("libreoffice")


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def read(cfg, tmp_path_factory):
    cache, work = {}, str(tmp_path_factory.mktemp("real"))

    def get(name):
        if name in cache:
            return cache[name]
        path, sha = next((s[0], s[1]) for s in SOURCES if os.path.basename(s[0]) == name)
        full = os.path.join(REAL, path)
        if not os.path.exists(full):
            pytest.skip(f"{name} could not be downloaded")
        if hashlib.sha256(open(full, "rb").read()).hexdigest() != sha:
            pytest.skip(f"{name} has changed at its source")
        if name.endswith(".vsd"):
            if not OFFICE:
                pytest.skip("LibreOffice not installed")
            full = shutil.copy(full, work)                  # the conversion is written beside the file
        res = run([full], cfg)
        assert not res.errors, res.errors
        cache[name] = View(res)
        return cache[name]
    return get


class View:
    """The graph in the words of a person looking at the drawing: named things, and which of them are joined."""

    def __init__(self, res):
        self.res, self.g = res, res.graph
        n = self.g.nodes
        self.dev = {k: v["props"] for k, v in n.items() if v["label"] == "Device"}
        self.by_name = {p["name"]: p for p in self.dev.values() if p.get("name")}
        self.links = [r for r in self.g.rels.values() if r["type"] == "CONNECTED_TO"]
        self.zones_of = collections.defaultdict(set)            # a device drawn on two pages can be in two areas
        for r in self.g.rels.values():
            if r["type"] == "IN_ZONE":
                self.zones_of[self.say(r["a"])].add(self.say(r["b"]))

    def say(self, uid):
        """Name, or the type of something without a name."""
        p = self.g.nodes[uid]["props"]
        return p.get("name") or p.get("type")

    def pairs(self):
        return collections.Counter(tuple(sorted((self.say(r["a"]), self.say(r["b"])))) for r in self.links)

    def around(self, name):
        return collections.Counter(o for p, c in self.pairs().items() if name in p
                                   for o in [p[0] if p[1] == name else p[1]] for _ in range(c))

    def ips(self, name):
        return sorted(self.by_name[name].get("ips") or [], key=lambda a: [int(x) for x in a.split(".")])

    def types(self):
        return collections.Counter(p["type"] for p in self.dev.values())


def joined(*pairs):
    return collections.Counter(tuple(sorted(p)) for p in pairs)


# ================================================================= every file
@pytest.mark.parametrize("name", [os.path.basename(s[0]) for s in SOURCES])
def test_every_real_drawing_converts_to_a_sound_graph(read, name, tmp_path):
    v = read(name)
    g = v.g
    assert v.dev, "a network drawing without a single device"
    for r in g.rels.values():
        assert r["a"] in g.nodes and r["b"] in g.nodes
    for r in v.links:
        assert 0 < r["props"]["confidence"] <= 1
    for n in g.nodes.values():
        for val in n["props"].values():
            assert not (isinstance(val, str) and re.search("[​﻿]", val))
    out = str(tmp_path / "g.graphml")
    write_graphml(g, out)
    ET.parse(out)


# ================================================================= small LANs on an Ethernet bar
@pytest.mark.parametrize("name,hosts", [
    ("environment_setup.vsdx", {"User Machine": "10.0.2.18", "Attacker": "10.0.2.17", "Local DNS Server": "10.0.2.16"}),
    ("environment_setup_remote.vsdx", {"User VM": "10.0.2.6", "DNS Server": "10.0.2.7", "Attacker VM": "10.0.2.8"}),
    ("environment_setup_vm.vsdx", {"User VM": "10.0.2.6", "DNS Server": "10.0.2.7", "Attacker VM": "10.0.2.8"}),
])
def test_hosts_on_a_lan_bar(read, name, hosts):
    """The last two files name the middle host twice: "DNS Server" on the symbol, "Local DNS Server" with the address below."""
    v = read(name)
    for host, ip in hosts.items():
        assert v.ips(host) == [ip], host
        assert v.around("LAN")[host] == 1
    assert "ips" not in next(n["props"] for n in v.g.nodes.values() if n["props"].get("name") == "LAN")


def test_ethernet_lan_template(read):
    v = read("tf16393633.vstx")
    assert v.pairs() == joined(*[("Ethernet", x) for x in ("Department 1", "Department 2", "Department 3", "Department Server",
                                                          "Printers", "Router-Firewall")], ("Router-Firewall", "cloud"))
    assert v.ips("Department 1") == ["10.22.59.1", "10.22.59.2", "10.22.59.3"]          # written 10.22.59.01
    assert v.ips("Department 2") == ["10.22.59.4", "10.22.59.5"]
    assert v.ips("Department 3") == ["10.22.59.6", "10.22.59.7", "10.22.59.8"]
    assert v.ips("Department Server") == ["10.22.59.9"]
    assert v.ips("Printers") == ["10.22.59.10", "10.22.59.11", "10.22.59.12"]


# ================================================================= office, home and campus networks
def test_star_office_network(read):
    """Server clusters on Ethernet bars whose arms partly touch the servers without glue."""
    v = read("tf16403888.vsdx")
    assert v.types() == {"server": 6, "switch": 5, "client": 4, "printer": 4, "router": 1, "firewall": 1}
    router = next(k for k, p in v.dev.items() if p["type"] == "router")
    ends = collections.Counter(v.dev[r["b"] if r["a"] == router else r["a"]]["type"] for r in v.links if router in (r["a"], r["b"]))
    assert ends == {"switch": 5, "firewall": 1}
    by_zone = collections.defaultdict(collections.Counter)
    for r in v.g.rels.values():
        if r["type"] == "IN_ZONE" and r["a"] in v.dev:
            by_zone[v.say(r["b"])][v.dev[r["a"]]["type"]] += 1
    assert by_zone["Email Server Cluster"] == {"server": 3, "switch": 1}
    assert by_zone["Database Server Cluster"] == {"server": 3, "switch": 1}
    servers = [k for k, p in v.dev.items() if p["type"] == "server"]
    for s in servers:                                       # each server hangs on the switch of its own cluster
        ends = [r["b"] if r["a"] == s else r["a"] for r in v.links if s in (r["a"], r["b"])]
        assert len(ends) == 1 and v.dev[ends[0]]["type"] == "switch"
    assert not any(r["a"] == r["b"] for r in v.links)


def test_office_network_plan(read):
    v = read("tf16403889.vsdx")
    mail = "Email, Records and Compliance Documentation"
    assert v.pairs() == joined((mail, "firewall"), ("firewall", "Corporate Router"), ("Corporate Router", "Network Printer"),
                               ("Corporate Router", "wireless"), ("Corporate Router", "Administration Team"),
                               *[("Administration Team", "client")] * 3)
    assert v.res.docs[0].pages[0].title == "Office Network Plan"         # and not the name of the firewall below it


def test_home_network_template(read):
    v = read("tf78855695.vstx")
    assert v.pairs() == joined(("Router", "Workstation"), ("Router", "Printer/Copier/Scanner"), ("Router", "Flat Screen Internet TV"),
                               ("Router", "wireless"))
    assert {n: "".join(v.zones_of[n]) for n in ("Router", "Workstation", "Laptop 2", "Flat Screen Internet TV", "Laptop 1", "Smartphone")} == {
        "Router": "Study Room", "Workstation": "Study Room", "Laptop 2": "Living Room", "Flat Screen Internet TV": "Living Room",
        "Laptop 1": "Bedroom", "Smartphone": "Bedroom"}


def test_enterprise_network(read):
    v = read("Temitayo_Olanrewaju_-_Enterprise_Network_Diagram.vsdx")
    p = v.pairs()
    for a, b in (("DHCP", "VPN"), ("DNS", "VPN"), ("VPN", "switch"), ("AD", "switch"), ("Internet", "firewall"), ("Database", "switch")):
        assert p[tuple(sorted((a, b)))], (a, b)
    for n in ("DHCP", "DNS", "VPN"):
        assert "DMZ" in v.zones_of[n], n
    assert v.zones_of["Database"] == {"West office LAN"}
    assert not any(r["a"] == r["b"] for r in v.links)


# ================================================================= WAN, cloud, data centre
def test_active_directory_sites(read):
    """Site links are ovals with two arms; subnets stand below the sites, with padded octets (10.01.02.0/24)."""
    v = read("ADtopology.vsdx")
    assert v.pairs() == joined(("Seattle", "Toronto"), ("Seattle", "San Diego"), ("San Diego", "Dallas"), ("Toronto", "Dallas"))
    cost = {tuple(sorted((v.say(r["a"]), v.say(r["b"])))): r["props"]["cost"] for r in v.links}
    assert cost == {("Seattle", "Toronto"): 100, ("San Diego", "Seattle"): 100, ("Dallas", "San Diego"): 100, ("Dallas", "Toronto"): 300}
    nets = {s: sorted(v.by_name[s].get("subnets") or v.by_name[s].get("cidrs") or []) for s in ("Seattle", "Toronto", "San Diego", "Dallas")}
    assert nets == {"Seattle": ["10.1.1.0/24", "10.1.2.0/24", "10.1.3.0/24"], "Toronto": ["10.2.1.0/24", "10.2.2.0/24", "10.2.3.0/24"],
                    "San Diego": ["10.3.1.0/24", "10.3.2.0/24"], "Dallas": ["10.4.1.0/24"]}
    dcs = {"DC-Seattle01", "DC-Seattle02", "DC-Toronto01", "DC-Toronto02", "DC-Dallas01", "DC-San Diego01", "DC-San Diego02"}
    assert {n for n, p in v.by_name.items() if p["type"] == "server"} == dcs


def test_charging_network_landscape(read):
    """Nine numbered connections drawn with "channel" connectors; the end cells of <1> are out of date."""
    v = read("EVSE-SAP-System-SCP_Landscape_Network.vsdx")
    got = {}
    for r in v.links:
        nr = re.search(r"<(\d)>", " ".join(str(x) for x in r["props"].values()))
        got[int(nr.group(1))] = frozenset((v.say(r["a"]), v.say(r["b"])))
    web, rest, ws, mongo = "Web", "REST Server", "WS/SOAP OCPP Servers", "MongoDB Server"
    assert got == {1: frozenset((web, "HTTP Server")), 2: frozenset((web, rest)), 3: frozenset(("Mobile App", rest)),
                   4: frozenset(("Charging Station", ws)), 5: frozenset(("Charging Station", ws)), 6: frozenset((rest, ws)),
                   7: frozenset((mongo, ws)), 8: frozenset((mongo, rest)), 9: frozenset(("SMTP Server", rest))}
    for n in ("SMTP Server", "Charging Station", "Mobile App", web):
        assert v.zones_of[n] == {"Internet"}, n
    for n in ("HTTP Server", rest, ws, mongo):
        assert v.zones_of[n] == {"SCP eMobility Network"}, n


def test_rack_switches_are_devices_not_lines(read):
    """Rack equipment of the vendor stencils is a 1-D shape in Visio."""
    v = read("FinalDemo.vsdx")
    assert v.types() == {"switch": 5}
    assert len(v.links) == 9 and not any(r["a"] == r["b"] for r in v.links)


def test_aws_hybrid_connections(read):
    v = read("hybrid-connections.vsdx")
    p = v.pairs()
    router, endpoint = "Customer or partner router", "AWS Direct Connect Endpoint"
    assert p[tuple(sorted((router, endpoint)))] == 2
    assert p[tuple(sorted((router, "Customer router / firewall")))] == 2
    assert p[tuple(sorted((endpoint, "S3")))] == 1
    assert p[tuple(sorted((endpoint, "Virtual Private Gateway")))] == 1
    assert p[("Direct Connect Gateway", "Virtual Private Gateway")] == 2
    vlans = sorted(x for r in v.links for x in (r["props"].get("vlans") or []))
    assert vlans == [1, 2]


# ================================================================= binary .vsd by way of LibreOffice
def test_old_binary_file_keeps_its_symbols_together(read):
    v = read("TCP_Env_setup.vsd")
    assert set(v.by_name) == {"Client", "Server", "Attacker", "Gateway", "Internet"} and len(v.dev) == 5
    assert v.pairs() == joined(("Client", "Gateway"), ("Server", "Gateway"), ("Attacker", "Gateway"), ("Gateway", "Internet"))
    assert [v.ips(n) for n in ("Client", "Server", "Attacker")] == [["10.0.2.5"], ["10.0.2.6"], ["10.0.2.7"]]


def test_lines_on_an_invisible_layer_are_no_links(read):
    """The author switched the connector layer off: the picture shows no line between any two devices."""
    v = read("network-PDInc-lab.vsd")
    assert {"Internet", "Data Center Networks", "Jenkins Master", "Git repo", "Auth", "Mirrors", "DNS", "Build Slaves"} <= set(v.by_name)
    assert v.links == []
