from __future__ import annotations
import copy
import json
import os

DEFAULT_PATH = os.path.join(os.path.dirname(__file__), "default_config.yaml")


def _load(path):
    with open(path, encoding="utf-8") as f:
        if path.lower().endswith(".json"):
            return json.load(f) or {}
        import yaml
        return yaml.safe_load(f) or {}


def merge(base, extra):
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if not isinstance(k, str):
            out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
            continue
        if k.endswith("_prepend") and isinstance(v, list):
            out[k[:-8]] = list(v) + list(out.get(k[:-8], []))
        elif k.endswith("_append") and isinstance(v, list):
            out[k[:-7]] = list(out.get(k[:-7], [])) + list(v)
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def check_keys(extra, cfg):
    """A misspelt section would be ignored silently - say so instead."""
    problems = []
    for k, v in extra.items():
        base = k[:-8] if str(k).endswith("_prepend") else k[:-7] if str(k).endswith("_append") else k
        if base not in cfg:
            import difflib
            near = difflib.get_close_matches(str(base), [str(x) for x in cfg], 1)
            problems.append(f"unknown section '{k}'" + (f" (did you mean '{near[0]}'?)" if near else ""))
        elif base != k and not isinstance(v, list):
            problems.append(f"'{k}' must be a list")
        elif base != k and not isinstance(cfg[base], list):
            problems.append(f"'{k}': '{base}' is not a list, nothing can be added to it")
        elif isinstance(cfg[base], list) and v is not None and not isinstance(v, list):
            problems.append(f"'{k}' must be a list")
        elif isinstance(cfg[base], dict) and v is not None and not isinstance(v, dict):
            problems.append(f"'{k}' must be a section with 'key: value' lines")
    return problems


def load_config(*paths):
    cfg = _load(DEFAULT_PATH)
    for p in paths:
        if p:
            extra = _load(p)
            if not isinstance(extra, dict):
                raise ValueError(f"{p} is not a config file (expected 'key: value' sections, got {type(extra).__name__})")
            problems = check_keys(extra, cfg)
            if problems:
                raise ValueError(f"{p}: " + "; ".join(problems))
            cfg = merge(cfg, extra)
    return cfg
