"""What the review page can change without anyone editing a file: settings, rules made from a correction,
switching rules off. Everything is kept in ONE ordinary config file (<out>/review_config.yaml) that the
command line uses as well, so what was clicked together can be reused, versioned and shared."""
from __future__ import annotations
import copy
import os
import re

from .rules import matches, validate

HEADER = ("# Written by the visio2graph review page. An ordinary config file:\n"
          "#   visio2graph convert <diagrams> -c review_config.yaml -o <out>\n"
          "# (convert and review pick it up by themselves when it lies in the output folder.)\n")

# The settings offered as form controls. path, label, kind, options, help.
SETTINGS = [
    ("Pages", "pages.exclude", "Skip pages whose name matches", "text", None,
     "A pattern (regular expression) on page names, e.g. ^(Cover|Legend|Rack .*)$ - for title pages, legends, rack views, floor plans."),
    ("Pages", "pages.include", "Convert only pages whose name matches", "text", None, "Empty = all pages."),
    ("Pages", "pages.background", "Background pages (title blocks shared by several pages)", "choice",
     {"separate": "convert like any page", "skip": "skip"}, ""),
    ("Devices", "merge.scope", "The same name means the same device", "choice",
     {"global": "in all files", "file": "within one file", "page": "never (every page on its own)"},
     "Several pages or files often show the same device. Narrow this if your pages show unrelated networks."),
    ("Devices", "merge.on_conflict", "Same name, but the pages contradict each other", "choice",
     {"split": "keep as separate devices", "merge": "join anyway"},
     "Contradiction = another serial number, loopback or management address, the same port with two addresses, or another address under the name."),
    ("Devices", "merge.by_ip", "Nameless devices with the same address are one device", "bool", None, ""),
    ("Devices", "merge.same_page", "Two shapes with the same name on one page are the same device", "bool", None,
     "Off: a name repeated on one page is treated as a caption (\"Access switch\")."),
    ("Addresses", "context.scope", "Address plans, VLAN tables and colour keys apply to", "choice",
     {"document": "all pages of the file", "page": "their own page only"},
     "Choose 'their own page only' when the pages of a file show different networks."),
    ("Addresses", "context.learn_color_keys", "Learn what text and line colours mean from coloured tables and legends", "bool", None, ""),
    ("Bubbles", "references.scope", "Bubbles with the same content are matched", "choice",
     {"auto": "within the page, lone ones across pages", "page": "within the page only", "file": "across the whole file", "global": "across all files"}, ""),
    ("Bubbles", "references.multi", "Three or more bubbles with the same content", "choice",
     {"mesh": "a link between every two devices", "star": "links from the device with the most bubbles", "segment": "one shared segment"}, ""),
    ("Bubbles", "references.case_sensitive", "Upper and lower case are different bubbles (a ≠ A)", "bool", None, ""),
    ("Bubbles", "references.adjacent_reach_rel", "A bubble belongs to a device within this many bubble sizes", "number", (0.2, 4.0, 0.1), ""),
    ("Lines", "edges.snap_tolerance_rel", "A line end this close to a symbol is attached to it (in symbol sizes)", "number", (0.05, 1.5, 0.05),
     "Raise it if many link ends stay open; lower it if lines attach to the wrong neighbour."),
    ("Lines", "edges.extend_loose_ends", "Extend lines that stop short towards the symbol they point at", "bool", None, ""),
    ("Lines", "edges.extend_reach_rel", "... up to this many symbol sizes", "number", (0.5, 6.0, 0.5), ""),
    ("Lines", "edges.snap_to_containers", "A line ending on the border of an area links to that area", "bool", None, ""),
    ("Lines", "edges.collapse_segment_to_switch", "A shared line with exactly one switch: everything on it plugs into that switch", "bool", None, ""),
    ("Texts", "labels.max_distance_rel", "A loose text belongs to something within this many symbol heights", "number", (0.3, 4.0, 0.1),
     "Raise it if captions stay unattached (orphan-text); lower it if texts are attached to the wrong thing."),
    ("Texts", "labels.learn_direction", "Learn per page whether captions sit below, above or beside their device", "bool", None, ""),
    ("Texts", "interfaces.normalize", "Write port names uniformly (GigabitEthernet1/0/1 → Gi1/0/1)", "bool", None, ""),
    ("Crypto gateways", "crypto.black_ports", "Interfaces towards the open (black) network", "int", (1, 8, 1), ""),
    ("Crypto gateways", "crypto.red_ports", "Interfaces towards protected (red) networks", "int", (1, 16, 1), ""),
    ("Crypto gateways", "crypto.propagate_domains", "Work out the red / black domain of every device", "bool", None, ""),
    ("Review", "review.confidence_below", "List devices and links below this confidence", "number", (0.0, 1.0, 0.05), ""),
    ("Graph view", "visualization.layout", "Graph view opens with", "choice",
     {"original": "positions as drawn", "force": "force-based", "hierarchical": "hierarchical", "weighted": "weight-based"}, ""),
    ("Graph view", "visualization.hierarchy", "Levels of the hierarchical layout", "choice",
     {"topology": "hops from the WAN / perimeter", "kind": "by kind of device"}, ""),
]
SECTIONS = {"role": "role_rules", "type": "type_rules", "link": "link_rules"}
_MISSING = object()


def get_path(d, path, default=None):
    for part in path.split("."):
        if not isinstance(d, dict) or part not in d:
            return default
        d = d[part]
    return d


def set_path(d, path, value):
    """value None removes the entry (= back to the default); empty sections are removed with it."""
    parts = path.split(".")
    stack = [d]
    for part in parts[:-1]:
        nxt = stack[-1].get(part)
        if not isinstance(nxt, dict):
            if value is None:
                return
            nxt = stack[-1][part] = {}
        stack.append(nxt)
    if value is None:
        stack[-1].pop(parts[-1], None)
        for i in range(len(stack) - 1, 0, -1):
            if not stack[i]:
                stack[i - 1].pop(parts[i - 1], None)
    else:
        stack[-1][parts[-1]] = value


def load_review_config(path):
    import yaml
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        d = yaml.safe_load(f)
    if d is None:
        return {}
    if not isinstance(d, dict):
        raise ValueError(f"{path} does not contain settings (expected 'key: value' lines)")
    return d


def dump_yaml(d):
    import yaml
    return HEADER + (yaml.safe_dump(d, sort_keys=False, allow_unicode=True, default_flow_style=False, width=140) if d else "{}\n")


def save_review_config(path, d):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(dump_yaml(d))
    os.replace(tmp, path)


def coerce(path, value):
    """Bring a value sent by the page into the type its setting has. Raises ValueError for nonsense."""
    spec = next((s for s in SETTINGS if s[1] == path), None)
    if spec is None:
        raise ValueError(f"unknown setting '{path}'")
    if value is None or value == "":
        return None
    kind, opt = spec[3], spec[4]
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if str(value).lower() in ("true", "false"):
            return str(value).lower() == "true"
        raise ValueError(f"{path}: expected yes / no")
    if kind == "text":
        try:
            re.compile(str(value))
        except re.error as e:
            raise ValueError(f"{path}: not a valid pattern ({e})") from e
        return str(value)
    if kind == "choice":
        if value not in opt:
            raise ValueError(f"{path}: '{value}' is not one of {', '.join(opt)}")
        return value
    x = float(value)
    if x != x or not opt[0] <= x <= opt[1]:
        raise ValueError(f"{path}: {value} is outside {opt[0]} … {opt[1]}")
    return int(round(x)) if kind == "int" else round(x, 4)


def check_rule(section, rule):
    if section not in SECTIONS:
        raise ValueError(f"unknown kind of rule '{section}'")
    if not isinstance(rule, dict) or not isinstance(rule.get("when"), dict) or not rule["when"] \
            or not isinstance(rule.get("set"), dict) or not rule["set"]:
        raise ValueError("a rule needs a condition ('when') and a result ('set')")
    problems = validate({SECTIONS[section]: [rule]})
    if problems:
        raise ValueError("; ".join(problems))
    need = {"role": "role", "type": "type", "link": None}[section]
    if need and not rule["set"].get(need):
        raise ValueError(f"the result of a {section} rule must set '{need}'")


def add_rule(rc, section, rule):
    check_rule(section, rule)
    key = SECTIONS[section] + "_prepend"
    rules = [r for r in rc.get(key) or [] if isinstance(r, dict)]
    used = {r.get("name") for k in SECTIONS.values() for r in rc.get(k + "_prepend") or [] if isinstance(r, dict)}
    base = re.sub(r"[^a-z0-9]+", "-", str(rule.get("name") or "my-rule").lower()).strip("-") or "my-rule"
    name, n = base, 2
    while name in used:
        name, n = f"{base}-{n}", n + 1
    rc[key] = [{"name": name, "when": rule["when"], "set": rule["set"]}] + rules     # newest first: it wins
    return name


def remove_rule(rc, name):
    hit = False
    for k in SECTIONS.values():
        key = k + "_prepend"
        if key in rc:
            keep = [r for r in rc[key] if not (isinstance(r, dict) and r.get("name") == name)]
            hit = hit or len(keep) != len(rc[key])
            if keep:
                rc[key] = keep
            else:
                del rc[key]
    if name in (rc.get("disable_rules") or []):
        rc["disable_rules"] = [n for n in rc["disable_rules"] if n != name]
        if not rc["disable_rules"]:
            del rc["disable_rules"]
    return hit


def toggle_rule(rc, name, enabled, base_disabled=()):
    cur = list(dict.fromkeys(list(rc.get("disable_rules") or base_disabled)))
    cur = [n for n in cur if n != name] if enabled else cur + [name]
    if cur or base_disabled:
        rc["disable_rules"] = cur
    else:
        rc.pop("disable_rules", None)


def link_feat(u):
    return getattr(u, "link_feat", None) or u.feat


def preview(res, section, when, result):
    """Which shapes a rule would catch, and for how many of them it would change something."""
    keys, change, pages = [], 0, set()
    field = "role" if section == "role" else "type"
    for doc, page, units in res.pages:
        for u in units:
            if getattr(u, "virtual", False):
                continue
            if section == "link":
                if u.role != "edge":
                    continue
                feat = link_feat(u)
            elif section == "type":
                if u.role not in ("node", "container", "bus"):
                    continue
                feat = u.feat
            else:
                feat = u.feat
            if matches(when, feat):
                keys.append(u.key)
                pages.add((doc.name, page.index))
                if result.get(field) and getattr(u, field) != result[field]:
                    change += 1
    return {"count": len(keys), "change": change, "pages": len(pages), "keys": keys[:2000]}


def describe(cfg, rc, res, rc_path, base_cfg):
    """Everything the page needs to show settings and rules."""
    from .config import load_config
    defaults = load_config()
    settings = []
    for group, path, label, kind, opt, help_ in SETTINGS:
        val, dflt = get_path(cfg, path), get_path(defaults, path)
        settings.append({"group": group, "path": path, "label": label, "kind": kind, "help": help_, "value": val, "default": dflt,
                         "options": opt if kind == "choice" else None, "range": list(opt) if kind in ("number", "int") else None,
                         "mine": get_path(rc, path, _MISSING) is not _MISSING,
                         "from_file": get_path(rc, path, _MISSING) is _MISSING and val != dflt})
    hits = {"role": {}, "type": {}, "link": {}}
    for _, _, units in res.pages:
        for u in units:
            if getattr(u, "virtual", False):
                continue
            hits["role"][u.rule] = hits["role"].get(u.rule, 0) + 1
            if u.role == "edge":
                hits["link"][u.type_rule] = hits["link"].get(u.type_rule, 0) + 1
            elif u.type_rule:
                hits["type"][u.type_rule] = hits["type"].get(u.type_rule, 0) + 1
    mine = {r.get("name") for k in SECTIONS.values() for r in rc.get(k + "_prepend") or [] if isinstance(r, dict)}
    disabled = set(cfg.get("disable_rules") or [])
    rules = []
    for section, key in SECTIONS.items():
        for r in cfg.get(key) or []:
            name = r.get("name") or ""
            rules.append({"section": section, "name": name, "when": r.get("when"), "set": r.get("set"), "mine": name in mine,
                          "hits": hits[section].get(name, 0), "enabled": name not in disabled})
    return {"settings": settings, "rules": rules, "yaml": dump_yaml(rc), "path": rc_path,
            "color_keys": copy.deepcopy(rc.get("color_keys_append") or [])}
