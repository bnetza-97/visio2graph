"""Config-driven text understanding.

Turns free text (shape text, loose labels, Shape Data) into TYPED values:
  props     property -> list of typed values (ints for VLANs/AS numbers/speeds, canonical strings
            for addresses, MACs and port names)
  fields    scalar fields from "Key: value" lines and Shape Data (model, serial, mgmt_ip ...)
  addrs     every address found, with what the same line says about it: port, VLAN, role
            word ("inside", "mgmt"), text colour - so that a caption listing five addresses
            keeps them apart, and partial addresses (".254") can be completed correctly
  vlan_nets "VLAN 20  NetAdmin  10.1.20.0/24" -> VLAN 20 uses that subnet, is called NetAdmin
"""
from __future__ import annotations
import ipaddress
import re
from .rules import _rx


class Extracted:
    def __init__(self):
        self.props = {}        # property -> [values]
        self.kinds = set()
        self.residual = []     # text lines left after removing matched values
        self.hostname = ""
        self.fields = {}       # field -> typed scalar
        self.addrs = []        # [{ip|partial, prefixlen, network, interface, vlan, label, color, line}]
        self.vlan_nets = []    # [{vlan, cidr, name, color}]
        self.lags = []         # [{name, members}]
        self.line_colors = {}  # colour -> {"cidrs": [...], "vlans": [...], "text": str}
        self.net_notes = {}    # network -> the words written with it ("P2P links")
        self.member_prefix = {}  # address pool -> prefix length of the subnets cut from it ("172.16.1.x /30")

    def add(self, prop, value):
        lst = self.props.setdefault(prop, [])
        if value not in lst:
            lst.append(value)

    def merge(self, other, skip=()):
        for k, vals in other.props.items():
            if k not in skip:
                for v in vals:
                    self.add(k, v)
        for k, v in other.fields.items():
            self.fields.setdefault(k, v)
        for a in other.addrs:
            if a not in self.addrs:
                self.addrs.append(a)
        for k, v in other.net_notes.items():
            self.net_notes.setdefault(k, v)
        for k, v in other.member_prefix.items():
            self.member_prefix.setdefault(k, v)
        self.vlan_nets += [v for v in other.vlan_nets if v not in self.vlan_nets]
        self.lags += [v for v in other.lags if v not in self.lags]

    def get(self, prop):
        return self.props.get(prop, [])


# ------------------------------------------------------------------ value converters
_SPEED = {"k": 0.001, "m": 1, "g": 1000, "t": 1000000}
IF_SPEED = {"Fa": 100, "Gi": 1000, "Te": 10000, "Twe": 25000, "Fo": 40000, "Hu": 100000}


def to_int_list(s, limit=4094):
    """'10,20,30-32' -> [10, 20, 30, 31, 32]"""
    out = []
    for part in re.split(r"[,;&\s]+|\band\b|\bund\b", s):
        part = part.strip()
        m = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", part)
        if m and int(m.group(1)) <= int(m.group(2)) and int(m.group(2)) - int(m.group(1)) <= limit:
            out += list(range(int(m.group(1)), int(m.group(2)) + 1))
        elif part.isdigit():
            out.append(int(part))
    return [v for v in dict.fromkeys(out) if 1 <= v <= 16777215]


def to_mbps(s):
    m = re.match(r"(?:(\d+)\s*x\s*)?(\d+(?:\.\d+)?)\s*([kmgt])", s.strip().lower())
    if not m:
        return None
    v = int(round(float(m.group(2)) * _SPEED[m.group(3)] * int(m.group(1) or 1)))
    return v if v > 0 else None


def to_mac(s):
    h = re.sub(r"[^0-9a-fA-F]", "", s).lower()
    return ":".join(h[i:i + 2] for i in range(0, 12, 2)) if len(h) == 12 else None


def convert(value, typ):
    """Typed value or None if it does not fit the type."""
    try:
        v = str(value).strip()
        if typ in (None, "str"):
            return v or None
        if typ == "int":
            return int(re.sub(r"[^\d-]", "", v))
        if typ == "float":
            x = float(v.replace(",", "."))
            return x if x == x and abs(x) != float("inf") else None
        if typ == "bool":
            return v.lower() in ("1", "true", "yes", "y", "ja", "x", "on")
        if typ == "int_list":
            return to_int_list(v) or None
        if typ == "lower":
            return v.lower()
        if typ == "upper":
            return v.upper()
        if typ == "speed":
            return to_mbps(v)
        if typ == "mac":
            return to_mac(v)
        if typ == "service":
            v = re.sub(r"\s+", " ", v.lower())
            m = re.match(r"(tcp|udp|sctp)\s*[/: ]\s*(.+)$", v)
            return f"{m.group(1)}/{re.sub(r'[ ]', '', m.group(2))}" if m else v.replace("ip any", "any")
        if typ == "ip":
            return str(ipaddress.ip_interface(v.split()[0]).ip)
        if typ == "cidr":
            return str(ipaddress.ip_network(v, strict=False))
    except (ValueError, IndexError):
        return None
    return v


_ALIAS_CACHE = {}


def norm_interface(name, cfg):
    """'GigabitEthernet 1/0/1' / 'gig1/0/1' / 'G1/0/1' -> 'Gi1/0/1' (per interfaces.aliases)."""
    name = re.sub(r"\s+", "", name)
    ic = cfg.get("interfaces") or {}
    if not ic.get("normalize", True):
        return name
    amap = _ALIAS_CACHE.get(id(ic))
    if amap is None:
        amap = {a.lower(): canon for canon, al in (ic.get("aliases") or {}).items() for a in al}
        _ALIAS_CACHE[id(ic)] = amap
    m = re.match(r"([A-Za-z-]*[A-Za-z])-?(\d.*)$", name)
    if not m:
        return name
    prefix, rest = m.group(1), m.group(2)
    if re.fullmatch(r"(?i)(ge|xe|et|fe|mge)", prefix) and name[len(prefix):len(prefix) + 1] == "-":
        return name.lower()                      # Juniper ge-0/0/1 stays as written
    if "/" not in name and re.fullmatch(r"(?i)(eth|ens|enp|eno|em|bond|br|e|port|wan|lan|dmz|nic|vmnic|vmk|swp|igb|ixl?|bge)", prefix):
        return name if name != name.upper() else name.lower()      # host / appliance port names (eth0, e0a, port1) stay as written
    return amap.get(prefix.lower(), prefix) + rest


def expand_interfaces(name):
    """'Gi3/0-1' -> ['Gi3/0', 'Gi3/1'] (member ranges of a bundle)."""
    m = re.fullmatch(r"(.*?)(\d+)-(\d+)", name)
    if m and not name.lower().startswith(("ge-", "xe-", "et-", "fe-")):
        a, b = int(m.group(2)), int(m.group(3))
        if a < b <= a + 47:
            return [f"{m.group(1)}{i}" for i in range(a, b + 1)]
    return [name]


def interface_kind(name):
    n = name.lower()
    if re.match(r"(po|port-?channel|ae|bond|lag|be|bundle)", n):
        return "port-channel"
    if n.startswith(("lo",)):
        return "loopback"
    if n.startswith(("vlan", "irb", "bdi", "bvi")) or re.match(r"vl\d", n):
        return "svi"
    if n.startswith(("tu", "gre", "st0", "vti")):
        return "tunnel"
    if n.startswith(("mgmt", "fxp", "em0", "ma")):
        return "management"
    if re.search(r"\.\d+$", n):
        return "subinterface"
    return "physical"


def _prefix_to_cidr(val):
    """'10.20.x.x' / '10.20.30.*' -> '10.20.0.0/16' / '10.20.30.0/24'"""
    parts = val.strip(".").split(".")
    fixed = [p for p in parts if p.isdigit()]
    if len(parts) != 4 or not 1 <= len(fixed) <= 3 or any(int(p) > 255 for p in fixed):
        return None
    return ".".join(fixed + ["0"] * (4 - len(fixed))) + f"/{8 * len(fixed)}"


def partial_fits(partial, net):
    """Can '.254' sensibly be an address in this network? Returns 0 (no), 1 (assumed) or 2 (exact)."""
    n = ipaddress.ip_network(net, strict=False)
    if n.version != 4:
        return 0
    octs = len(partial.strip(".").split("."))
    need = -(-(32 - n.prefixlen) // 8)           # host octets of the network, rounded up
    if octs >= need:
        return 2
    return 1 if octs == 1 and n.prefixlen >= 22 else 0


def resolve_partial(partial, networks):
    """'.254' + 10.1.2.0/24 -> 10.1.2.254. Returns (ip, network) or (None, None)."""
    octs = [int(o) for o in partial.strip(".").split(".")]
    for net in networks:
        try:
            n = ipaddress.IPv4Network(net, strict=False)
        except ValueError:
            continue
        base = list(n.network_address.packed)
        base[4 - len(octs):] = octs
        ip = ipaddress.IPv4Address(bytes(base))
        if ip in n:
            return str(ip), str(n)
    return None, None


def most_specific(ip, networks):
    best = None
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    for net in networks:
        try:
            n = ipaddress.ip_network(net, strict=False)
        except ValueError:
            continue
        if n.version == addr.version and addr in n and (best is None or n.prefixlen > best.prefixlen):
            best = n
    return str(best) if best else None


# ------------------------------------------------------------------ extraction
def _addr(ex, line, color, **kw):
    a = {"ip": None, "partial": None, "prefixlen": None, "network": None, "interface": None, "vlan": None,
         "label": None, "color": color or None, "line": line, "virtual": None}
    a.update(kw)
    ex.addrs.append(a)
    return a


def _plain_v4(val):
    """'10.01.02.0/24' -> '10.1.2.0/24': padded octets are common in drawings, but no valid notation."""
    return re.sub(r"(?<!\d)0+(?=\d)", "", val) if re.match(r"\d+(\.\d+){3}(?![\d.:])", val) else val


def _norm(ex, kind, val, cfg, line, color):
    """Normalise one match into ex; returns a list of 'things' found on the line, or False if rejected."""
    val = val.strip()
    if kind in ("cidr", "prefix"):
        if kind == "prefix":
            val = _prefix_to_cidr(val) or ""
        val = re.sub(r"\s*/\s*", "/", val)
        m = re.match(r"(\S+)\s+(?:mask\s+)?(255\.\S+)$", val, re.I)
        if m:
            val = f"{m.group(1)}/{m.group(2)}"
        try:
            iface = ipaddress.ip_interface(_plain_v4(val))
        except ValueError:
            return False
        net = iface.network
        if net.prefixlen == net.max_prefixlen:
            ex.add("ips", str(iface.ip))
            ex.kinds.add("ip")
            return [("addr", _addr(ex, line, color, ip=str(iface.ip), prefixlen=net.prefixlen))]
        ex.add("cidrs", str(net))
        if iface.ip != net.network_address:      # 10.1.1.1/24 is a host address AND tells us the subnet
            ex.add("ips", str(iface.ip))
            ex.kinds.add("ip")
            return [("addr", _addr(ex, line, color, ip=str(iface.ip), prefixlen=net.prefixlen, network=str(net)))]
        return [("net", str(net))]
    if kind in ("ip", "ip6", "vip", "gateway"):
        try:
            iface = ipaddress.ip_interface(_plain_v4(val))
        except ValueError:
            return False
        if kind == "ip6" and iface.version != 6:
            return False
        ip = str(iface.ip)
        if kind == "gateway":
            ex.add("gateways", ip)
            return []
        if kind == "ip6" and iface.network.prefixlen < 128 and iface.ip == iface.network.network_address:
            ex.add("cidrs", str(iface.network))
            return [("net", str(iface.network))]
        ex.add("vips" if kind == "vip" else "ips", ip)
        a = _addr(ex, line, color, ip=ip, virtual=True if kind == "vip" else None)
        if kind == "ip6" and iface.network.prefixlen < 128:
            a["prefixlen"], a["network"] = iface.network.prefixlen, str(iface.network)
            ex.add("cidrs", str(iface.network))
        return [("addr", a)]
    if kind == "partial":
        if any(int(o) > 255 for o in val.strip(".").split(".")):
            return False
        ex.add("partial_ips", val)
        return [("addr", _addr(ex, line, color, partial=val))]
    if kind == "interface":
        names = [norm_interface(n, cfg) for n in expand_interfaces(re.sub(r"\s+", "", val))]
        for n in names:
            ex.add("interfaces", n)
        return [("if", n) for n in names]
    return None


def field_for(key, cfg):
    """Config lookup: which typed field does this caption / Shape Data key mean?"""
    k = re.sub(r"\s+", " ", key.strip().strip(":").lower())
    for fk in cfg.get("field_keys") or []:
        if _rx(fk["key"]).search(k):
            return fk
    return None


_ADDR_TYPES = ("ip", "cidr")


def _balance(t):
    """Trimming punctuation must not leave half a bracket behind: 'Transportnetz (schwarz' -> '... (schwarz)'."""
    for o, c in ("()", "[]"):
        if t.count(o) > t.count(c):
            t += c * (t.count(o) - t.count(c))
        elif t.count(c) > t.count(o):
            t = o * (t.count(c) - t.count(o)) + t
    return t


_WORDS = re.compile(r"[(&/-]?[^\W\d_](?:[^\W\d_]|['’.&/()-])*(?: +(?:[&/-]|[(&/-]?[^\W\d_](?:[^\W\d_]|['’.&/()-])*))*")


def unwrap(lines):
    """One phrase written over several lines ("Azure Private \\nLink", "Load\\nbalancer") is one phrase again. Returns
    [(index of the first line, text)]. A break counts as a wrap only between lines of plain words, and only if the
    writer left a blank before it or the next line is a single word in lower case; "core-sw1 / Building 4" stays two lines."""
    out = []
    for i, ln in enumerate(lines):
        t = ln.strip()
        if out and t and _WORDS.fullmatch(t):
            first, prev, blank = out[-1]
            if _WORDS.fullmatch(prev) and len(prev) + len(t) < 60 and (blank or (t.islower() and t.isalpha() and len(t) > 2)):
                out[-1] = (first, f"{prev} {t}", ln[-1:] in (" ", "\u00a0"))
                continue
        out.append((i, t, ln[-1:] in (" ", "\u00a0")))
    return [(i, t) for i, t, _ in out]


def extract(text, cfg, colors=None):
    ex = Extracted()
    strip = cfg["naming"].get("strip", " ")
    off = set(cfg.get("disable_extractors") or [])
    kept_only = set()
    role_words = cfg["naming"].get("address_labels")
    lines = (text or "").split("\n")
    for li, line in (unwrap(lines) if cfg["naming"].get("join_wrapped_lines", True) else enumerate(x.strip() for x in lines)):
        if not line:
            continue
        color = colors[li] if colors and li < len(colors) else None
        # ---- "Key: value" lines with a known key become typed fields
        key_label = None
        kv = re.match(r"^([A-Za-z][\w /.#-]{0,28}?)\s*[:=]\s*(\S.*)$", line)
        if kv:
            fk = field_for(kv.group(1), cfg)
            if fk:
                if fk.get("type") in _ADDR_TYPES or fk.get("address"):
                    key_label, line = fk["field"], kv.group(2)      # the address patterns below do the parsing
                else:
                    v = convert(kv.group(2), fk.get("type"))
                    if v is not None:
                        ex.fields.setdefault(fk["field"], v)
                        if fk["field"] == "name":
                            ex.residual.insert(0, str(v))
                        ex.kinds.add("field")
                        continue
        spans, things = [], []
        for e in cfg["extractors"]:
            if e["name"] in off:
                continue
            kind = e.get("kind", e["name"])
            for m in _rx(e["pattern"]).finditer(line):
                s, t = m.span()
                if any(s < b and a < t for a, b, _ in spans):
                    continue
                val = m.group(1) if m.groups() and m.group(1) is not None else m.group(0)
                found = _norm(ex, kind, val, cfg, li, color)
                if found is False:
                    continue
                if kind == "prefix":            # "172.16.1.x /30": a pool, and the size of the subnets taken from it
                    mp = _rx(r"\s*/\s*(\d{1,2})\b").match(line, t)
                    pool = _prefix_to_cidr(val)
                    if mp and pool and int(pool.split("/")[1]) < int(mp.group(1)) <= 32:
                        ex.member_prefix[pool] = int(mp.group(1))
                        t = mp.end()
                if found is None:
                    v = convert(val, e.get("type"))
                    if v is None:
                        continue
                    for item in (v if isinstance(v, list) else [v]):
                        ex.add(e.get("property", kind), item)
                    found = [(kind, x) for x in (v if isinstance(v, list) else [v])]
                for k2, v2 in (e.get("set") or {}).items():          # static extras, e.g. vendor of a model number
                    ex.fields.setdefault(k2, v2)
                things += found
                ex.kinds.add(kind)
                spans.append((s, t, bool(e.get("keep_in_name"))))
        rest, pos, own = "", 0, ""
        for s, t, keep in sorted(spans):
            rest += line[pos:s] + (line[s:t] if keep else " ")
            own += line[pos:s] + " "
            pos = t
        own += line[pos:]
        rest = _balance(re.sub(r"\s+", " ", rest + line[pos:]).strip(strip))
        own = _balance(re.sub(r"\s+", " ", own).strip(strip))

        # ---- what does this line say about its address(es)?
        addrs = [v for k, v in things if k == "addr"]
        ifs = [v for k, v in things if k == "if"]
        vlans = [v for k, v in things if k == "vlan"]
        nets = [v for k, v in things if k == "net"]
        label = None if key_label == "ip" else key_label       # "IP: 10.1.1.1" says nothing about the address's role
        if addrs:
            if not label and own and role_words and _rx(role_words).fullmatch(own):
                label, rest, own = own.lower(), "", ""           # "inside 10.0.0.1": a role word, not a name
        phys = [i for i in ifs if interface_kind(i) != "port-channel"]
        pcs = [i for i in ifs if interface_kind(i) == "port-channel"]
        if pcs and phys and not addrs:
            ex.lags.append({"name": pcs[0], "members": phys})
        for a in addrs:
            if len(ifs) == 1 or (len(ifs) > 1 and len(addrs) == 1 and not pcs):
                a["interface"] = ifs[0]
            elif pcs:
                a["interface"] = pcs[0]
            if len(vlans) == 1:
                a["vlan"] = vlans[0]
            a["label"] = label
            if key_label == "loopback" and not a["interface"]:
                num = re.search(r"\d+", kv.group(1))
                a["interface"] = f"Lo{num.group(0) if num else 0}"
                ex.add("interfaces", a["interface"])
            if label in ("vip", "hsrp", "vrrp", "glbp", "virtual"):
                a["virtual"] = True
                if a.get("ip"):
                    ex.props["ips"] = [i for i in ex.get("ips") if i != a["ip"]]
                    ex.add("vips", a["ip"])
            if key_label in ("mgmt_ip", "loopback", "router_id", "vip", "dns", "ip") and a.get("ip"):
                if key_label == "dns":
                    ex.add("dns_servers", a["ip"])
                elif key_label != "ip":
                    ex.fields.setdefault(key_label, a["ip"])
        if key_label == "gateway":
            for a in addrs:
                if a.get("ip"):
                    ex.add("gateways", a["ip"])
                    ex.props["ips"] = [i for i in ex.get("ips") if i != a["ip"]]
                elif a.get("partial"):
                    ex.props["partial_ips"] = [i for i in ex.get("partial_ips") if i != a["partial"]]
                ex.addrs.remove(a)
        if key_label == "netmask":
            for a in addrs:
                if a.get("ip"):
                    ex.add("masks", a["ip"])
                    ex.props["ips"] = [i for i in ex.get("ips") if i != a["ip"]]
                ex.addrs.remove(a)
        for n in nets:
            ex.net_notes.setdefault(n, (kv.group(1) + " " if kv and not key_label else "") + own)
        if len(vlans) == 1 and len(nets) == 1 and not addrs:
            name = re.sub(r"(?i)\bvlans?\s*[:#-]?\s*\d+\b", " ", rest)
            name = re.sub(r"\s+", " ", name).strip(strip)
            ex.vlan_nets.append({"vlan": vlans[0], "cidr": nets[0], "name": name, "color": color or None})
        if color and (nets or vlans):
            lc = ex.line_colors.setdefault(color, {"cidrs": [], "vlans": [], "text": own})
            lc["cidrs"] += [n for n in nets if n not in lc["cidrs"]]
            lc["vlans"] += [v for v in vlans if v not in lc["vlans"]]
        if rest and re.search(r"\w", rest):
            ex.residual.append(rest)
            if not re.search(r"\w", own):
                kept_only.add(rest)          # e.g. "Vlan10": worth keeping as text, but not a host name
    # "10.93.2.5" + next line "255.255.255.240": the mask tells us the subnet of that address
    if ex.get("masks") and ex.get("ips") and not ex.get("cidrs"):
        try:
            net = ipaddress.IPv4Interface(f"{ex.get('ips')[0]}/{ex.get('masks')[0]}").network
            ex.add("cidrs", str(net))
            for a in ex.addrs:
                if a.get("ip") == ex.get("ips")[0]:
                    a["prefixlen"], a["network"] = net.prefixlen, str(net)
        except ValueError:
            pass
    hp = cfg["naming"].get("hostname_pattern")
    kw = cfg["naming"].get("kind_words")
    cands = [r for r in ex.residual if hp and r not in kept_only and _rx(hp).search(r)]
    # "Kryptobox / kb-x", "Core Switch / csw01": a line that only says what kind of thing it is is not the name
    # when another line could be
    named = [r for r in cands if not (kw and _rx(kw).fullmatch(r.strip()))] or cands
    if named:
        ex.hostname = named[0]
        ex.kinds.add("hostname")
    if ex.residual and not ex.hostname:
        ex.kinds.add("text")
    return ex
