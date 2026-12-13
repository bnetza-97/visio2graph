"""The review page as an editor: corrections, rules made from a correction, settings, switching rules off -
through the same HTTP interface the page uses, and once through a real browser."""
import asyncio
import json
import os
import sys
import threading
import urllib.error
import urllib.request

import pytest

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

import make_examples3 as mk                                     # noqa: E402
from make_examples import Page                                  # noqa: E402
from vsdx_builder import Sh, write_vsdx                         # noqa: E402
from visio2graph import gui                                     # noqa: E402
from visio2graph.cli import main as cli                         # noqa: E402
from visio2graph.config import load_config                      # noqa: E402
from visio2graph.review import ReviewApp, make_server           # noqa: E402

CHROME = next((p for p in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser") if os.path.exists(p)), None)
MASTERS = mk.M + [(20, "Acme Viper-208", [Sh(5, 0.3, 0.3, 0.6, 0.6)])]
ACME = 20


def drawing(path):
    """Three devices from a stencil nobody knows, green dashed lines, a short address in blue, one line that ends in nothing."""
    p, q = Page(1000, 600), Page(600, 300)
    core = p.dev(mk.CORE, 500, 120, text="core", size=(320, 60))
    v = [p.dev(ACME, 200 + 300 * i, 380, text=f"node{i + 1}", size=(60, 60)) for i in range(3)]
    for x in v:
        p.link(core, x, color="#00b050", pattern=2)
    r = p.dev(mk.RTR, 880, 120, text="rtr-9", size=(60, 60))
    p.link(core, r)
    p.text(200, 440, ".9", color="#0070c0", w=30)
    p.line([(800, 380), (860, 300)])                             # node3 ... towards nothing
    q.dev(mk.RTR, 300, 150, text="rtr-9", size=(60, 60))
    write_vsdx(path, MASTERS, [{"name": n, "w": x.w, "h": x.h, "shapes": x.shapes, "connects": x.connects} for n, x in (("Net", p), ("Other", q))])
    return path


class Client:
    def __init__(self, tmp):
        self.out = os.path.join(tmp, "out")
        self.file = drawing(os.path.join(tmp, "plant.vsdx"))
        self.app = ReviewApp([self.file], [], self.out)
        self.srv = make_server(self.app, port=0)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def post(self, path, body, token=True, host=None):
        h = {"content-type": "application/json"}
        if token:
            h["X-V2G-Token"] = self.app.token
        if host:
            h["Host"] = host
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers=h)
        try:
            return 200, json.load(urllib.request.urlopen(req))
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def ok(self, path, body):
        code, out = self.post(path, body)
        assert code == 200, out
        return out

    def saved(self):
        return gui.load_review_config(os.path.join(self.out, "review_config.yaml"))


@pytest.fixture()
def c(tmp_path):
    cl = Client(str(tmp_path))
    yield cl
    cl.srv.shutdown()


def kinds(state):
    return {n["props"].get("name"): n["props"]["type"] for n in state["graph"]["nodes"] if n["label"] == "Device"}


def unit(state, text):
    return next(u for d in state["docs"] for p in d["pages"] for u in p["units"] if u["text"].split("\n")[0] == text)


def test_a_correction_becomes_a_rule_for_all_similar_shapes(c):
    st = c.app.state
    assert kinds(st)["node1"] == kinds(st)["node2"] == kinds(st)["node3"] == "unknown"
    u = unit(st, "node1")
    assert u["master"] == "Acme Viper-208" and u["f"]["kind"] == "Shape"            # the page gets what a rule can test
    when = {"role": "node", "master": r"^Acme Viper\-208([. ]\d+)?$"}
    pv = c.ok("/api/preview", {"section": "type", "when": when, "set": {"type": "switch"}})
    assert (pv["count"], pv["change"], pv["pages"]) == (3, 3, 1) and u["key"] in pv["keys"]
    st = c.ok("/api/rule", {"action": "add", "section": "type", "rule": {"name": "my switch!", "when": when, "set": {"type": "switch"}}})
    assert [kinds(st)[f"node{i}"] for i in (1, 2, 3)] == ["switch"] * 3
    mine = [r for r in st["gui"]["rules"] if r["mine"]]
    assert [(r["section"], r["name"], r["hits"], r["enabled"]) for r in mine] == [("type", "my-switch", 3, True)]
    assert c.saved() == {"type_rules_prepend": [{"name": "my-switch", "when": when, "set": {"type": "switch"}}]}
    assert not [r for r in st["review"] if r["kind"] == "unknown-type"]
    # the saved file is an ordinary config: the command line uses it by itself, or not if told so
    assert cli(["convert", c.file, "-o", c.out]) == 0
    g = json.load(open(os.path.join(c.out, "graph.json")))
    assert {n["props"]["type"] for n in g["nodes"] if str(n["props"].get("name", "")).startswith("node")} == {"switch"}
    other = os.path.join(os.path.dirname(c.out), "plain")
    assert cli(["convert", c.file, "-o", other, "-c", os.path.join(c.out, "review_config.yaml")]) == 0
    assert {n["props"]["type"] for n in json.load(open(os.path.join(other, "graph.json")))["nodes"] if str(n["props"].get("name", "")).startswith("node")} == {"switch"}
    assert cli(["convert", c.file, "-o", c.out, "--no-saved-rules"]) == 0
    g = json.load(open(os.path.join(c.out, "graph.json")))
    assert {n["props"]["type"] for n in g["nodes"] if str(n["props"].get("name", "")).startswith("node")} == {"unknown"}
    # a second rule with the same name gets its own; deleting brings the old state back
    st = c.ok("/api/rule", {"action": "add", "section": "type", "rule": {"name": "my switch", "when": {"role": "node", "text": "^node3"}, "set": {"type": "iot"}}})
    assert kinds(st)["node3"] == "iot" and [r["name"] for r in st["gui"]["rules"] if r["mine"]] == ["my-switch-2", "my-switch"]
    st = c.ok("/api/rule", {"action": "remove", "name": "my-switch-2"})
    st = c.ok("/api/rule", {"action": "remove", "name": "my-switch"})
    assert kinds(st)["node1"] == "unknown" and c.saved() == {}


def test_rules_for_roles_and_for_lines(c):
    st = c.ok("/api/rule", {"action": "add", "section": "link", "rule": {"name": "green", "when": {"line_color": "^#00b050$"}, "set": {"type": "fibre", "medium": "fibre"}}})
    green = [r["props"] for r in st["graph"]["rels"] if r["type"] == "CONNECTED_TO" and r["props"].get("line_color") == "#00b050"]
    assert len(green) == 3 and all(p["type"] == "fibre" and p["medium"] == "fibre" for p in green)
    assert c.ok("/api/preview", {"section": "link", "when": {"line_pattern": 2}, "set": {"type": "planned"}})["count"] == 3
    st = c.ok("/api/rule", {"action": "add", "section": "role", "rule": {"name": "no acme", "when": {"master": "acme"}, "set": {"role": "ignore"}}})
    assert not [n for n in kinds(st) if str(n).startswith("node")]
    st = c.ok("/api/rule", {"action": "toggle", "name": "no-acme", "enabled": False})          # switched off, not deleted
    assert "node1" in kinds(st) and not next(r for r in st["gui"]["rules"] if r["name"] == "no-acme")["enabled"]
    assert c.saved()["disable_rules"] == ["no-acme"]
    # a built-in rule can be switched off too: the next rule in line decides
    assert kinds(st)["rtr-9"] == "router" and next(r for r in st["gui"]["rules"] if r["name"] == "rtr")["hits"] == 2
    st = c.ok("/api/rule", {"action": "toggle", "name": "rtr", "enabled": False})
    st = c.ok("/api/rule", {"action": "toggle", "name": "rtr-name", "enabled": False})
    assert kinds(st)["rtr-9"] == "unknown" and sorted(c.saved()["disable_rules"]) == ["no-acme", "rtr", "rtr-name"]
    st = c.ok("/api/rule", {"action": "toggle", "name": "rtr", "enabled": True})
    assert kinds(st)["rtr-9"] == "router"


def test_settings_are_typed_checked_and_resettable(c):
    st = c.app.state
    s = {x["path"]: x for x in st["gui"]["settings"]}
    assert s["merge.scope"]["value"] == "global" and not s["merge.scope"]["mine"] and "page" in s["merge.scope"]["options"]
    assert st["stats"]["Device"] == 5                                      # rtr-9 is drawn on both pages: one device
    st = c.ok("/api/config", {"set": {"merge.scope": "page", "edges.snap_tolerance_rel": "0.5", "references.case_sensitive": "false"}})
    assert st["stats"]["Device"] == 6
    s = {x["path"]: x for x in st["gui"]["settings"]}
    assert s["merge.scope"]["mine"] and s["edges.snap_tolerance_rel"]["value"] == 0.5 and s["references.case_sensitive"]["value"] is False
    assert c.saved() == {"merge": {"scope": "page"}, "edges": {"snap_tolerance_rel": 0.5}, "references": {"case_sensitive": False}}
    for bad in ({"merge.scope": "everywhere"}, {"edges.snap_tolerance_rel": 99}, {"edges.snap_tolerance_rel": "nan"}, {"llm.command": "rm -rf /"},
                {"crypto.black_ports": "many"}, {}):
        code, msg = c.post("/api/config", {"set": bad})
        assert code == 400, bad
    assert c.saved()["merge"] == {"scope": "page"}                         # nothing of that was saved
    st = c.ok("/api/config", {"set": {"merge.scope": None, "edges.snap_tolerance_rel": None, "references.case_sensitive": None}})
    assert st["stats"]["Device"] == 5 and c.saved() == {}


def test_the_saved_file_can_be_edited_as_text_but_never_broken(c):
    good = "merge:\n  scope: file\ntype_rules_prepend:\n  - {name: acme, when: {role: node, master: acme}, set: {type: switch}}\n"
    st = c.ok("/api/yaml", {"text": good})
    assert kinds(st)["node2"] == "switch" and "scope: file" in st["gui"]["yaml"]
    before = c.saved()
    for bad in ("merge: [unclosed", "- just\n- a list", "type_rules_prepend:\n  - {name: x, when: {master: '([a'}, set: {type: y}}",
                "type_rules_prepend:\n  - nonsense", "role_rules_prepend: {a: 1}", "extractors: [{name: x}]"):
        code, msg = c.post("/api/yaml", {"text": bad})
        assert code in (400, 500) and c.saved() == before, bad
        assert kinds(c.app.state)["node2"] == "switch"                     # and the page still works with the old state
    assert c.ok("/api/yaml", {"text": ""})["stats"]["Device"] == 5 and c.saved() == {}


def test_single_corrections_ends_network_accept(c):
    st = c.app.state
    dang = [r for r in st["review"] if r["kind"] == "dangling-link"]
    assert len(dang) == 1
    line = dang[0]["key"]
    st = c.ok("/api/override", {"key": line, "patch": {"connect": {"b": unit(st, "rtr-9")["key"]}}})        # the open end is plugged by hand
    assert not [r for r in st["review"] if r["kind"] == "dangling-link"]
    assert [r for r in st["graph"]["rels"] if r["type"] == "CONNECTED_TO" and r["props"]["source"] == line and r["props"]["how_b"] == "override"]
    n1 = unit(st, "node1")["key"]
    assert [r["kind"] for r in st["review"] if r["key"] == n1 and r["kind"] == "unresolved-ip"] == ["unresolved-ip"]
    st = c.ok("/api/override", {"key": n1, "patch": {"network": "10.44.0.0/24", "type": "switch"}})
    ip = [n["props"] for n in st["graph"]["nodes"] if n["label"] == "IPAddress"]
    assert [(i["address"], i["derived_by"], i["network"]) for i in ip] == [("10.44.0.9", "chosen", "10.44.0.0/24")]
    code, _ = c.post("/api/override", {"key": n1, "patch": "nonsense"})
    assert code == 400
    left = [r for r in st["review"] if r["key"]]
    st = c.ok("/api/override", {"patches": {r["key"]: {"ok": True} for r in left}})                        # several at once
    assert st["accepted"] == len(left) and not [r for r in st["review"] if r["key"]]
    st = c.ok("/api/override", {"patches": {r["key"]: {"ok": None} for r in left}})
    assert st["accepted"] == 0 and len([r for r in st["review"] if r["key"]]) == len(left)
    assert json.load(open(os.path.join(c.out, "overrides.json")))[n1] == {"network": "10.44.0.0/24", "type": "switch"}


def test_colour_key_from_the_page(c):
    st = c.ok("/api/colorkey", {"entry": {"color": "#0070C0", "on": "text", "set": {"vlan": 30, "cidr": "10.30.0.0/24"}}})
    ip = [n["props"] for n in st["graph"]["nodes"] if n["label"] == "IPAddress"]
    assert [(i["address"], i["vlan"], i["derived_by"]) for i in ip] == [("10.30.0.9", 30, "colour")]
    assert st["gui"]["color_keys"] == [{"color": "#0070c0", "on": "text", "set": {"vlan": 30, "cidr": "10.30.0.0/24"}}]
    for bad in ({"color": "blue", "on": "text", "set": {"vlan": 1}}, {"color": "#0070c0", "on": "fill", "set": {"vlan": 1}}, {"color": "#0070c0", "on": "text", "set": {}}):
        assert c.post("/api/colorkey", {"entry": bad})[0] == 400
    st = c.ok("/api/colorkey", {"index": 0})
    assert not [n for n in st["graph"]["nodes"] if n["label"] == "IPAddress"] and c.saved() == {}


def test_only_the_page_itself_may_change_things(c):
    assert c.post("/api/rerun", {}, token=False)[0] == 403
    assert c.post("/api/config", {"set": {"merge.scope": "page"}}, token=False)[0] == 403
    assert c.post("/api/rerun", {}, host="evil.example:80")[0] == 403                      # reached under a foreign name
    assert c.post("/api/rerun", {})[0] == 200 and c.post("/api/nothing", {})[0] == 404
    req = urllib.request.Request(c.base + "/api/override", data=b"not json", headers={"X-V2G-Token": c.app.token})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 400
    assert c.app.token in urllib.request.urlopen(c.base + "/").read().decode()
    assert urllib.request.urlopen(c.base + "/api/review_config.yaml").read().decode().startswith("# Written by the visio2graph review page")


def test_pages_can_be_skipped_and_rules_limited_to_a_page(c, tmp_path):
    st = c.ok("/api/config", {"set": {"pages.exclude": "^Other$"}})
    assert [p["name"] for d in st["docs"] for p in d["pages"]] == ["Net"]
    assert c.post("/api/config", {"set": {"pages.exclude": "([broken"}})[0] == 400
    st = c.ok("/api/config", {"set": {"pages.exclude": None}})
    assert [p["name"] for d in st["docs"] for p in d["pages"]] == ["Net", "Other"]
    # rtr-9 is drawn on both pages; a rule limited to one page touches only that shape
    when = {"role": "node", "text": "^rtr", "file": "^plant\\.vsdx$", "page": "^Other$"}
    assert c.ok("/api/preview", {"section": "type", "when": when, "set": {"type": "firewall"}})["count"] == 1
    assert c.ok("/api/preview", {"section": "type", "when": {"role": "node", "text": "^rtr"}, "set": {"type": "firewall"}})["count"] == 2
    # a misspelt section in a config file is not ignored silently
    bad = tmp_path / "typo.yaml"
    bad.write_text("refernces:\n  multi: star\n", encoding="utf-8")
    with pytest.raises(ValueError) as e:
        load_config(str(bad))
    assert "unknown section 'refernces'" in str(e.value) and "did you mean 'references'" in str(e.value)
    assert c.post("/api/yaml", {"text": "refernces: {multi: star}"})[0] == 400
    with pytest.raises(SystemExit) as e:
        cli(["convert", c.file, "-o", str(tmp_path / "o2"), "-c", str(bad)])
    assert "Cannot read the configuration" in str(e.value)


def test_settings_schema_matches_the_config():
    cfg = load_config()
    for group, path, label, kind, opt, help_ in gui.SETTINGS:
        val = gui.get_path(cfg, path, None)
        assert val is not None, path                                       # every offered setting exists in the defaults
        assert gui.coerce(path, val) == (val if val != "" else None), path  # ... and its default is a legal value
    d = {}
    gui.set_path(d, "a.b.c", 1)
    gui.set_path(d, "a.b.d", 2)
    gui.set_path(d, "a.b.c", None)
    assert d == {"a": {"b": {"d": 2}}}
    gui.set_path(d, "a.b.d", None)
    assert d == {}


@pytest.mark.skipif(CHROME is None, reason="no Chrome/Chromium for the browser test")
def test_the_page_itself_in_a_browser(c):
    pw = pytest.importorskip("playwright.async_api")

    async def go():
        async with pw.async_playwright() as p:
            b = await p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
            pg = await b.new_page(viewport={"width": 1400, "height": 900})
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            await pg.goto(c.base + "/")
            await pg.wait_for_selector("g.u")
            key = await pg.evaluate("pagesFlat()[0].page.units.find(u => u.text === 'node2').key")
            await pg.evaluate(f"gotoUnit('{key}')")
            await pg.wait_for_selector("#mk")
            await pg.click("#mk summary")
            out = {"options": await pg.locator("#mkWhen option").all_inner_texts()}
            await pg.fill("#mkType", "switch")
            await pg.click("#mkPreview")
            await pg.wait_for_function("document.getElementById('mkInfo').textContent.length > 0")
            out["info"], out["hl"] = await pg.inner_text("#mkInfo"), await pg.locator("g.u.hl").count()
            await pg.click("#mkSave")
            await pg.wait_for_function("S.gui.rules.some(r => r.mine)")
            out["kinds"] = await pg.evaluate("S.graph.nodes.filter(n => n.label === 'Device').map(n => n.props.type).sort()")
            out["rules"] = await pg.inner_text("#p-rules")
            await pg.click('details[data-k="g-Devices"] summary')
            await pg.select_option('select[data-p="merge.scope"]', "page")
            await pg.wait_for_function("S.stats.Device === 6")
            await pg.click('button[data-reset="merge.scope"]')
            await pg.wait_for_function("S.stats.Device === 5")
            await pg.click('details[data-k="work"] summary')
            await pg.locator('details[data-k="work"] button[data-show^="type|my-switch"]').click()
            out["chip"] = await pg.inner_text("#hlchip")
            await pg.click("#hlchip")
            await pg.click(".tabs button[data-t=rev]")
            out["review"] = await pg.inner_text("#p-rev")
            await b.close()
            return out, errs

    out, errs = asyncio.run(go())
    assert errs == []
    assert out["options"][0] == "use the stencil “Acme Viper-208”" and any("text matching" in o for o in out["options"])
    assert out["info"] == "3 shapes on 1 page, 3 would change" and out["hl"] == 3
    assert out["kinds"] == ["router", "switch", "switch", "switch", "switch"]
    assert "Your rules 1" in out["rules"] and "kind switch" in out["rules"] and "3×" in out["rules"]
    assert "decided by" in out["chip"] and "(3)" in out["chip"]
    assert "dangling-link" in out["review"] and "end a / end b" in out["review"] and "accept as it is" in out["review"]
