"""The Neo4j import, checked against a live database.

Skipped unless a database is named:

    tests/neo4j_up.sh                      # starts a throw-away Neo4j in Docker and prints the two lines below
    export V2G_NEO4J_URI=bolt://127.0.0.1:17687
    export V2G_NEO4J_PASSWORD=v2g-test-pass
    python -m pytest tests/test_neo4j.py -q

The tests EMPTY the database they are pointed at. They refuse to start on a database that already holds
data unless V2G_NEO4J_WIPE=1 is set.
"""
import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from visio2graph.app import run, write_outputs          # noqa: E402
from visio2graph.cli import main as cli                 # noqa: E402
from visio2graph.config import load_config              # noqa: E402
from visio2graph.export import cypher_statements, push_neo4j   # noqa: E402
from visio2graph.graph import Graph                     # noqa: E402

URI = os.environ.get("V2G_NEO4J_URI", "")
USER = os.environ.get("V2G_NEO4J_USER", "neo4j")
PW = os.environ.get("V2G_NEO4J_PASSWORD", "")
CORPUS = os.environ.get("V2G_CORPUS", os.path.join(HERE, "corpus"))
EXAMPLES = sorted(glob.glob(os.path.join(ROOT, "examples", "diagrams", "*.vsdx")))

pytestmark = [pytest.mark.neo4j, pytest.mark.skipif(not URI, reason="set V2G_NEO4J_URI (see tests/neo4j_up.sh)")]


@pytest.fixture(scope="module")
def db():
    neo4j = pytest.importorskip("neo4j")
    driver = neo4j.GraphDatabase.driver(URI, auth=(USER, PW))
    try:
        driver.verify_connectivity()
    except Exception as e:                                   # noqa: BLE001
        driver.close()
        pytest.fail(f"V2G_NEO4J_URI={URI} is set but the database cannot be used: {e}")
    with driver.session() as s:
        n = s.run("MATCH (n) RETURN count(n) AS c").single()["c"]
    if n and os.environ.get("V2G_NEO4J_WIPE") != "1":
        driver.close()
        pytest.fail(f"{URI} holds {n} nodes. These tests delete everything; use an empty database or set V2G_NEO4J_WIPE=1.")
    yield driver
    _wipe(driver)
    driver.close()


def _wipe(driver):
    with driver.session() as s:
        s.run("MATCH (n) DETACH DELETE n").consume()


@pytest.fixture
def empty(db):
    _wipe(db)
    return db


def q(driver, query, **params):
    with driver.session() as s:
        return [r.data() for r in s.run(query, **params)]


def dump(driver):
    nodes = {r["uid"]: (r["l"], r["p"]) for r in q(driver, "MATCH (n) RETURN n.uid AS uid, labels(n) AS l, properties(n) AS p")}
    rels = q(driver, "MATCH (a)-[e]->(b) RETURN a.uid AS a, b.uid AS b, type(e) AS t, properties(e) AS p")
    return nodes, rels


def expected(v):
    """What a property value must look like in the database - written out here on its own, not taken from the
    exporter, so that the two can disagree."""
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        items = [x for x in v if x is not None and not isinstance(x, (list, dict))]
        kinds = {type(x) if isinstance(x, (bool, str)) else float for x in items}
        if len(kinds) > 1:
            return [("true" if x else "false") if isinstance(x, bool) else str(x) for x in items]
        if any(isinstance(x, float) for x in items):         # one kind per list: 1 next to 2.5 becomes 1.0
            return [float(x) for x in items]
        return items
    return v


def same(a, b):
    if isinstance(a, float) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=1e-12, abs_tol=0.0) or a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


def assert_in_db(driver, graph):
    """Every node, relationship and property of the graph is in the database, with its type, and nothing else is."""
    d = graph.to_dict()
    nodes, rels = dump(driver)
    assert len(nodes) == len(d["nodes"])
    for n in d["nodes"]:
        labels, props = nodes[n["uid"]]
        assert labels == [n["label"]]
        want = dict({k: expected(v) for k, v in n["props"].items() if v is not None}, uid=n["uid"])
        assert set(props) == set(want), n["uid"]
        for k, v in want.items():
            assert same(v, props[k]), (n["uid"], k, v, props[k])
    assert len(rels) == len(d["rels"])
    got = {}
    for r in rels:
        got.setdefault((r["a"], r["b"], r["t"], r["p"].get("uid")), []).append(r["p"])
    for r in d["rels"]:
        want = {k: expected(v) for k, v in r["props"].items() if v is not None}
        found = got[(r["a"], r["b"], r["type"], want.get("uid"))]
        assert len(found) == 1, r
        assert set(found[0]) == set(want), r
        for k, v in want.items():
            assert same(v, found[0][k]), (r["type"], k, v, found[0][k])
    return nodes, rels


def push(graph):
    return push_neo4j(graph, URI, USER, PW)


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def examples(cfg, tmp_path_factory):
    out = str(tmp_path_factory.mktemp("n4j_examples"))
    res = run(EXAMPLES, cfg, outdir=out)
    write_outputs(res, cfg, out)
    return res, out


def fake(nodes, rels=()):
    g = Graph()
    g.nodes = {n["uid"]: n for n in nodes}
    g.rels = dict(enumerate(rels))
    return g


def dev(uid, /, **props):
    return {"uid": uid, "label": "Device", "props": props}


# ----------------------------------------------------------------------------------- whole graphs
def test_examples_arrive_complete_and_typed(empty, examples):
    res, _ = examples
    assert len(res.graph.nodes) > 400 and len(res.graph.rels) > 800
    push(res.graph)
    assert_in_db(empty, res.graph)
    # a few values by hand, to be sure the comparison above is not comparing nothing
    r = q(empty, "MATCH (i:IPAddress) WHERE i.address_int IS NOT NULL RETURN count(*) AS c, min(i.address_int) AS lo")[0]
    assert r["c"] > 50 and isinstance(r["lo"], int)
    assert q(empty, "MATCH (v:Vlan) RETURN count(*) AS c")[0]["c"] == sum(1 for n in res.graph.nodes.values() if n["label"] == "Vlan")
    assert all(isinstance(r["v"], list) for r in q(empty, "MATCH ()-[l:CONNECTED_TO]->() WHERE l.vlans IS NOT NULL RETURN l.vlans AS v"))


def test_import_is_idempotent(empty, examples):
    res, _ = examples
    push(res.graph)
    first = dump(empty)
    push(res.graph)
    push(res.graph)
    second = dump(empty)
    assert first[0] == second[0]
    assert sorted(map(repr, first[1])) == sorted(map(repr, second[1]))


def _script_statements(path):
    text = open(path, encoding="utf-8").read()
    body = "\n".join(l for l in text.split("\n") if not l.startswith("//"))
    return [s.strip() for s in body.split(";\n\n") if s.strip()]


def test_import_script_file_gives_the_same_database_as_push(empty, examples):
    """import.cypher is what most people load: run the file itself, statement by statement."""
    res, out = examples
    stmts = _script_statements(os.path.join(out, "neo4j", "import.cypher"))
    assert stmts == cypher_statements(res.graph)
    with empty.session() as s:
        for st in stmts:
            s.run(st).consume()
    assert_in_db(empty, res.graph)


def _cypher_shell():
    """How to call cypher-shell: a local one, or the one inside the Docker container named in V2G_NEO4J_CONTAINER."""
    if shutil.which("cypher-shell"):
        return ["cypher-shell", "-a", URI, "-u", USER, "-p", PW], None
    c = os.environ.get("V2G_NEO4J_CONTAINER")
    if c and shutil.which("docker"):
        return ["docker", "exec", "-i", c, "cypher-shell", "-u", USER, "-p", PW], c
    return None, None


def test_import_script_through_cypher_shell(empty, examples):
    """The documented way: cypher-shell -f import.cypher. Its parser is not the driver's (comments, ';', escapes)."""
    cmd, _ = _cypher_shell()
    if not cmd:
        pytest.skip("no cypher-shell (install it or set V2G_NEO4J_CONTAINER to the Docker container running Neo4j)")
    res, out = examples
    with open(os.path.join(out, "neo4j", "import.cypher"), "rb") as f:
        p = subprocess.run(cmd + ["--fail-fast"], stdin=f, capture_output=True, timeout=300)
    assert p.returncode == 0, p.stderr.decode()[-2000:]
    assert_in_db(empty, res.graph)


def test_hostile_text_through_cypher_shell(empty, tmp_path):
    cmd, _ = _cypher_shell()
    if not cmd:
        pytest.skip("no cypher-shell")
    g = fake([dev("d:1", **{k: v for k, v in HOSTILE.items() if isinstance(v, str)}), dev("d:2", name="B")],
             [{"type": "CONNECTED_TO", "a": "d:1", "b": "d:2", "props": {"uid": "l;\n\n1", "note": "x; // y\n:exit\n"}}])
    from visio2graph.export import write_neo4j
    write_neo4j(g, str(tmp_path))
    with open(tmp_path / "import.cypher", "rb") as f:
        p = subprocess.run(cmd + ["--fail-fast"], stdin=f, capture_output=True, timeout=120)
    assert p.returncode == 0, p.stderr.decode()[-2000:]
    assert_in_db(empty, g)


def test_big_graph_in_batches(empty):
    n = 1203                                                # more than one batch, not a multiple of the batch size
    g = fake([dev(f"dev:n{i}", name=f"n{i}", x=i * 0.5, ips=[f"10.0.{i // 250}.{i % 250 + 1}"]) for i in range(n)],
             [{"type": "CONNECTED_TO", "a": f"dev:n{i}", "b": f"dev:n{(i * 7 + 1) % n}", "props": {"uid": f"link:{i}", "speed_mbps": 1000}}
              for i in range(n)])
    assert len(cypher_statements(g)) == 1 + 7 + 7
    push(g)
    assert_in_db(empty, g)


# ----------------------------------------------------------------------------------- awkward values
HOSTILE = {
    "quotes": "it's \"x\" `b` \\ back\\slash \\' end\\",
    "newlines": "a\nb\r\nc\td\r",
    "unicode": "Zürich ✓ 日本 \U0001F600 ‮rtl",
    "looks_escaped": "\\u0041 \\n \\' literal",
    "control": "a\x00b\x01c\x08d\x0c\x1fe\x7f  f",
    "cypher": "$param ${x} // comment /* c */ ; MATCH (n) DETACH DELETE n;",
    "separators": "x;\n\ny;\n\n",
    "empty": "",
    "max_int": 2 ** 63 - 1, "min_int": -2 ** 63,
    "float": 1e308, "tiny": 5e-324, "neg_zero": -0.0, "int_as_float": 3.0,
    "true": True, "false": False,
    "ints": [1, 2, 3], "floats": [1.5, 2.5], "strings": ["a", "b'c"], "bools": [True, False], "empty_list": [],
    "int_and_float": [1, 2.5],
    "dict": {"a": [1, 2], "b": "c'"},
}


def test_awkward_values_arrive_unchanged(empty):
    g = fake([dev("d:1", name="A", **HOSTILE), dev("d:2", name="B")],
             [{"type": "CONNECTED_TO", "a": "d:1", "b": "d:2", "props": dict(HOSTILE, uid="l1")}])
    push(g)
    nodes, rels = assert_in_db(empty, g)
    p = nodes["d:1"][1]
    assert p["quotes"] == HOSTILE["quotes"] and p["newlines"] == "a\nb\r\nc\td\r" and p["control"] == HOSTILE["control"]
    assert p["max_int"] == 2 ** 63 - 1 and p["int_and_float"] == [1.0, 2.5] and p["true"] is True
    assert q(empty, "MATCH (n) RETURN count(n) AS c")[0]["c"] == 2          # the text that looks like Cypher did nothing


@pytest.mark.parametrize("value,stored", [
    (2 ** 63, "9223372036854775808"),                       # beyond 64 bit: kept as text instead of failing the import
    (-2 ** 70, str(-2 ** 70)),
    (2 ** 127, str(2 ** 127)),                              # an IPv6 address as a number
    ([2 ** 65, 1], [str(2 ** 65), "1"]),
    (float("nan"), None), (float("inf"), None), (float("-inf"), None),      # not storable: left out
    ([1.5, float("nan")], [1.5]),
    ([1, "a", 2.5, True], ["1", "a", "2.5", "true"]),       # Neo4j lists hold one type
    (["a", None, "b"], ["a", "b"]),
    (["x", [1], {"a": 1}], ["x"]),
    ("a\ud800b", "a?b"),                                    # half a surrogate pair from a damaged file
    (None, None),
])
def test_values_neo4j_cannot_store_do_not_stop_the_import(empty, value, stored):
    g = fake([dev("d:1", name="A", v=value), dev("d:2", name="B", keep=1)],
             [{"type": "CONNECTED_TO", "a": "d:1", "b": "d:2", "props": {"uid": "l1", "v": value}}])
    push(g)
    nodes, rels = dump(empty)
    assert nodes["d:1"][1].get("v") == stored and nodes["d:1"][1]["name"] == "A" and nodes["d:2"][1]["keep"] == 1
    assert rels[0]["p"].get("v") == stored


def test_awkward_names_of_labels_types_keys_and_ids(empty):
    g = fake([dev("d:1", **{"": 1, "a b": 2, "9x": 3, "ü": 4, "`tick`": 5, "uid": "not-the-id"}),
              {"uid": "x'y\\\n;", "label": "My Label!", "props": {"name": "odd id"}},
              {"uid": "e", "label": "", "props": {}}, {"uid": "9", "label": "9abc", "props": {}}],
             [{"type": "has-thing", "a": "d:1", "b": "x'y\\\n;", "props": {}}, {"type": "", "a": "d:1", "b": "e", "props": {}},
              {"type": "1st", "a": "d:1", "b": "9", "props": {"k": 1}}, {"type": "X", "a": "d:1", "b": "nowhere", "props": {}}])
    push(g)
    nodes, rels = dump(empty)
    assert {u: l for u, (l, _) in nodes.items()} == {"d:1": ["Device"], "x'y\\\n;": ["My_Label_"], "e": ["Thing"], "9": ["9abc"]}
    assert nodes["d:1"][1] == {"uid": "d:1", "_": 4, "a_b": 2, "9x": 3, "_tick_": 5}       # '' and 'ü' share '_': last wins
    assert sorted((r["t"], r["b"]) for r in rels) == [("1ST", "9"), ("HAS_THING", "x'y\\\n;"), ("RELATED_TO", "e")]


def test_parallel_links_stay_apart_and_unnamed_relations_merge(empty):
    g = Graph()
    g.node("dev:a", "Device", name="a")
    g.node("dev:b", "Device", name="b")
    g.rel("CONNECTED_TO", "dev:a", "dev:b", uid="link:1", a_interface="Gi0/1")
    g.rel("CONNECTED_TO", "dev:a", "dev:b", uid="link:2", a_interface="Gi0/2")
    g.rel("CONNECTED_TO", "dev:b", "dev:a", uid="link:3")
    g.rel("IN_ZONE", "dev:a", "dev:b")
    g.rel("IN_ZONE", "dev:a", "dev:b", note="again")
    push(g)
    push(g)
    assert_in_db(empty, g)
    assert q(empty, "MATCH (:Device {name:'a'})-[l:CONNECTED_TO]->(:Device {name:'b'}) RETURN l.a_interface AS i ORDER BY i") == \
        [{"i": "Gi0/1"}, {"i": "Gi0/2"}]


# ----------------------------------------------------------------------------------- behaviour over several imports
def test_second_import_updates_and_joins(empty, cfg, tmp_path):
    """Two drawings imported one after the other: a device on both is one node; a changed value is updated."""
    from vsdx_builder import write_vsdx
    from make_examples import Page, MASTERS, SW, RTR

    def drawing(name, other, ip):
        p = Page(800, 500)
        a = p.dev(SW, 150, 250, "core-sw1", size=(60, 40))
        b = p.dev(RTR, 600, 250, f"{other}\n{ip}", size=(60, 40))
        p.link(a, b)
        path = str(tmp_path / name)
        write_vsdx(path, MASTERS, [{"name": "Net", "w": p.w, "h": p.h, "shapes": p.shapes, "connects": p.connects}])
        return path

    one = run([drawing("one.vsdx", "edge-r1", "10.1.1.1")], cfg).graph
    two = run([drawing("two.vsdx", "edge-r2", "10.2.2.2")], cfg).graph
    assert "dev:core-sw1" in one.nodes and "dev:core-sw1" in two.nodes
    push(one)
    push(two)
    assert q(empty, "MATCH (d:Device) RETURN d.name AS n ORDER BY n") == [{"n": "core-sw1"}, {"n": "edge-r1"}, {"n": "edge-r2"}]
    assert q(empty, "MATCH (:Device {name:'core-sw1'})-[:CONNECTED_TO]-(o:Device) RETURN o.name AS n ORDER BY n") == \
        [{"n": "edge-r1"}, {"n": "edge-r2"}]
    assert q(empty, "MATCH (:Device {name:'core-sw1'})-[:SHOWN_ON]->(:Page)-[:PAGE_OF]->(f:Diagram) RETURN f.name AS n ORDER BY n") == \
        [{"n": "one.vsdx"}, {"n": "two.vsdx"}]
    # the first drawing again, with a new address on the router
    push(run([drawing("one.vsdx", "edge-r1", "10.1.1.99")], cfg).graph)
    assert q(empty, "MATCH (d:Device) RETURN count(d) AS c") == [{"c": 3}]
    assert "10.1.1.99" in q(empty, "MATCH (d:Device {name:'edge-r1'})-[:HAS_IP]->(i) RETURN collect(i.address) AS a")[0]["a"]


# ----------------------------------------------------------------------------------- the documentation
def _documented_queries():
    out = []
    for f in ("README.md", os.path.join("docs", "USAGE.md")):
        for line in open(os.path.join(ROOT, f), encoding="utf-8"):
            m = re.match(r"\s{4,}(MATCH .*?)(?:\s+//.*)?$", line.rstrip())
            if m:
                out.append(m.group(1))
    return sorted(set(out))


def test_documentation_has_queries():
    assert len(_documented_queries()) >= 8


def test_every_documented_query_runs_and_most_find_something(empty, examples):
    res, _ = examples
    push(res.graph)
    empty_ok = ("security_domain: 'red'})-[l:CONNECTED_TO]-", "security_domain: 'red'})-[:CONNECTED_TO]-",   # "must be empty"
                "d.type = 'unknown'")
    for query in _documented_queries():
        with empty.session() as s:
            result = s.run(query)
            rows = [r.data() for r in result]
            notes = [n for n in (result.consume().notifications or [])
                     if n.get("severity") == "WARNING" and "Unknown" in (n.get("code") or "")]
        assert not notes, (query, notes)                    # a property, label or type that the import never writes
        if not any(e in query for e in empty_ok):
            assert rows, f"documented query finds nothing in the example diagrams: {query}"


def test_documented_answers_agree_with_the_graph(empty, examples):
    res, _ = examples
    g = res.graph
    push(g)
    # range query on the integer form of an address
    import ipaddress
    net = ipaddress.ip_network("10.1.0.0/16")
    want = sorted(n["props"]["address"] for n in g.nodes.values() if n["label"] == "IPAddress"
                  and n["props"].get("version") == 4 and ipaddress.ip_address(n["props"]["address"]) in net)
    got = q(empty, "MATCH (i:IPAddress) WHERE i.address_int >= $lo AND i.address_int <= $hi RETURN i.address AS a ORDER BY a",
            lo=int(net.network_address), hi=int(net.broadcast_address))
    assert want and sorted(r["a"] for r in got) == want
    # every address lies in the subnet it is tied to
    for r in q(empty, "MATCH (i:IPAddress)-[:IN_SUBNET]->(s:Subnet) RETURN i.address AS a, i.address_int AS n, s.cidr AS c, "
                      "s.first_int AS lo, s.last_int AS hi"):
        assert ipaddress.ip_address(r["a"]) in ipaddress.ip_network(r["c"])
        if r["n"] is not None:
            assert r["lo"] <= r["n"] <= r["hi"]
    # link ends: the interface named on a link exists on that device and the two are wired together
    rows = q(empty, "MATCH (a:Device)-[l:CONNECTED_TO]->(b:Device) WHERE l.a_interface IS NOT NULL AND l.b_interface IS NOT NULL "
                    "OPTIONAL MATCH (a)-[:HAS_INTERFACE]->(ia:Interface {name: l.a_interface})-[w:LINKED_TO {uid: l.uid}]-"
                    "(ib:Interface {name: l.b_interface})<-[:HAS_INTERFACE]-(b) RETURN l.uid AS uid, count(w) AS wired")
    assert len(rows) > 30 and [r["uid"] for r in rows if r["wired"] != 1] == []
    # port-channels have their members
    assert q(empty, "MATCH (m:Interface)-[:MEMBER_OF]->(po:Interface {kind:'port-channel'}) RETURN count(m) AS c")[0]["c"] == \
        sum(1 for r in g.rels.values() if r["type"] == "MEMBER_OF")
    # no red device directly on a black one
    assert q(empty, "MATCH (d:Device {security_domain:'red'})-[:CONNECTED_TO]-(x:Device {security_domain:'black'}) RETURN d.name") == []
    # shortest path uses the links
    names = [r["n"] for r in q(empty, "MATCH (d:Device)-[:CONNECTED_TO]-() WHERE d.name IS NOT NULL RETURN DISTINCT d.name AS n ORDER BY n LIMIT 2")]
    assert len(names) == 2


# ----------------------------------------------------------------------------------- command line
def test_cli_convert_and_push(empty, tmp_path, capsys, monkeypatch):
    out = str(tmp_path / "out")
    assert cli(["convert", EXAMPLES[0], "-o", out, "--neo4j-uri", URI, "--neo4j-user", USER, "--neo4j-password", PW]) == 0
    assert "Pushed to" in capsys.readouterr().out
    first = dump(empty)
    assert len(first[0]) > 10
    _wipe(empty)
    monkeypatch.setenv("NEO4J_PASSWORD", PW)                # password from the environment
    assert cli(["push", out, "--uri", URI, "--user", USER]) == 0
    second = dump(empty)
    assert first[0] == second[0] and sorted(map(repr, first[1])) == sorted(map(repr, second[1]))
    saved = json.load(open(os.path.join(out, "graph.json"), encoding="utf-8"))
    assert len(second[0]) == len(saved["nodes"]) and len(second[1]) == len(saved["rels"])


def test_cli_push_reports_connection_problems_in_one_line(db, tmp_path, monkeypatch):
    out = str(tmp_path / "out")
    assert cli(["convert", EXAMPLES[0], "-o", out]) == 0
    monkeypatch.delenv("NEO4J_PASSWORD", raising=False)
    for args, word in ((["--uri", "bolt://127.0.0.1:1", "--password", "x"], "cannot be reached"),
                       (["--uri", "nonsense", "--password", "x"], "cannot use"),
                       (["--uri", URI, "--user", USER, "--password", PW, "--database", "no-such-db"], "rejected the import"),
                       (["--uri", URI, "--user", USER, "--password", PW + "-wrong"], "refused the login")):
        with pytest.raises(SystemExit) as e:
            cli(["push", out] + args)
        assert word in str(e.value) and "Traceback" not in str(e.value), (args, e.value)


# ----------------------------------------------------------------------------------- real files
def _real_files():
    pats = ("dave-howard_vsdx/**/*.vsd[xm]", "LibreOffice_libvisio/**/*.vsdx", "apache_poi/**/*.vsd[xm]", "pondzod/**/*.vsdx",
            "real_network/**/*.vsd[xm]")
    return [f for p in pats for f in sorted(glob.glob(os.path.join(CORPUS, p), recursive=True)) if "clusterfuzz" not in f]


@pytest.mark.skipif(not os.path.isdir(CORPUS), reason="run tests/fetch_corpus.sh to enable")
def test_real_visio_files_load_into_neo4j(empty, cfg):
    files = _real_files()
    assert len(files) >= 40
    res = run(files, cfg)                                   # all files merged, as in a real run
    assert not res.errors
    push(res.graph)
    assert_in_db(empty, res.graph)
    push(res.graph)
    assert_in_db(empty, res.graph)
