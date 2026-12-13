"""How the review page looks: what was found by looking at it, measured in a real browser on the example drawings."""
import asyncio
import glob
import os
import sys

import pytest

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from browser import CHROME                                      # noqa: E402
from make_examples import Page                                  # noqa: E402
import make_examples3 as mk                                     # noqa: E402
from vsdx_builder import write_vsdx                             # noqa: E402
from visio2graph.cli import main as cli                         # noqa: E402

pytestmark = pytest.mark.skipif(CHROME is None, reason="no Chrome/Chromium for the browser test")
LAB = "enterprise_lab.vsdx › Main Site"


def browse(path, steps, size=(1440, 900)):
    pw = pytest.importorskip("playwright.async_api")

    async def go():
        async with pw.async_playwright() as p:
            b = await p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
            pg = await b.new_page(viewport={"width": size[0], "height": size[1]})
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            await pg.goto("file://" + path)
            await pg.wait_for_selector("g.u")
            out = await steps(pg)
            await b.close()
            assert errs == []
            return out
    return asyncio.run(go())


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    out = str(tmp_path_factory.mktemp("page"))
    cli(["convert", os.path.join(ROOT, "examples", "diagrams"), "-o", out, "-c", os.path.join(ROOT, "examples", "demo.yaml")])
    return os.path.join(out, "report.html")


# every boxed port / address text of a link: the link, the text, its box, the line of its link and all other lines
TAGS = """() => { const H = pagesFlat()[cur].page.height, r = [];
  const lines = pagesFlat()[cur].page.units.filter(u => u.path && u.role === 'edge').map(u => ({u, P: u.path.map(p => [p[0] * K, (H - p[1]) * K])}));
  document.querySelectorAll('g.o').forEach(g => { const l = lines.find(x => x.u.key === g.dataset.key); if (!l) return;
    const b = g.querySelector('rect'), t = g.querySelector('text').textContent, f = k => +b.getAttribute(k);
    r.push({key: l.u.key, text: t, box: [f('x'), f('y'), f('x') + f('width'), f('y') + f('height')], path: l.P, tags: ['a', 'b'].map(e => endTag(l.u.ends[e]))}); });
  return {tags: r, lines: lines.map(l => ({key: l.u.key, path: l.P}))}; }"""


def touches(box, path):
    for (ax, ay), (bx, by) in zip(path, path[1:]):
        for i in range(101):
            x, y = ax + (bx - ax) * i / 100, ay + (by - ay) * i / 100
            if box[0] < x < box[2] and box[1] < y < box[3]:
                return True
    return False


def test_texts_of_links_stand_at_their_own_end_and_on_no_other_link(report):
    async def steps(pg):
        await pg.select_option("#page", label=LAB)
        return await pg.evaluate(TAGS)
    r = browse(report, steps)
    assert len(r["tags"]) > 25
    for t in r["tags"]:
        (x0, y0, x1, y1), own = t["box"], t["path"]
        foreign = [l["key"] for l in r["lines"] if l["key"].split("~")[0] != t["key"].split("~")[0] and touches(t["box"], l["path"])]
        assert touches(t["box"], own) or not foreign, (t["key"], t["text"], foreign)
        if t["text"] in t["tags"] and t["tags"][0] != t["tags"][1] and len(own) == 2:
            near, far = (own[0], own[1]) if t["text"] == t["tags"][0] else (own[1], own[0])
            d = lambda p: ((x0 + x1) / 2 - p[0]) ** 2 + ((y0 + y1) / 2 - p[1]) ** 2
            assert d(near) < d(far), (t["key"], t["text"])


def test_search_goes_through_all_pages(report):
    async def steps(pg):
        await pg.select_option("#page", label="branch_wan.vsdx › WAN design")
        await pg.fill("#q", "ASA-REMOTE")
        count = await pg.inner_text("#qn")
        await pg.press("#q", "Enter")
        page = await pg.evaluate("pagesFlat()[cur].page.name")
        await pg.fill("#q", "no such thing")
        return count, page, await pg.inner_text("#qn")
    count, page, none = browse(report, steps)
    assert any(c.isdigit() for c in count) and page in ("Main Site", "Remote Site") and none == "nothing found"


def test_zoom_buttons_legend_and_side_panel(report):
    async def steps(pg):
        view = lambda: pg.evaluate("view.w")
        out = {"w": [await view()]}
        for name in ("+", "−", "Fit"):
            await pg.locator("#zoom button", has_text=name).click()
            out["w"].append(await view())
        rect = lambda s: pg.evaluate(f"(() => {{ const r = document.querySelector('{s}').getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; }})()")
        out["svg"], out["legend"], out["side"] = await rect("#svg"), await rect("#legend"), await rect("#side")
        s = await rect("#split")
        await pg.mouse.move((s[0] + s[2]) / 2, 400)
        await pg.mouse.down()
        await pg.mouse.move((s[0] + s[2]) / 2 - 200, 400, steps=4)
        await pg.mouse.up()
        out["side2"] = await rect("#side")
        return out
    o = browse(report, steps)
    w = o["w"]
    assert w[1] < w[0] and w[2] > w[1] and abs(w[3] - w[0]) < 1
    assert o["legend"][1] >= o["svg"][3] - 1                                       # below the drawing, not on it
    assert 150 < (o["side2"][2] - o["side2"][0]) - (o["side"][2] - o["side"][0]) < 250


def test_unconnected_networks_do_not_overlap(report):
    async def steps(pg):
        await pg.click("#mode button[data-m=graph]")
        await pg.select_option("#gScope", "all")
        out = {}
        for lay in ("force", "hierarchical", "weighted"):
            await pg.select_option("#gLayout", lay)
            out[lay] = await pg.evaluate("""() => { const up = {}, f = x => up[x] === x ? x : f(up[x]); GM.nodes.forEach(n => up[n.uid] = n.uid);
              [...GM.edges, ...GM.vedges].forEach(e => { up[f(e.a)] = f(e.b); }); const b = {};
              GM.nodes.forEach(n => { const p = GP[n.uid], k = f(n.uid), r = b[k] ??= [1e9, 1e9, -1e9, -1e9]; r[0] = Math.min(r[0], p[0]); r[1] = Math.min(r[1], p[1]); r[2] = Math.max(r[2], p[0]); r[3] = Math.max(r[3], p[1]); });
              return Object.values(b); }""")
        return out
    for lay, boxes in browse(report, steps).items():
        assert len(boxes) >= 7, lay
        for i, a in enumerate(boxes):
            for b in boxes[:i]:
                assert a[0] > b[2] or b[0] > a[2] or a[1] > b[3] or b[1] > a[3], lay


def test_long_names_wrap_and_the_first_page_with_devices_is_shown(tmp_path):
    empty, p = Page(600, 300), Page(900, 400)
    a, b = (p.dev(mk.RTR, x, 200, text=t, size=(50, 50)) for x, t in ((300, "Virtual Network Gateway North"), (420, "Virtual Network Gateway South")))
    p.link(a, b)
    f = str(tmp_path / "a-very-long-file-name-for-a-drawing.vsdx")
    write_vsdx(f, mk.M, [{"name": n, "w": x.w, "h": x.h, "shapes": x.shapes, "connects": x.connects} for n, x in (("Cover", empty), ("Plan", p))])
    cli(["convert", f, "-o", str(tmp_path / "o")])

    async def steps(pg):
        box = "[...document.querySelectorAll('g.o text')].filter(t => t.textContent.startsWith('Virtual')).map(t => { const b = t.getBBox(); return [t.textContent, b.x, b.x + b.width]; })"
        return await pg.evaluate("$('page').selectedOptions[0].textContent"), await pg.evaluate(box)
    label, names = browse(str(tmp_path / "o" / "report.html"), steps)
    assert label.endswith("› Plan") and len(label) < 36
    names.sort(key=lambda n: n[1])
    assert [n[0] for n in names] == ["Virtual Network Gateway North", "Virtual Network Gateway South"] and names[0][2] < names[1][1]
