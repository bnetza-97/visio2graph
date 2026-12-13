"""Turn interpreted pages into one consolidated, TYPED property graph.

Node labels   Device, Interface, IPAddress, Subnet, Vlan, Zone, Segment, Page, Diagram
Relationships CONNECTED_TO, FLOW, HAS_INTERFACE, LINKED_TO, MEMBER_OF, SUBINTERFACE_OF, HAS_IP,
              IN_SUBNET, HAS_SUBNET, HAS_VLAN, IN_VLAN, IN_ZONE, PART_OF, SHOWN_ON, PAGE_OF
Numbers are numbers (VLAN ids, AS numbers, prefix lengths, speeds in Mbit/s, positions), addresses
carry their integer value for range queries, booleans are booleans.
"""
from __future__ import annotations
import ipaddress
import re
import collections
from .rules import _rx
from .extract import most_specific, interface_kind, IF_SPEED

LIST_FIELDS = ("vlans", "macs", "asns", "vrfs", "protocols", "ospf_areas", "services", "gateways", "vips",
               "dns_servers", "media", "modes", "nameifs", "models", "vendors", "cidrs", "partial_ips",
               "ip_ranges", "costs", "actions", "speed_mbps", "masks")
SCALAR_FIELDS = ("vendor", "model", "serial", "os_version", "asset_tag", "part_number", "location", "building",
                 "room", "rack", "role", "department", "owner", "cpu", "memory", "storage", "asn", "vrf", "mac",
                 "mgmt_ip", "loopback", "router_id", "vip", "description")


from .pipeline import ref_key


def slug(s):
    """Stable id fragment. Keeps non-Latin scripts intact (names may be Thai, Cyrillic, CJK ...)."""
    return re.sub(r"[\s\x00-\x1f]+", "-", str(s).casefold()).strip("-")


class Graph:
    def __init__(self):
        self.nodes = {}     # uid -> {"uid", "label", "props"}
        self.rels = {}      # (type, a, b, uid) -> {"type", "a", "b", "props"}
        self.review = []
        self.context = {}

    def node(self, uid, label, **props):
        n = self.nodes.setdefault(uid, {"uid": uid, "label": label, "props": {}})
        for k, v in props.items():
            if v in (None, "", [], {}):
                continue
            cur = n["props"].get(k)
            if isinstance(v, list):
                n["props"][k] = list(dict.fromkeys((cur if isinstance(cur, list) else []) + v))
            elif cur in (None, ""):
                n["props"][k] = v
        return n

    def rel(self, rtype, a, b, uid="", **props):
        r = self.rels.setdefault((rtype, a, b, uid), {"type": rtype, "a": a, "b": b, "props": {}})
        if uid:
            r["props"]["uid"] = uid
        r["props"].update({k: v for k, v in props.items() if v not in (None, "", [], {})})
        return r

    def to_dict(self):
        return {"nodes": list(self.nodes.values()), "rels": list(self.rels.values())}


class _UF:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


IDENTITY_FIELDS = ("serial", "mac", "mgmt_ip", "loopback", "router_id", "asset", "asset_tag", "inventory")


def _ident(u):
    """What a shape says about which device it is: identity fields, the bare address(es) written with the name,
    and the address of each named port."""
    fields = {k: str(u.ex.fields[k]).lower() for k in IDENTITY_FIELDS if u.ex.fields.get(k) not in (None, "")}
    recs = [r for r in getattr(u, "addrs", []) if r.get("ip") and not r.get("virtual")]
    bare = sorted({r["ip"] for r in recs if not r.get("interface") and r.get("vlan") is None and not r.get("label")
                   and not r.get("derived_from")})
    ports = {r["interface"]: r["ip"] for r in recs if r.get("interface")}
    ports.update(getattr(u, "end_ports", {}))         # addresses written at the ends of its links
    return fields, bare, ports


def _conflict(a, b):
    fa, ba, pa = _ident(a)
    fb, bb, pb = _ident(b)
    if any(fa[k] != fb[k] for k in fa.keys() & fb.keys()):
        return True                                 # two serial numbers, two loopbacks ...
    if any(pa[k] != pb[k] for k in pa.keys() & pb.keys()):
        return True                                 # the same port with two addresses
    return bool(ba and bb and not set(ba) & set(bb))     # "SW1 / 10.1.0.2" here, "SW1 / 10.2.0.2" there


def _other_kind(a, b):
    """A switch and a firewall; not 'switch' and 'core_switch', and nothing is known about 'unknown'."""
    ta, tb = a.type or "unknown", b.type or "unknown"
    return "unknown" not in (ta, tb) and ta not in tb and tb not in ta


def _other_area(a, b):
    """Two areas of the same name that lie in different networks ('DMZ 10.1.0.0/24' here, 'DMZ 10.2.0.0/24' there)."""
    na, nb = ([ipaddress.ip_network(c, strict=False) for c in u.ex.get("cidrs")] for u in (a, b))
    return bool(na and nb) and not any(x.version == y.version and x.overlaps(y) for x in na for y in nb)


_NAMED_BY_CONTENT = {"security_zone", "red_zone", "black_zone", "ospf_area", "autonomous_system", "subnet", "vlan"}


def _pieces(units):
    """Boxes of one page that touch each other are pieces of one area."""
    parts = []
    for u in units:
        a = u.bbox
        near = [p for p in parts if any(a[0] <= v.bbox[2] and a[2] >= v.bbox[0] and a[1] <= v.bbox[3] and a[3] >= v.bbox[1] for v in p)]
        parts = [p for p in parts if p not in near] + [[v for p in near for v in p] + [u]]
    return parts


def _identity_groups(group, conflict=_conflict):
    """Split shapes that share a name into sets that can be the same device. Shapes on the same page never
    conflict here (repeated names on one page are handled before)."""
    parts = []
    for u in group:
        home = [p for p in parts if not any(conflict(u, v) for v in p)]
        if len(home) == 1:
            home[0].append(u)
        elif not home:
            parts.append([u])
        else:                                       # fits several: it says nothing that decides - join the first
            home[0].append(u)
    return parts


def _merge_name(name, mc):
    n = (name or "").strip().lower()
    if not n or (mc.get("ignore_names") and _rx(mc["ignore_names"]).search(n)):
        return ""
    if mc.get("strip_domain", True) and "." in n and not re.fullmatch(r"[\d.]+", n):
        n = n.split(".")[0]
    return n


def _sd_key(k):
    return "sd_" + re.sub(r"[^a-z0-9]+", "_", k.lower()).strip("_")


_RFC1918 = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")]
_DOC = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")]


def ip_scope(a):
    if any(a.version == n.version and a in n for n in _RFC1918):
        return "private"
    if any(a.version == n.version and a in n for n in _DOC):
        return "documentation"
    if a.is_loopback:
        return "loopback"
    if a.is_link_local:
        return "link-local"
    if a.version == 4 and a in ipaddress.ip_network("100.64.0.0/10"):
        return "shared"
    if a.is_multicast:
        return "multicast"
    return "public"


def ip_props(ip):
    a = ipaddress.ip_address(ip)
    sc = ip_scope(a)
    return {"address": str(a), "version": a.version, "address_int": int(a) if a.version == 4 else None,
            "scope": sc, "private": sc == "private"}


def subnet_props(cidr):
    n = ipaddress.ip_network(cidr, strict=False)
    return {"cidr": str(n), "network": str(n.network_address), "prefixlen": n.prefixlen, "version": n.version,
            "netmask": str(n.netmask) if n.version == 4 else None,
            "size": n.num_addresses if n.version == 4 else None,
            "first_int": int(n.network_address) if n.version == 4 else None,
            "last_int": int(n.broadcast_address) if n.version == 4 else None}


def interface_props(name):
    kind = interface_kind(name)
    m = re.match(r"[A-Za-z-]+", name)
    p = {"name": name, "kind": kind, "speed_mbps": IF_SPEED.get(m.group(0)) if m and kind in ("physical", "subinterface") else None}
    sub = re.match(r"(.+)\.(\d+)$", name)
    if kind == "subinterface" and sub:
        p["parent"], p["vlan"] = sub.group(1), int(sub.group(2))
    if kind == "svi":
        d = re.search(r"(\d+)$", name)
        p["vlan"] = int(d.group(1)) if d else None
    return p


def tier_of(typ, tiers):
    """Hierarchy level of a device kind; your own kinds inherit from the built-in word they contain
    ('core_switch', 'access_switch' -> the level of 'switch')."""
    if typ in tiers:
        return tiers[typ]
    hits = [k for k in tiers if typ and k in str(typ)]
    return tiers[max(hits, key=len)] if hits else None


def build_graph(results, cfg):
    """results: [(doc, page, units)]"""
    g = Graph()
    mc = cfg["merge"]
    scope = mc.get("scope", "global") if mc.get("devices", True) else "page"
    rcfg = cfg.get("references") or {}
    ref_scope = rcfg.get("scope", "auto")
    ref_gid = {}        # bubble unit -> id of the group of bubbles it belongs to
    ents = []
    for doc, page, units in results:
        g.node(f"diagram:{doc.name}", "Diagram", name=doc.name, path=doc.path, format=doc.fmt)
        g.node(f"page:{doc.name}#{page.index}", "Page", name=page.name, title=page.title or None, index=page.index, diagram=doc.name,
               background=page.background or None, width=round(page.width, 3), height=round(page.height, 3))
        g.rel("PAGE_OF", f"page:{doc.name}#{page.index}", f"diagram:{doc.name}")
        ents += [u for u in units if u.role in ("node", "bus", "ref")]

    for doc, page, units in results:        # port -> address as written at link ends (part of a device's identity)
        for u in units:
            if u.role != "edge":
                continue
            for info in u.ends.values():
                t = info["unit"]
                ifs = info["ex"].get("interfaces")
                if t is None or t.role != "node" or len(ifs) != 1:
                    continue
                for rec in info.get("addrs", []):
                    if rec.get("ip") and not rec.get("virtual"):
                        if not hasattr(t, "end_ports"):
                            t.end_ports = {}
                        t.end_ports.setdefault(ifs[0], rec["ip"])

    # ---- entity resolution
    uf = _UF()
    by_name, by_ip, mname, by_ref = {}, {}, {}, {}
    per_page = {}
    for u in ents:
        mn = _merge_name(u.name, mc) if u.role != "ref" else ""
        if mn:
            per_page.setdefault((u.doc.name, u.page.index, mn, u.role == "bus"), []).append(u)
    generic = set()        # a name used by several shapes on ONE page is a caption, not an identity
    if not mc.get("same_page", False):
        for (_, _, mn, _), group in per_page.items():
            if len(group) > 1:
                if mn not in generic:
                    g.review.append({"key": group[0].key, "kind": "repeated-name", "severity": "info",
                                     "message": f"'{group[0].name}' labels {len(group)} shapes on one page; "
                                                "treated as a caption, the shapes stay separate devices"})
                generic.add(mn)
    for u in ents:
        uf.find(u.key)
        if u.role == "ref":            # bubbles with the same content are one connection point
            lab = ref_key(u.text, cfg)
            k = (lab,) if ref_scope == "global" else (u.doc.name, lab) if ref_scope == "file" else (u.doc.name, u.page.index, lab)
            by_ref.setdefault(k, []).append(u)
            mname[u.key] = ""
            continue
        mn = _merge_name(u.name, mc)
        if mn in generic:
            mn = ""
        mname[u.key] = mn
        if mn and scope != "page":
            k = (mn, u.role == "bus") if scope == "global" else (u.doc.name, mn, u.role == "bus")
            by_name.setdefault(k, []).append(u)
        if u.role == "node":
            for ip in u.ex.get("ips"):
                if ip not in u.derived:
                    by_ip.setdefault(ip if scope == "global" else (u.doc.name, ip), []).append(u)
    if ref_scope == "auto":
        # numbering usually starts again on every page: bubbles pair up within their page first; a bubble that is
        # alone on its page looks for its partner(s) among the bubbles that are alone on the other pages of the file
        regroup = {}
        for (docname, pidx, lab), group in by_ref.items():
            regroup.setdefault((docname, lab), []).append((pidx, group))
        by_ref = {}
        for (docname, lab), per_page in regroup.items():
            singles = [grp[0] for _, grp in per_page if len(grp) == 1]
            for pidx, grp in per_page:
                if len(grp) > 1:
                    by_ref[(docname, pidx, lab)] = grp
            if singles:
                by_ref[(docname, "x", lab)] = singles
    for k, group in by_ref.items():
        gid = "seg:ref:" + ":".join(str(x) for x in k[:-1]) + ":" + k[-1]       # content kept as written (case matters)
        for u in group:
            ref_gid[u.key] = gid
    # Same name on several pages / files: usually the same device drawn again - unless the drawings say otherwise
    # (every site page has its own "SW1"). Shapes whose identity clearly differs are kept apart.
    split = {}          # unit key -> suffix that makes its id unique
    for k, group in by_name.items():
        parts = _identity_groups(group) if mc.get("on_conflict", "split") == "split" else [group]
        for part in parts:
            for u in part[1:]:
                uf.union(part[0].key, u.key)
        if len(parts) > 1:
            def says(u):
                f, bare, ports = _ident(u)
                bits = bare[:2] + [f"{k} {v}" for k, v in list(ports.items())[:1]] + [f"{k} {v}" for k, v in list(f.items())[:1]]
                return f" ({', '.join(bits[:2])})" if bits else ""
            where = "; ".join(f"{part[0].doc.name} › {part[0].page.name}{says(part[0])}" for part in parts)
            g.review.append({"key": group[0].key, "kind": "same-name", "severity": "warn",
                             "message": f"'{group[0].name}' stands for {len(parts)} different devices: {where}. Kept separate "
                                        f"(merge.on_conflict: merge joins them; merge.scope: file / page limits merging by name)"})
            for part in parts:
                for u in part:
                    split[u.key] = f"@{slug(part[0].doc.name)}#{part[0].page.index}"
    for group in by_ref.values():
        for u in group[1:]:
            uf.union(group[0].key, u.key)
    for u in ents:                      # lines that touch each other form one shared segment
        if u.role == "bus":
            for t, _, _ in u.hub:
                if t.role == "bus":
                    uf.union(u.key, t.key)
    if mc.get("by_ip", True) and scope != "page":
        for ip, group in by_ip.items():
            names = {mname[u.key] for u in group if mname[u.key]}
            if len(group) > 1 and len(names) <= 1:
                # an address alone does not make a switch and a firewall one device (10.0.0.2 exists in every lab)
                parts = _identity_groups(sorted(group, key=lambda u: not mname[u.key]), _other_kind)
                for part in parts:
                    for u in part[1:]:
                        uf.union(part[0].key, u.key)
                if len({uf.find(part[0].key) for part in parts}) > 1:
                    g.review.append({"key": group[0].key, "kind": "duplicate-ip", "severity": "warn",
                                     "message": f"address {ip if isinstance(ip, str) else ip[1]} is used by devices of different kinds, "
                                                "kept separate: " + ", ".join(f"'{p[0].display()}' ({p[0].type}, {p[0].doc.name})" for p in parts)})
            elif len(names) > 1:
                g.review.append({"key": group[0].key, "kind": "duplicate-ip", "severity": "warn",
                                 "message": f"address {ip if isinstance(ip, str) else ip[1]} is used by several devices: "
                                            + ", ".join(sorted(names))})
    clusters = {}
    for u in ents:
        clusters.setdefault(uf.find(u.key), []).append(u)

    # ---- what the drawings declare: subnets, VLANs
    ent_uid = {}
    all_cidrs, vlan_nets, vlan_names = set(), {}, {}
    for doc, page, units in results:
        ctx = getattr(page, "context", None)
        if ctx is not None:
            all_cidrs.update(ctx.all_nets + ctx.note_nets)
            for v, nets in ctx.vlan_nets.items():
                vlan_nets.setdefault(v, [])
                vlan_nets[v] += [n for n in nets if n not in vlan_nets[v]]
                all_cidrs.update(nets)
            for v, n in ctx.vlan_names.items():
                vlan_names.setdefault(v, n)
            g.context[f"{doc.name}#{page.index}"] = ctx.to_dict()
        for u in units:
            if u.role in ("node", "bus", "container", "edge"):
                all_cidrs.update(u.ex.get("cidrs"))
                for rec in getattr(u, "addrs", []):
                    if rec.get("network"):
                        all_cidrs.add(rec["network"])
            if u.role == "edge":
                for info in u.ends.values():
                    all_cidrs.update(r["network"] for r in info.get("addrs", []) if r.get("network"))
    vscope = mc.get("vlans", "global")

    def vlan_uid(v, doc):
        return f"vlan:{v}" if vscope == "global" else f"vlan:{slug(doc.name)}:{v}"

    def add_vlan(v, doc):
        uid = vlan_uid(v, doc)
        g.node(uid, "Vlan", id=int(v), name=vlan_names.get(v))
        for c in vlan_nets.get(v, []):
            g.rel("HAS_SUBNET", uid, f"net:{c}")
        return uid

    for cidr in all_cidrs:
        sp = subnet_props(cidr)
        vl = [v for v, nets in vlan_nets.items() if cidr in nets]
        g.node(f"net:{cidr}", "Subnet", **sp, vlan=vl[0] if len(vl) == 1 else None,
               name=vlan_names.get(vl[0]) if len(vl) == 1 else None)
    docs = {doc.name: doc for doc, _, _ in results}
    for v in set(vlan_nets) | set(vlan_names):
        if docs:
            add_vlan(v, next(iter(docs.values())))

    def add_interface(dev, name, doc):
        uid = f"if:{dev}:{slug(name)}"
        if uid in g.nodes:
            return uid
        ip = interface_props(name)
        g.node(uid, "Interface", device=g.nodes[dev]["props"].get("name"), **{k: v for k, v in ip.items() if k != "parent"})
        g.rel("HAS_INTERFACE", dev, uid)
        if ip.get("parent"):
            g.rel("SUBINTERFACE_OF", uid, add_interface(dev, ip["parent"], doc))
        if ip.get("vlan") is not None:
            g.rel("IN_VLAN", uid, add_vlan(ip["vlan"], doc))
        return uid

    def add_ip(dev, rec, doc, default_label=None):
        """rec: address record from context.resolve_addresses. Returns the IPAddress uid."""
        ip = rec["ip"]
        owner = dev
        ifn = rec.get("interface")
        if not ifn and rec.get("vlan_explicit") and rec.get("vlan") is not None and not rec.get("virtual") \
                and g.nodes[dev]["label"] == "Device":
            ifn = f"Vlan{rec['vlan']}"             # "VLAN 20: 10.1.20.11" on a device is its interface in that VLAN
        if ifn and g.nodes[dev]["label"] == "Device":
            owner = add_interface(dev, ifn, doc)
        net = rec.get("network") or most_specific(ip, all_cidrs)
        uid = f"ip:{ip}"
        g.node(uid, "IPAddress", **ip_props(ip), prefixlen=rec.get("prefixlen") or (subnet_props(net)["prefixlen"] if net else None),
               network=net, derived=True if rec.get("derived_from") else None, derived_from=rec.get("derived_from"),
               derived_by=rec.get("rule"), vlan=rec.get("vlan"), role=rec.get("label") or default_label,
               virtual=rec.get("virtual"))
        g.rel("HAS_IP", owner, uid, interface=ifn, role=rec.get("label") or default_label, vlan=rec.get("vlan"))
        if owner != dev and rec.get("label") and _rx(r"^(inside|outside|dmz\d*|trust|untrust|internal|external|guest)$").search(rec["label"]):
            g.node(owner, "Interface", zone=rec["label"])       # firewall interface role
        if net:
            if f"net:{net}" not in g.nodes:
                g.node(f"net:{net}", "Subnet", **subnet_props(net))
            g.rel("IN_SUBNET", uid, f"net:{net}")
        if rec.get("vlan") is not None:
            g.rel("IN_VLAN", uid, add_vlan(rec["vlan"], doc))
        return uid

    for root, members in clusters.items():
        first = members[0]
        names = [u.name for u in members if u.name]
        mn = next((mname[u.key] for u in members if mname[u.key]), "")
        is_seg = first.role in ("bus", "ref")
        prefix = "seg" if is_seg else "dev"
        if first.role == "ref":
            uid = ref_gid[first.key]
        elif mn and scope == "global":
            uid = f"{prefix}:{slug(mn)}{split.get(first.key, '')}"
        elif mn and scope == "file":
            uid = f"{prefix}:{slug(first.doc.name)}:{slug(mn)}{split.get(first.key, '')}"
        else:
            uid = f"{prefix}:{slug(first.key)}"
        typed = sorted((u for u in members if u.type not in ("", "unknown")), key=lambda u: -u.type_conf)
        types = list(dict.fromkeys(u.type for u in typed))
        if len(types) > 1 and not is_seg:
            g.review.append({"key": first.key, "kind": "type-conflict", "severity": "warn",
                             "message": f"'{names[0] if names else uid}' is drawn as different kinds: {', '.join(types)}"})
        cx, cy = first.c
        props = {
            "name": names[0] if names else "", "type": types[0] if types else first.type or "unknown",
            "display": first.display(), "ips": [],
            "description": "; ".join(dict.fromkeys(u.desc for u in members if u.desc)),
            "masters": [u.s.master for u in members if u.s.master],
            "pages": [f"{u.doc.name}#{u.page.name}" for u in members], "sources": [u.key for u in members],
            "confidence": round(min(min(u.conf, u.type_conf) for u in members), 2),
            "needs_review": any(r["severity"] == "warn" for u in members for r in u.review) or None,
            # where it sits in the original drawing (inches from the lower left corner of its first page)
            "x": round(cx, 3), "y": round(cy, 3), "width": round(first.w, 3), "height": round(first.h, 3),
            "page": f"{first.doc.name}#{first.page.name}",
            "reference": first.text.strip() if first.role == "ref" else None,
        }
        for u in members:
            ex = u.ex
            for k in LIST_FIELDS:
                if ex.get(k):
                    props[k] = list(dict.fromkeys(props.get(k, []) + ex.get(k)))
            for k, v in ex.fields.items():
                if k != "name" and v not in (None, "") and props.get(k) in (None, ""):
                    props[k] = v
            for k, v in u.props.items():
                props.setdefault(_sd_key(k), v)
            for k, v in ex.props.items():
                if k not in LIST_FIELDS and k not in ("ips", "interfaces"):
                    props[k] = v
            if ex.get("interfaces"):
                props["interfaces"] = list(dict.fromkeys(props.get("interfaces", []) + ex.get("interfaces")))
        if not props.get("vendor") and props.get("vendors"):
            props["vendor"] = props["vendors"][0].title()
        if not props.get("model") and props.get("models"):
            props["model"] = props["models"][0]
        if props.get("asn") is None and len(props.get("asns", [])) == 1:
            props["asn"] = props["asns"][0]
        for k in ("vendors", "models", "partial_ips" if not props.get("partial_ips") else "_", "masks"):
            props.pop(k, None)
        if not is_seg:
            props["tier"] = tier_of(props.get("type"), cfg.get("visualization", {}).get("tiers") or {})
        g.node(uid, "Segment" if is_seg else "Device", **props)
        for u in members:
            ent_uid[u.key] = uid
            ux, uy = u.c
            g.rel("SHOWN_ON", uid, f"page:{u.doc.name}#{u.page.index}", uid=u.key, shape=u.s.sid,
                  x=round(ux, 3), y=round(uy, 3), width=round(u.w, 3), height=round(u.h, 3))
            if is_seg:
                continue
            for rec in u.addrs:
                if rec.get("ip"):
                    if not rec.get("virtual"):
                        g.node(uid, "Device", ips=[rec["ip"]])
                    add_ip(uid, rec, u.doc)
            for ifn in u.ex.get("interfaces"):
                add_interface(uid, ifn, u.doc)
            for lag in u.ex.lags:
                po = add_interface(uid, lag["name"], u.doc)
                for m in lag["members"]:
                    g.rel("MEMBER_OF", add_interface(uid, m, u.doc), po)
            for v in u.ex.get("vlans"):
                g.rel("HAS_VLAN", uid, add_vlan(v, u.doc))

    # ---- zones
    # the same name is the same area, within merge.scope and unless the networks written on them contradict each other
    zone_uid, same_area = {}, {}
    for doc, page, units in results:
        for u in units:
            if u.role != "container":
                continue
            ident = slug(u.name) if u.name else (u.ex.get("cidrs") or [""])[0]
            if not mc.get("zones", True) or not ident:
                zone_uid[u.key] = f"zone:{slug(u.key)}"
                continue
            within = mc.get("scope", "global")
            where = "" if within == "global" else f"{slug(doc.name)}:" if within == "file" else f"{slug(doc.name)}#{page.index}:"
            same_area.setdefault(f"zone:{where}{ident}", []).append(u)
    for uid, group in same_area.items():
        # "Spoke network" written on two boxes of one page is a caption, as with devices; "OSPF Area 0" in two places is one area
        if group[0].name and not mc.get("same_page", False) and not any(u.type in _NAMED_BY_CONTENT for u in group):
            on_page = {}
            for u in group:
                on_page.setdefault((u.doc.name, u.page.index), []).append(u)
            pieces = [p for us in on_page.values() for p in _pieces(us)]
            if len(pieces) > len(on_page):
                for p in pieces:
                    for u in p:
                        zone_uid[u.key] = f"zone:{slug(p[0].key)}"
                g.review.append({"key": group[0].key, "kind": "repeated-name", "severity": "info",
                                 "message": f"'{group[0].name}' is written on {len(pieces)} separate areas; taken as a caption, the areas stay separate"})
                continue
        parts = _identity_groups(group, _other_area) if mc.get("on_conflict", "split") == "split" else [group]
        for part in parts:
            for u in part:
                zone_uid[u.key] = uid if len(parts) == 1 else f"{uid}@{slug(part[0].key)}"
        if len(parts) > 1:
            g.review.append({"key": group[0].key, "kind": "same-name", "severity": "info",
                             "message": f"'{group[0].name}' stands for {len(parts)} different areas: " + "; ".join(
                                 f"{p[0].doc.name} › {p[0].page.name} ({', '.join(p[0].ex.get('cidrs')[:2])})" for p in parts) + ". Kept separate"})
    for doc, page, units in results:
        for u in units:
            if u.role != "container":
                continue
            cidrs = u.ex.get("cidrs")
            uid = zone_uid[u.key]
            asns = u.ex.get("asns")
            g.node(uid, "Zone", name=u.name or (cidrs[0] if cidrs else ""), type=u.type, cidrs=cidrs,
                   vlans=u.ex.get("vlans"), ospf_areas=u.ex.get("ospf_areas"), asn=asns[0] if len(asns) == 1 else None,
                   vrfs=u.ex.get("vrfs"), protocols=u.ex.get("protocols"), description=u.desc, color=u.fill,
                   sources=[u.key], pages=[f"{doc.name}#{page.name}"], x=round(u.c[0], 3), y=round(u.c[1], 3),
                   width=round(u.w, 3), height=round(u.h, 3), page=f"{doc.name}#{page.name}")
            for c in cidrs:
                g.rel("HAS_SUBNET", uid, f"net:{c}")
            for v in u.ex.get("vlans"):
                g.rel("HAS_VLAN", uid, add_vlan(v, doc))
    for doc, page, units in results:
        for u in units:
            if u.zone is None:
                continue
            if u.role in ("node", "bus"):
                g.rel("IN_ZONE", ent_uid[u.key], zone_uid[u.zone.key])
            elif u.role == "container" and zone_uid[u.key] != zone_uid[u.zone.key]:
                g.rel("PART_OF", zone_uid[u.key], zone_uid[u.zone.key])

    # ---- links
    for doc, page, units in results:
        for u in units:
            for r in u.review:
                g.review.append({"key": u.key, **r})
            if u.role == "bus":
                for t, conf, how in u.hub:
                    tu = ent_uid.get(t.key) or zone_uid.get(t.key)
                    if tu and tu != ent_uid[u.key]:
                        g.rel("CONNECTED_TO", ent_uid[u.key], tu, uid=f"link:{u.key}>{t.key}",
                              confidence=conf, how_a=how, source=u.key, page=f"{doc.name}#{page.name}", type="segment")
            if u.role != "edge":
                continue
            a, b = u.ends["a"], u.ends["b"]
            if a["unit"] is None or b["unit"] is None:
                continue
            ua = ent_uid.get(a["unit"].key) or zone_uid.get(a["unit"].key)
            ub = ent_uid.get(b["unit"].key) or zone_uid.get(b["unit"].key)
            if not ua or not ub or (ua == ub and g.nodes[ua]["label"] == "Segment"):
                continue
            directed = getattr(u, "directed", None)
            if directed == "b>a":                     # store the relationship in the direction of the arrow
                a, b, ua, ub = b, a, ub, ua
            ex = u.ex
            speeds = ex.get("speed_mbps")
            vlans = ex.get("vlans")
            props = {"name": u.name, "type": u.type, "cidrs": ex.get("cidrs"), "vlans": vlans,
                     "trunk": True if "trunk" in ex.get("modes") or len(vlans) > 1 else None,
                     "speed_mbps": max(speeds) if speeds else None, "media": ex.get("media"),
                     "cost": ex.get("costs")[0] if ex.get("costs") else None, "protocols": ex.get("protocols"),
                     "services": ex.get("services"), "action": ex.get("actions")[0] if ex.get("actions") else None,
                     "ospf_areas": ex.get("ospf_areas"), "vrfs": ex.get("vrfs"),
                     "interfaces": [i for i in ex.get("interfaces")], "lag": getattr(u, "lag", None),
                     "lag_size": getattr(u, "lag_size", None), "directed": True if directed else None,
                     "confidence": round(u.conf, 2), "source": u.key, "page": f"{doc.name}#{page.name}",
                     "line_pattern": u.s.line_pattern if u.s.line_pattern != 1 else None, "line_color": u.s.line_color,
                     "a_name": g.nodes[ua]["props"].get("name"), "b_name": g.nodes[ub]["props"].get("name"),
                     "a_kind": g.nodes[ua]["label"], "b_kind": g.nodes[ub]["label"], **getattr(u, "link_props", {})}
            if_uid, if_speed = {}, []
            for side, info, dev in (("a", a, ua), ("b", b, ub)):
                iex = info["ex"]
                props[f"how_{side}"] = info["how"]
                ifs = iex.get("interfaces")
                phys = [i for i in ifs if interface_kind(i) != "port-channel"] or ifs
                ifn = phys[0] if phys else ""
                recs = [r for r in info.get("addrs", []) if r.get("ip")]
                props[f"{side}_interface"] = ifn
                props[f"{side}_interfaces"] = ifs if len(ifs) > 1 else None      # e.g. port-channel members
                props[f"{side}_ip"] = recs[0]["ip"] if recs else None
                props[f"{side}_partial"] = (iex.get("partial_ips") or [None])[0]
                props[f"{side}_zone"] = (iex.get("nameifs") or [None])[0]
                props[f"{side}_vlans"] = iex.get("vlans") or None
                props[f"{side}_side"] = info.get("side")                         # red / black at a crypto gateway
                props[f"{side}_side_by"] = info.get("side_by")
                if info.get("guessed"):
                    props["interface_order_guessed"] = True
                is_dev = g.nodes[dev]["label"] == "Device"
                for name in ifs:
                    if is_dev:
                        iu = add_interface(dev, name, doc)
                        if name == ifn:
                            if_uid[side] = iu
                            if g.nodes[iu]["props"].get("speed_mbps"):
                                if_speed.append(g.nodes[iu]["props"]["speed_mbps"])
                            if iex.get("nameifs"):
                                g.node(iu, "Interface", zone=iex.get("nameifs")[0])
                            if info.get("side"):
                                g.node(iu, "Interface", side=info["side"])
                if is_dev:
                    pcs = [i for i in ifs if interface_kind(i) == "port-channel"]
                    for lag in iex.lags + ([{"name": pcs[0], "members": [i for i in ifs if i not in pcs]}] if pcs and len(ifs) > len(pcs) else []):
                        po = add_interface(dev, lag["name"], doc)
                        for m in lag["members"]:
                            g.rel("MEMBER_OF", add_interface(dev, m, doc), po)
                for rec in recs:
                    if is_dev:
                        rec = dict(rec, interface=rec.get("interface") or ifn or None)
                        add_ip(dev, rec, doc)
                        g.node(dev, "Device", ips=[rec["ip"]])
            if props["speed_mbps"] is None and len(if_speed) == 2:
                props["speed_mbps"], props["speed_inferred"] = min(if_speed), True
            lag = getattr(u, "lag", None)
            if lag and interface_kind(lag) == "port-channel":
                # the bundle exists on both devices; ports named on the line itself are members on both sides,
                # ports written at one end only on that side
                shared = [m for l in ex.lags for m in l["members"]] + \
                         [i for i in ex.get("interfaces") if interface_kind(i) != "port-channel"]
                for side, info, dev in (("a", a, ua), ("b", b, ub)):
                    if g.nodes[dev]["label"] != "Device":
                        continue
                    po = add_interface(dev, lag, doc)
                    own = [i for i in info["ex"].get("interfaces") if interface_kind(i) != "port-channel"]
                    for m in dict.fromkeys(shared + own):
                        g.rel("MEMBER_OF", add_interface(dev, m, doc), po)
                    props[f"{side}_lag"] = lag
            rel = getattr(u, "rel", "CONNECTED_TO")
            g.rel(rel, ua, ub, uid=f"link:{u.key}", **props)
            if len(if_uid) == 2 and rel == "CONNECTED_TO":
                g.rel("LINKED_TO", if_uid["a"], if_uid["b"], uid=f"link:{u.key}")
    # ---- gateways named in captions
    gws = {gw for n in g.nodes.values() if n["label"] == "Device" for gw in n["props"].get("gateways", [])}
    for gw in gws:
        n = g.nodes.get(f"ip:{gw}")
        if n:
            n["props"]["gateway"] = True
            if n["props"].get("network") and f"net:{n['props']['network']}" in g.nodes:
                g.nodes[f"net:{n['props']['network']}"]["props"].setdefault("gateway", gw)
    _simplify_segments(g, cfg)
    from .security import security_domains
    security_domains(g, cfg)
    return g


def _swap(props):
    out = {}
    for k, v in props.items():
        out["b_" + k[2:] if k.startswith("a_") else "a_" + k[2:] if k.startswith("b_") else k] = v
    return out


def _simplify_segments(g, cfg):
    """Shared lines and reference bubbles are drawing devices. Where their meaning is clear, replace the Segment:
       - exactly two things on it -> it was one link drawn in pieces (or joined by a pair of bubbles)
       - exactly one switch on the segment -> everything on it is plugged into that switch"""
    ec = cfg["edges"]
    hub_types = set(ec.get("segment_hub_types") or [])
    ref_load = collections.Counter()        # device -> number of bubble attachments (for the "star" policy)
    for n in g.nodes.values():
        if n["label"] == "Segment" and n["props"].get("reference"):
            for r in g.rels.values():
                if r["type"] == "CONNECTED_TO" and n["uid"] in (r["a"], r["b"]):
                    ref_load[r["b"] if r["a"] == n["uid"] else r["a"]] += 1
    for seg in [n for n in list(g.nodes.values()) if n["label"] == "Segment"]:
        s = seg["uid"]
        is_ref = bool(seg["props"].get("reference"))
        rels = [(k, r) for k, r in g.rels.items() if r["type"] == "CONNECTED_TO" and s in (r["a"], r["b"])]
        # one entry per attachment, oriented so that side "a" is the far end and "b" is the segment
        att = []
        for k, r in rels:
            far = r["b"] if r["a"] == s else r["a"]
            att.append((far, r["props"] if r["a"] != s else _swap(r["props"]), k))
        fars = list(dict.fromkeys(a[0] for a in att))
        if is_ref and len(att) < 2:
            g.review.append({"key": seg["props"]["sources"][0], "kind": "unmatched-reference", "severity": "warn",
                             "message": f"connection bubble '{seg['props']['reference']}' has no counterpart with a link"})
            for k in [k for k, r in g.rels.items() if s in (r["a"], r["b"])]:
                del g.rels[k]
            del g.nodes[s]
            continue
        if len(fars) < 2 or s in fars:
            continue
        hubs = [f for f in fars if g.nodes[f]["label"] == "Device" and g.nodes[f]["props"].get("type") in hub_types]
        name = seg["props"].get("name") or ""
        extra = {"segment": name or None, "segment_cidrs": seg["props"].get("cidrs"), "via_segment": True,
                 "via_reference": seg["props"].get("reference")}
        new = []

        def join(pa, pb):
            """One link out of two half links (each oriented far end 'a' -> shared point 'b')."""
            merged = {**_swap(pb), **pa}
            for k in ("cidrs", "vlans", "interfaces", "protocols", "services", "media"):
                vals = list(dict.fromkeys((pa.get(k) or []) + (pb.get(k) or []) + (seg["props"].get(k) or [])))
                if vals:
                    merged[k] = vals
            for k, v in _swap(pb).items():
                if k.startswith("b_"):
                    merged[k] = v
            for k in ("speed_mbps", "cost", "lag", "trunk"):
                merged[k] = pa.get(k) if pa.get(k) is not None else pb.get(k)
            merged["confidence"] = min(pa.get("confidence", 1), pb.get("confidence", 1))
            merged["type"] = pa.get("type") if pa.get("type") not in (None, "segment", "link") else pb.get("type")
            merged["sources"] = [x for x in (pa.get("source"), pb.get("source")) if x]
            return {**merged, "name": merged.get("name") or name or None, "via_segment": True,
                    "via_reference": seg["props"].get("reference")}

        multi = (cfg.get("references") or {}).get("multi", "mesh")
        if ec.get("collapse_two_point_segment", True) and len(fars) == 2 and len(att) == 2:
            (fa, pa, _), (fb, pb, _) = att
            new.append((fa, fb, join(pa, pb)))
        elif is_ref and len(att) >= 2 and multi in ("mesh", "star"):
            # three or more bubbles with the same content
            hub = None
            if multi == "star":             # the device that carries the most bubbles overall is the centre
                load = {f: ref_load.get(f, 0) for f in fars}
                top = sorted(load.values(), reverse=True)
                if len(top) > 1 and top[0] > top[1]:
                    hub = max(load, key=load.get)
            pairs = [(i, j) for i in range(len(att)) for j in range(i + 1, len(att)) if att[i][0] != att[j][0]
                     and (hub is None or hub in (att[i][0], att[j][0]))]
            if not pairs:
                continue
            for n, (i, j) in enumerate(pairs):
                props = join(att[i][1], att[j][1])
                props["uid"] = f"link:{s}>{n}"
                props["reference_members"] = len(att)
                new.append((att[i][0], att[j][0], props))
            g.review.append({"key": seg["props"]["sources"][0], "kind": "reference-group", "severity": "info",
                             "message": f"bubble '{seg['props']['reference']}' occurs {len(att)} times: stored as "
                                        f"{len(pairs)} links ({'all pairs' if hub is None else 'star around ' + str(g.nodes[hub]['props'].get('name') or hub)}; "
                                        f"config references.multi = mesh | star | segment)"})
        elif ec.get("collapse_segment_to_switch", True) and len(hubs) == 1 and not is_ref:
            hub = hubs[0]
            for far, props, _ in att:
                if far != hub:
                    new.append((far, hub, {**props, **extra, "b_name": g.nodes[hub]["props"].get("name"),
                                           "b_kind": "Device"}))
        else:
            continue
        for _, _, k in att:
            del g.rels[k]
        for k in [k for k, r in g.rels.items() if s in (r["a"], r["b"])]:
            del g.rels[k]
        del g.nodes[s]
        for a, b, props in new:
            uid = props.get("uid") or f"link:{s}>{a}"
            props = {k: v for k, v in props.items() if k != "uid"}
            props["a_name"], props["a_kind"] = g.nodes[a]["props"].get("name"), g.nodes[a]["label"]
            props["b_name"], props["b_kind"] = g.nodes[b]["props"].get("name"), g.nodes[b]["label"]
            if props.get("type") in ("segment", None):
                props["type"] = "link"
            g.rel("CONNECTED_TO", a, b, uid=uid, **props)
            ia, ib = f"if:{a}:{slug(props.get('a_interface') or '')}", f"if:{b}:{slug(props.get('b_interface') or '')}"
            if props.get("a_interface") and props.get("b_interface") and ia in g.nodes and ib in g.nodes:
                g.rel("LINKED_TO", ia, ib, uid=uid)
