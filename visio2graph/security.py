"""Crypto gateways: devices that separate a protected ("red") side from an open ("black") side.

Per link end at such a device the side is decided from, in this order: a word written at that end or on the
link, the colour of the line, what is at the other end (WAN / cloud / an area or network that is named red or
black / another crypto gateway), and finally by elimination (the box has `black_ports` black and `red_ports`
red interfaces). Afterwards every device gets the domain it lives in: everything reachable from a red interface
without passing a crypto gateway is red, likewise black. All words, colours and counts are configuration."""
from __future__ import annotations
import collections
import re
from .readers.common import color_name


def _cfg(cfg):
    cc = cfg.get("crypto") or {}
    return cc if cc.get("types") else None


def _side_of_text(text, rx):
    hits = [side for side, r in rx.items() if text and r.search(text)]
    return hits[0] if len(hits) == 1 else None


def crypto_sides(units, cfg):
    cc = _cfg(cfg)
    if not cc:
        return
    types = set(cc["types"])
    sides = cc.get("sides") or {}
    rx = {side: re.compile(spec["words"], re.I) for side, spec in sides.items() if spec.get("words")}
    cols = {side: set(spec.get("colors") or []) for side, spec in sides.items()}
    black_types = set(cc.get("black_types") or [])
    lrx = {int(k): re.compile(v, re.I) for k, v in (cc.get("layer") or {}).items()}
    by_dev = collections.defaultdict(list)
    for u in units:
        if u.role == "node" and u.type in types:
            txt = f"{u.text} {u.s.master}"
            layer = [k for k, r in lrx.items() if r.search(txt)]
            if len(layer) == 1:
                u.ex.fields.setdefault("crypto_layer", layer[0])
        if u.role != "edge":
            continue
        for e, info in u.ends.items():
            t = info["unit"]
            if t is not None and t.role == "node" and t.type in types:
                by_dev[t.key].append((u, e, t))

    def area_side(o):
        z, seen = o if o.role == "container" else o.zone, 0
        while z is not None and seen < 8:
            s = _side_of_text(f"{z.name} {z.text}", rx)
            if s:
                return s
            z, seen = z.zone, seen + 1
        return None

    for links in by_dev.values():
        dev = links[0][2]
        for u, e, _ in links:
            info = u.ends[e]
            other = u.ends["b" if e == "a" else "a"]
            o = other["unit"]
            ex = info["ex"]
            side = by = None
            # 1. written at this end: "eth0 black", "rot", "PT" ...
            s = _side_of_text(" ".join(ex.get("sides") + ex.residual + ex.get("nameifs") + ex.get("interfaces")), rx)
            if s:
                side, by = s, "word"
            # 2. written on the link as a whole (not if it joins two crypto gateways: then it says nothing per end)
            if not side:
                s = _side_of_text(" ".join(u.ex.get("sides") + [u.text or ""] + u.ex.residual), rx)
                if s:
                    side, by = s, "word"
            # 3. colour of the line
            if not side:
                cn = color_name(u.s.line_color) if u.s.line_color else ""
                for sd, names in cols.items():
                    if cn and cn in names and sd != "black":        # black is the default colour: no evidence on its own
                        side, by = sd, "colour"
            # 4. what is at the other end
            if not side and o is not None:
                if o.role == "node" and o.type in types:
                    side, by = "black", "peer"                       # crypto gateways meet on the open side
                elif o.role == "node" and o.type in black_types:
                    side, by = "black", "peer"
                else:
                    s = area_side(o) or (_side_of_text(o.name or "", rx) if o.role in ("node", "bus", "container") else None)
                    if s:
                        side, by = s, "area"
            info["side"], info["side_by"] = side, by
        # colour coding in use (some line of this box is drawn in a "red" colour): dark lines are the black side
        if any(u.ends[e].get("side_by") == "colour" for u, e, _ in links):
            for u, e, _ in links:
                info = u.ends[e]
                cn = color_name(u.s.line_color) if u.s.line_color else "black"
                if not info["side"] and cn in cols.get("black", ()):
                    info["side"], info["side_by"] = "black", "colour"
        # elimination: one black interface, the rest red
        nb, nr = cc.get("black_ports", 1), cc.get("red_ports", 3)
        open_ = [(u, e) for u, e, _ in links if not u.ends[e]["side"]]
        have = collections.Counter(u.ends[e]["side"] for u, e, _ in links if u.ends[e]["side"])
        if open_ and have["black"] >= nb:
            for u, e in open_:
                u.ends[e]["side"], u.ends[e]["side_by"] = "red", "elimination"
        elif open_ and have["red"] >= 1 and len(open_) <= nb - have["black"] and len(links) >= 2:
            for u, e in open_:
                u.ends[e]["side"], u.ends[e]["side_by"] = "black", "elimination"
        have = collections.Counter(u.ends[e]["side"] for u, e, _ in links if u.ends[e]["side"])
        left = sum(1 for u, e, _ in links if not u.ends[e]["side"])
        nm = dev.display()
        if have["black"] > nb:
            dev.flag("crypto-sides", f"'{nm}' has {have['black']} links on its black side (expected {nb})")
        if have["red"] > nr:
            dev.flag("crypto-sides", f"'{nm}' has {have['red']} links on its red side (expected at most {nr})")
        if left:
            dev.flag("crypto-sides", f"'{nm}': cannot tell red from black for {left} of its {len(links)} links "
                     f"(write red / black at the link end, colour the line, or see config: crypto.sides)", "info")


def security_domains(g, cfg):
    """Device.security_domain = red | black | mixed (reachable from both kinds of interface), crypto gateways = boundary."""
    cc = _cfg(cfg)
    if not cc or not cc.get("propagate_domains", True):
        return
    types = set(cc["types"])
    crypto = {n["uid"] for n in g.nodes.values() if n["label"] == "Device" and n["props"].get("type") in types}
    if not crypto:
        return
    adj = collections.defaultdict(list)
    for r in g.rels.values():
        if r["type"] == "CONNECTED_TO":
            adj[r["a"]].append((r["b"], r, "a"))
            adj[r["b"]].append((r["a"], r, "b"))
    dom = collections.defaultdict(set)
    src = collections.defaultdict(set)
    for c in crypto:
        g.nodes[c]["props"]["security_domain"] = "boundary"
        counts = collections.Counter()
        for other, r, me in adj[c]:
            side = r["props"].get(f"{me}_side")
            counts[side] += 1
            if not side or other in crypto:
                continue
            seen, todo = {other}, [other]
            while todo:
                n = todo.pop()
                if g.nodes[n]["label"] not in ("Device", "Segment", "Zone"):
                    continue
                dom[n].add(side)
                src[n].add((g.nodes[c]["props"].get("name") or c, side))
                for m, _, _ in adj[n]:
                    if m not in seen and m not in crypto:
                        seen.add(m)
                        todo.append(m)
        g.nodes[c]["props"]["black_links"], g.nodes[c]["props"]["red_links"] = counts.get("black", 0), counts.get("red", 0)
    for n, sides in dom.items():
        node = g.nodes[n]
        node["props"]["security_domain"] = next(iter(sides)) if len(sides) == 1 else "mixed"
        if len(sides) > 1 and node["label"] == "Device":
            via = ", ".join(f"{s} side of {c}" for c, s in sorted(src[n]))
            g.review.append({"key": (node["props"].get("sources") or [""])[0], "kind": "mixed-domain", "severity": "warn",
                             "message": f"'{node['props'].get('name') or n}' is reachable from the {via} without passing a crypto "
                                        f"gateway (a red network touching a black one, or nested protection levels)"})
    for r in g.rels.values():           # a link inside one domain carries it too
        if r["type"] == "CONNECTED_TO":
            da, db = g.nodes[r["a"]]["props"].get("security_domain"), g.nodes[r["b"]]["props"].get("security_domain")
            d = {da, db} - {None, "boundary"}
            if len(d) == 1 and "mixed" not in d:
                side = None
                if da == "boundary":
                    side = r["props"].get("a_side")
                elif db == "boundary":
                    side = r["props"].get("b_side")
                r["props"]["security_domain"] = side or next(iter(d))
            elif da == db == "boundary":
                r["props"]["security_domain"] = "black"
    # areas that are named red / black must agree with what the wiring says. Only in files that show a crypto gateway:
    # the INSIDE of a firewall in another drawing is not a red network
    files = lambda n: {str(k).rsplit("#", 2)[0] for k in n["props"].get("sources") or []}
    here = set().union(*(files(g.nodes[c]) for c in crypto))
    rx = {side: re.compile(spec["words"], re.I) for side, spec in (cc.get("sides") or {}).items() if spec.get("words")}
    for r in g.rels.values():
        if r["type"] == "IN_ZONE":
            z, d = g.nodes[r["b"]], g.nodes[r["a"]]
            zs = _side_of_text(z["props"].get("name") or "", rx) if files(d) & here else None
            ds = d["props"].get("security_domain")
            if zs and not ds:
                d["props"]["security_domain"] = zs
            elif zs and ds in ("red", "black") and ds != zs:
                g.review.append({"key": (d["props"].get("sources") or [""])[0], "kind": "domain-mismatch", "severity": "warn",
                                 "message": f"'{d['props'].get('name')}' stands in the area '{z['props'].get('name')}' ({zs}) "
                                            f"but is wired to the {ds} side of a crypto gateway"})
