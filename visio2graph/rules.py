"""Tiny declarative rule engine used for roles, types and link kinds."""
from __future__ import annotations
import re
from functools import lru_cache

_OPS = {"gt", "gte", "lt", "lte", "eq", "in", "regex"}


@lru_cache(maxsize=4096)
def _rx(pattern):
    return re.compile(pattern, re.I | re.S)


def _test(val, spec):
    if isinstance(spec, bool):
        return bool(val) == spec
    if isinstance(spec, (int, float)):
        try:
            return abs(float(val) - spec) < 1e-9
        except (TypeError, ValueError):
            return False
    if isinstance(spec, str):
        if isinstance(val, (list, tuple, set)):
            return any(_rx(spec).search(str(v)) for v in val)
        if isinstance(val, dict):
            return any(_rx(spec).search(str(v)) for v in val)
        return bool(_rx(spec).search("" if val is None else str(val)))
    if isinstance(spec, list):
        return any(_test(val, s) for s in spec)
    if isinstance(spec, dict):
        if spec and set(spec) <= _OPS:
            for op, ref in spec.items():
                if op == "in":
                    ok = val in ref
                elif op == "regex":
                    ok = _test(val, str(ref))
                else:
                    try:
                        v = float(val)
                    except (TypeError, ValueError):
                        return False
                    ok = {"gt": v > ref, "gte": v >= ref, "lt": v < ref, "lte": v <= ref,
                          "eq": abs(v - ref) < 1e-9}[op]
                if not ok:
                    return False
            return True
        if isinstance(val, dict):       # {"key regex": "value regex"}
            return all(any(_rx(str(k)).search(str(pk)) and _test(pv, v) for pk, pv in val.items())
                       for k, v in spec.items())
        return False
    return False


def matches(cond, feat):
    for k, v in (cond or {}).items():
        if k == "all":
            ok = all(matches(c, feat) for c in v)
        elif k == "any":
            ok = any(matches(c, feat) for c in v)
        elif k == "not":
            ok = not matches(v, feat)
        else:
            ok = _test(feat.get(k), v)
        if not ok:
            return False
    return True


def first_match(rules, feat, disabled=()):
    for i, rule in enumerate(rules or []):
        if rule.get("name") in disabled:
            continue
        if matches(rule.get("when"), feat):
            return rule, rule.get("name") or f"rule#{i + 1}"
    return None, ""


def validate(cfg):
    """Return a list of problems: bad regexes, rules without 'set', words a setting does not know."""
    from .gui import SETTINGS
    problems = []
    for _, path, _, kind, options, _ in SETTINGS:
        section, key = path.split(".")
        val = (cfg.get(section) or {}).get(key) if isinstance(cfg.get(section), dict) else None
        if kind == "choice" and val is not None and (not isinstance(val, str) or val not in options):
            problems.append(f"{path}: '{val}' is not one of {', '.join(options)}")

    def walk(cond, where):
        if cond is not None and not isinstance(cond, dict):
            problems.append(f"{where}: 'when' must be a set of 'feature: test' pairs")
            return
        for k, v in (cond or {}).items():
            if k in ("all", "any"):
                if not isinstance(v, list):
                    problems.append(f"{where}: '{k}' needs a list of conditions")
                    continue
                for c in v:
                    walk(c, where)
            elif k == "not":
                walk(v, where)
            else:
                for s in (v if isinstance(v, list) else [v]):
                    if isinstance(s, str):
                        try:
                            re.compile(s)
                        except re.error as e:
                            problems.append(f"{where}: bad regex for '{k}': {e}")
    for key in ("role_rules", "type_rules", "link_rules"):
        if cfg.get(key) is not None and not isinstance(cfg[key], list):
            problems.append(f"{key}: must be a list of rules")
            continue
        for i, rule in enumerate(cfg.get(key) or []):
            if not isinstance(rule, dict):
                problems.append(f"{key}[{i}]: a rule must have 'when' and 'set'")
                continue
            where = f"{key}[{i}] {rule.get('name', '')}"
            if not isinstance(rule.get("set"), dict):
                problems.append(f"{where}: missing 'set'")
            walk(rule.get("when"), where)
    for i, ex in enumerate(cfg.get("extractors") or []):
        try:
            re.compile(ex["pattern"])
        except (re.error, KeyError, TypeError) as e:
            problems.append(f"extractors[{i}]: {e}")
    return problems
