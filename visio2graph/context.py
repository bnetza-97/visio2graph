"""What a drawing says once and means everywhere: the address plan in a notes box, the VLAN table,
the colour key - and their use for completing short addresses and enriching links."""
from __future__ import annotations
import ipaddress
import re
from .extract import partial_fits, resolve_partial, most_specific, interface_kind
from .readers.common import color_name
from .rules import first_match, _rx


def meaningful(color):
    return bool(color) and color_name(color) not in ("black", "white", "grey", "")


class Context:
    def __init__(self):
        self.vlan_nets = {}     # vlan id -> [cidr]
        self.vlan_names = {}    # vlan id -> name
        self.note_nets = []     # networks declared in notes / title / legend / loose text
        self.net_notes = {}     # network -> words written with it (scope hints)
        self.member_prefix = {} # address pool -> prefix length of the subnets cut from it
        self.all_nets = []      # every network written anywhere on the page
        self.color_keys = {}    # (what, colour) -> {"cidrs", "vlans", "name", "source"}
        self.sources = []       # human-readable trace for the review UI

    def key(self, what, color):
        if not color:
            return None
        k = self.color_keys.get((what, color))
        if k is None:           # same colour family, if that is unambiguous
            fam = [v for (w, c), v in self.color_keys.items() if w == what and color_name(c) == color_name(color)]
            k = fam[0] if len(fam) == 1 else None
        return k

    def absorb(self, other):
        """Document-wide fallback: what other pages declare."""
        for v, nets in other.vlan_nets.items():
            cur = self.vlan_nets.setdefault(v, [])
            cur += [n for n in nets if n not in cur]
        for v, n in other.vlan_names.items():
            self.vlan_names.setdefault(v, n)
        self.note_nets += [n for n in other.note_nets if n not in self.note_nets]
        for k, v in other.net_notes.items():
            self.net_notes.setdefault(k, v)
        for k, v in other.member_prefix.items():
            self.member_prefix.setdefault(k, v)
        for k, v in other.color_keys.items():
            self.color_keys.setdefault(k, v)

    def to_dict(self):
        return {"vlan_nets": {str(k): v for k, v in sorted(self.vlan_nets.items())},
                "vlan_names": {str(k): v for k, v in sorted(self.vlan_names.items())},
                "note_nets": self.note_nets, "member_prefix": self.member_prefix,
                "color_keys": [{"on": w, "color": c, **{k: v for k, v in d.items() if v}} for (w, c), d in self.color_keys.items()],
                "sources": self.sources}


def _noteish(u):
    return u.role in ("ignore", "note") or (u.role == "label" and (u.target is None or u.target.get("kind") == "container"))


def build_context(units, cfg):
    ctx = Context()
    for ck in cfg.get("color_keys") or []:           # explicit keys from the config
        s = ck.get("set", {})
        ctx.color_keys[(ck.get("on", "text"), str(ck["color"]).lower())] = {
            "cidrs": [s["cidr"]] if s.get("cidr") else list(s.get("cidrs", [])),
            "vlans": [s["vlan"]] if s.get("vlan") is not None else list(s.get("vlans", [])),
            "name": s.get("name") or s.get("tag") or "", "source": "config", "type": s.get("type")}
    seen = set()
    for u in units:
        ex = u.ex
        for vn in ex.vlan_nets:
            cur = ctx.vlan_nets.setdefault(vn["vlan"], [])
            if vn["cidr"] not in cur:
                cur.append(vn["cidr"])
                ctx.sources.append({"what": "vlan", "vlan": vn["vlan"], "cidr": vn["cidr"], "name": vn["name"], "key": u.key})
            if vn["name"]:
                ctx.vlan_names.setdefault(vn["vlan"], vn["name"])
        # a box / link titled "VLAN 20" that also carries exactly one subnet
        if u.role in ("container", "edge") and len(ex.get("vlans")) == 1 and len(ex.get("cidrs")) == 1 \
                and not any(a.get("network") == ex.get("cidrs")[0] for a in ex.addrs):
            v, c = ex.get("vlans")[0], ex.get("cidrs")[0]
            if c not in ctx.vlan_nets.setdefault(v, []):
                ctx.vlan_nets[v].append(c)
                ctx.sources.append({"what": "vlan", "vlan": v, "cidr": c, "name": u.name, "key": u.key})
            if u.role == "container" and u.name and not _rx(r"^vlan\s*\d+$").search(u.name):
                ctx.vlan_names.setdefault(v, _rx(r"\bvlan\s*\d+\b").sub("", u.name).strip(" -:") or u.name)
        if u.role in ("node", "bus", "container", "edge", "label", "ignore", "note"):
            for c in ex.get("cidrs"):
                if c not in ctx.all_nets:
                    ctx.all_nets.append(c)
        if _noteish(u) and id(ex) not in seen:
            seen.add(id(ex))
            own_host_nets = {a.get("network") for a in ex.addrs}
            for c in ex.get("cidrs"):
                if c not in ctx.note_nets and c not in own_host_nets:
                    ctx.note_nets.append(c)
                    ctx.net_notes[c] = ex.net_notes.get(c, "")
                    if c in ex.member_prefix:
                        ctx.member_prefix[c] = ex.member_prefix[c]
                    ctx.sources.append({"what": "note", "cidr": c, "key": u.key})
        # coloured text that names a network or VLAN defines what that colour means
        if (_noteish(u) or u.role == "container") and cfg["context"].get("learn_color_keys", True):
            for color, d in ex.line_colors.items():
                if meaningful(color) and (d["cidrs"] or d["vlans"]) and ("text", color) not in ctx.color_keys:
                    ctx.color_keys[("text", color)] = {"cidrs": list(d["cidrs"]), "vlans": list(d["vlans"]),
                                                       "name": d.get("text", ""), "source": u.key}
                    ctx.sources.append({"what": "colour", "on": "text", "color": color, "cidrs": d["cidrs"],
                                        "vlans": d["vlans"], "key": u.key})
    # legend rows: a sample line next to a text explains that line colour / style
    if cfg["context"].get("learn_color_keys", True):
        legend = [u for u in units if u.role == "ignore" and u.rule.startswith("inside")]
        texts = [u for u in legend if not u.linear and u.text]
        for ln in (u for u in legend if u.linear and meaningful(u.s.line_color)):
            row = [t for t in texts if abs(t.c[1] - ln.c[1]) <= max(t.h, 0.15) and t.c[0] > ln.c[0]]
            if row and ("line", ln.s.line_color) not in ctx.color_keys:
                t = min(row, key=lambda t: t.c[0] - ln.c[0])
                ctx.color_keys[("line", ln.s.line_color)] = {
                    "cidrs": list(t.ex.get("cidrs")), "vlans": list(t.ex.get("vlans")),
                    "name": "; ".join(t.ex.residual) or t.text, "source": t.key}
                ctx.sources.append({"what": "colour", "on": "line", "color": ln.s.line_color,
                                    "name": "; ".join(t.ex.residual) or t.text, "key": t.key})
    # a text colour that some text links to a VLAN also covers that VLAN's subnet
    for (what, color), d in ctx.color_keys.items():
        if not d["cidrs"] and len(d["vlans"]) == 1 and ctx.vlan_nets.get(d["vlans"][0]):
            d["cidrs"] = list(ctx.vlan_nets[d["vlans"][0]])
    return ctx


def _zone_chain(u):
    out, z, seen = [], u.zone, set()
    while z is not None and z.key not in seen:
        seen.add(z.key)
        out.append(z)
        z = z.zone
    return out


def _pick(partial, nets):
    """(ip, net) if exactly one sensible network, ('?', [candidates]) if several, (None, None) if none."""
    fits = {}
    for n in nets:
        q = partial_fits(partial, n)
        if q:
            ip, net = resolve_partial(partial, [n])
            if ip:
                fits[net] = (q, ip)
    if not fits:
        return None, None
    best_q = max(q for q, _ in fits.values())
    cands = {n: ip for n, (q, ip) in fits.items() if q == best_q}
    if len(set(cands.values())) == 1:            # nested networks giving the same address: take the most specific
        net = max(cands, key=lambda n: ipaddress.ip_network(n).prefixlen)
        return cands[net], net
    return "?", sorted(cands)


def _vlan_of_interface(name):
    if not name:
        return None
    k = interface_kind(name)
    m = _rx(r"(\d+)$").search(name)
    if k == "svi" and m:
        return int(m.group(1))
    m = _rx(r"\.(\d+)$").search(name)
    if k == "subinterface" and m:
        return int(m.group(1))       # dot1q sub-interface numbered after its VLAN (the usual convention)
    return None


def resolve_addresses(units, ctx, doc_ctx, cfg, overrides=None):
    """Complete short addresses and attach to every address what the drawing says about it."""
    borrowed = {}        # network declared on another page -> [flag function of the first user, count]
    incident = {}
    for e in units:
        if e.role == "edge":
            for info in e.ends.values():
                if info["unit"] is not None:
                    incident.setdefault(info["unit"].key, []).append(e)
    known = list(dict.fromkeys(ctx.all_nets + ctx.note_nets + [c for v in ctx.vlan_nets.values() for c in v]))

    zones_by_name = {}
    for z in units:
        if z.role == "container" and z.name:
            zones_by_name.setdefault(z.name.casefold(), z)
            zones_by_name.setdefault(z.name.split()[0].casefold(), z)
    link_rx = _rx(cfg["context"].get("link_words", "p2p|point.to.point|links?\\b|transfer|transit|interconnect|uplink|\\bwan\\b"))

    def vnets(v):
        return ctx.vlan_nets.get(v) or doc_ctx.vlan_nets.get(v) or []

    def levels(a, owner, edge):
        for holder in (edge, owner):            # a network chosen by hand in the review page wins over everything
            net = (overrides or {}).get(holder.key, {}).get("network") if holder is not None else None
            if net:
                try:
                    yield "chosen", [str(ipaddress.ip_network(str(net).strip(), strict=False))]
                except ValueError:
                    pass
        v = a.get("vlan") if a.get("vlan") is not None else _vlan_of_interface(a.get("interface"))
        if v is not None:
            yield "vlan", vnets(v)
        k = ctx.key("text", a.get("color")) or doc_ctx.key("text", a.get("color"))
        if k:
            yield "colour", k["cidrs"]
        if edge is not None:
            yield "link", edge.ex.get("cidrs") + getattr(edge, "peer_cidrs", [])
            k = ctx.key("line", edge.s.line_color) or doc_ctx.key("line", edge.s.line_color)
            if k:
                yield "link-colour", k["cidrs"]
        if a.get("label") and zones_by_name.get(str(a["label"]).casefold()):      # "dmz .1": the area called DMZ
            yield "area-name", zones_by_name[str(a["label"]).casefold()].ex.get("cidrs")
        if owner is not None:
            ov = owner.ex.get("vlans")
            if len(ov) == 1 and edge is None and (not a.get("interface") or interface_kind(a["interface"]) == "svi"):
                yield "vlan", vnets(ov[0])   # a caption that names one VLAN: its short addresses are in it
            host_nets = {x.get("network") for x in owner.ex.addrs}       # subnets of its OTHER addresses do not count
            own = [c for c in owner.ex.get("cidrs") if c not in host_nets]
            yield "own", own
            for z in _zone_chain(owner):
                yield "area", z.ex.get("cidrs")
                zv = z.ex.get("vlans")
                if len(zv) == 1:
                    yield "area-vlan", vnets(zv[0])
            if edge is None:
                yield "link", [c for e in incident.get(owner.key, []) for c in e.ex.get("cidrs")]
        # Declared address plan. Subnets that belong to a VLAN are only reachable through that VLAN
        # (above); a note such as "P2P links: 172.16.1.x" is meant for addresses on links.
        vbound = {c for nets in list(ctx.vlan_nets.values()) + list(doc_ctx.vlan_nets.values()) for c in nets}
        for name, pool, notes in (("note", ctx.note_nets, ctx.net_notes), ("document", doc_ctx.note_nets, doc_ctx.net_notes)):
            free = [n for n in pool if n not in vbound]
            scoped = [n for n in free if bool(link_rx.search(notes.get(n, ""))) == (edge is not None)]
            yield name, scoped
            yield name, free
            if name == "note":
                yield "page", [n for n in ctx.all_nets if n not in vbound]

    def finish(a, owner, edge, flag, default_if=None):
        rec = {k: a.get(k) for k in ("ip", "prefixlen", "network", "interface", "vlan", "label", "color", "virtual")}
        rec["interface"] = rec["interface"] or default_if
        rec["derived_from"] = rec["rule"] = None
        rec["vlan_explicit"] = a.get("vlan") is not None
        if a.get("partial") and not a.get("ip"):
            for rule, nets in levels(a, owner, edge):
                ip, net = _pick(a["partial"], list(dict.fromkeys(nets)))
                if ip == "?":
                    flag("ambiguous-address", f"'{a['partial']}' fits several networks here ({', '.join(net)}); "
                                              "say which with a VLAN, a colour key or an area box")
                    rec["candidates"] = net
                    break
                if ip:
                    rec.update(ip=ip, derived_from=net, rule=rule, network=net,
                               prefixlen=ipaddress.ip_network(net).prefixlen)
                    if rule == "document" and net not in ctx.note_nets and net not in ctx.all_nets:
                        borrowed.setdefault(net, [flag, 0])[1] += 1
                    break
            else:
                flag("unresolved-ip", f"cannot complete partial address '{a['partial']}': no subnet found for it")
            if not rec["ip"]:
                rec["partial"] = a["partial"]
                return rec
        # enrich: VLAN from the line, the port, the colour, or the subnet's VLAN
        if rec["vlan"] is None:
            rec["vlan"] = _vlan_of_interface(rec["interface"])
        k = ctx.key("text", a.get("color")) or doc_ctx.key("text", a.get("color"))
        if rec["vlan"] is None and k and len(k["vlans"]) == 1:
            rec["vlan"] = k["vlans"][0]
        if not rec["network"]:
            rec["network"] = most_specific(rec["ip"], known)
            if rec["network"]:
                rec["prefixlen"] = ipaddress.ip_network(rec["network"]).prefixlen
        if rec["vlan"] is None and rec["network"]:
            vl = [v for v, nets in {**doc_ctx.vlan_nets, **ctx.vlan_nets}.items() if rec["network"] in nets]
            if len(vl) == 1:
                rec["vlan"] = vl[0]
        # the network is an address pool whose subnets have a stated size ("P2P links: 172.16.1.x /30")
        mp = ctx.member_prefix.get(rec["network"]) or doc_ctx.member_prefix.get(rec["network"])
        if mp and rec["ip"]:
            rec["pool"] = rec["network"]
            rec["network"] = str(ipaddress.ip_interface(f"{rec['ip']}/{mp}").network)
            rec["prefixlen"] = mp
        return rec

    for u in units:
        if u.role in ("node", "bus"):
            u.addrs = []
            for a in u.ex.addrs:
                rec = finish(a, u, None, u.flag)
                if rec.get("ip") and not any(r.get("ip") == rec["ip"] and r.get("interface") == rec["interface"] for r in u.addrs):
                    u.addrs.append(rec)
                elif not rec.get("ip"):
                    u.addrs.append(rec)
            u.ex.props["ips"] = list(dict.fromkeys(r["ip"] for r in u.addrs if r.get("ip") and not r.get("virtual")))
            vips = list(dict.fromkeys(u.ex.get("vips") + [r["ip"] for r in u.addrs if r.get("ip") and r.get("virtual")]))
            if vips:
                u.ex.props["vips"] = vips
            u.ex.props["partial_ips"] = [r["partial"] for r in u.addrs if r.get("partial") and not r.get("ip")]
            u.derived = {r["ip"]: r["derived_from"] for r in u.addrs if r.get("derived_from")}
        elif u.role == "edge":
            for end, info in u.ends.items():
                ex = info["ex"]
                ifs = ex.get("interfaces")
                info["addrs"] = []
                for a in ex.addrs:
                    rec = finish(a, info["unit"] if info["unit"] is not None and info["unit"].role == "node" else None,
                                 u, u.flag, ifs[0] if len(ifs) == 1 else None)
                    info["addrs"].append(rec)
                ex.props["ips"] = list(dict.fromkeys(r["ip"] for r in info["addrs"] if r.get("ip")))
                ex.props["partial_ips"] = [r["partial"] for r in info["addrs"] if r.get("partial") and not r.get("ip")]
                info["derived"] = {r["ip"]: r["derived_from"] for r in info["addrs"] if r.get("derived_from")}
    for net, (flag, n) in borrowed.items():
        flag("address-plan-other-page", f"{n} short address(es) on this page were completed from {net}, which is declared on "
             "another page of the file. If this page shows a different network: context.scope: page", "info")


def group_lags(units):
    """Parallel lines between the same two devices that are marked as a bundle belong together."""
    groups = {}
    for e in units:
        if e.role == "edge" and all(i["unit"] is not None for i in e.ends.values()):
            a, b = e.ends["a"]["unit"], e.ends["b"]["unit"]
            if a is not b:
                groups.setdefault(frozenset((a.key, b.key)), []).append(e)
    for es in groups.values():
        names, lagish = [], False
        for e in es:
            pool = list(e.ex.get("interfaces")) + [i for info in e.ends.values() for i in info["ex"].get("interfaces")]
            names += [i for i in pool if interface_kind(i) == "port-channel"]
            names += [l["name"] for l in e.ex.lags] + [l["name"] for info in e.ends.values() for l in info["ex"].lags]
            lagish = lagish or bool(set(e.ex.get("protocols")) & {"lacp", "pagp", "etherchannel"})
        if names or (lagish and len(es) > 1):
            for e in es:
                e.lag = names[0] if names and len(set(names)) == 1 else (names[0] if names else "lag")
                e.lag_names = list(dict.fromkeys(names))
                e.lag_size = len(es)


def type_links(units, cfg, overrides):
    """Link kinds are decided last, when all text on and around the line is known."""
    defaults = cfg.get("default_types", {})
    off = cfg.get("disable_rules") or ()
    for u in units:
        if u.role != "edge":
            continue
        s = u.s
        u.directed = "a>b" if s.end_arrow and not s.begin_arrow else "b>a" if s.begin_arrow and not s.end_arrow else None
        kinds = set(u.ex.kinds)
        for info in u.ends.values():
            kinds |= info["ex"].kinds
        texts = [u.text] + [l.text for l, _ in u.labels]
        feat = dict(u.feat, text="\n".join(t for t in texts if t), kinds=sorted(kinds), role="edge",
                    vlan_count=len(u.ex.get("vlans")), services=u.ex.get("services"), protocols=u.ex.get("protocols"),
                    lag=bool(getattr(u, "lag", None)), has_text=any(texts))
        u.link_feat = feat
        ov = overrides.get(u.key, {})
        from .pipeline import auto_type
        manual = {k: auto_type(v) for k, v in (ov.get("props") or {}).items()}
        u.rel, u.link_props = "CONNECTED_TO", dict(manual)
        if ov.get("type"):
            u.type, u.type_rule = ov["type"], "override"
            continue
        rule, name = first_match(cfg["link_rules"], feat, off)
        if rule:
            st = rule["set"]
            u.type, u.type_rule = st.get("type", defaults.get("edge", "link")), name
            u.rel = re.sub(r"[^A-Za-z0-9_]", "_", str(st.get("rel") or "CONNECTED_TO")).upper()
            u.link_props = {**{k: v for k, v in st.items() if k not in ("type", "rel", "confidence")}, **manual}
        else:
            u.type, u.type_rule = defaults.get("edge", "link"), "default"
