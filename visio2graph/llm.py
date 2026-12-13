"""Optional LLM fallback. Only items the rules could not settle are sent, as compact
JSON (never the whole diagram), and the answers come back as overrides marked
source=llm, so they are visible, cached and overridable in the review UI.

Provider contract (command / python): receive the request dict below, return
{"decisions": [{"id": ..., "type": ...} | {"id": ..., "attach_to": <candidate id>}
               | {"id": ..., "role": "ignore"}]}
"""
from __future__ import annotations
import importlib
import json
import os
import re
import shlex
import subprocess
import urllib.request

INSTRUCTIONS = (
    "You help convert network diagrams into structured data. For each item decide ONLY from the given "
    "facts. classify_device: return {id, type} with type from allowed_types, or 'unknown' if unsure. "
    "attach_text: return {id, attach_to} with the id of the candidate the text describes, or {id, role: "
    "'ignore'} if it is a title/note. Reply with JSON only: {\"decisions\": [...]}.")


def collect(pages, cfg):
    items, by_key = [], {}
    for doc, page, units in pages:
        for u in units:
            by_key[u.key] = u
    for doc, page, units in pages:
        neigh = {}
        for e in units:
            if e.role == "edge" and all(i["unit"] is not None for i in e.ends.values()):
                a, b = e.ends["a"]["unit"], e.ends["b"]["unit"]
                neigh.setdefault(a.key, []).append(b)
                neigh.setdefault(b.key, []).append(a)
        for u in units:
            if u.role == "node" and u.type == "unknown" and u.source != "user":
                items.append({"id": u.key, "task": "classify_device", "master": u.s.master, "name": u.name,
                              "text": u.text[:300], "shape_data": u.props, "page": page.name,
                              "links": len(neigh.get(u.key, [])),
                              "neighbors": [{"name": n.name, "type": n.type} for n in neigh.get(u.key, [])[:8]]})
            elif u.role == "label" and u.source != "user" and any(
                    r["kind"] in ("ambiguous-label", "orphan-text") for r in u.review) and getattr(u, "cands", None):
                items.append({"id": u.key, "task": "attach_text", "text": u.text[:300], "page": page.name,
                              "candidates": [{"id": k + (f":{end}" if end else ""), "kind": kind, "distance": d,
                                              "name": by_key[k].display(), "type": by_key[k].type}
                                             for k, kind, end, d in u.cands]})
    return items[: cfg["llm"].get("max_items", 200)]


def _call(request, lc):
    provider = lc.get("provider", "command")
    if provider == "command":
        if not lc.get("command"):
            raise RuntimeError("llm.command is empty")
        p = subprocess.run(shlex.split(lc["command"]), input=json.dumps(request), capture_output=True, text=True,
                           timeout=lc.get("timeout", 300))
        if p.returncode:
            raise RuntimeError(f"llm command failed: {p.stderr.strip()[:300]}")
        return _parse(p.stdout)
    if provider == "python":
        mod, _, fn = lc["python"].partition(":")
        return getattr(importlib.import_module(mod), fn)(request)
    if provider == "anthropic":
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key or not lc.get("model"):
            raise RuntimeError("provider 'anthropic' needs llm.model and the ANTHROPIC_API_KEY environment variable")
        body = {"model": lc["model"], "max_tokens": 4096, "system": INSTRUCTIONS,
                "messages": [{"role": "user", "content": json.dumps(request, ensure_ascii=False)}]}
        req = urllib.request.Request(lc.get("url", "https://api.anthropic.com/v1/messages"),
                                     data=json.dumps(body).encode(),
                                     headers={"content-type": "application/json", "x-api-key": key,
                                              "anthropic-version": "2023-06-01"})
        with urllib.request.urlopen(req, timeout=lc.get("timeout", 300)) as r:
            data = json.load(r)
        return _parse("".join(b.get("text", "") for b in data.get("content", [])))
    raise RuntimeError(f"unknown llm.provider '{provider}'")


def _parse(text):
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0)) if m else {"decisions": []}


def consult(pages, cfg, cache_path=None):
    """Returns (overrides, log)."""
    lc = cfg.get("llm", {})
    cache = {}
    if cache_path and os.path.exists(cache_path):
        with open(cache_path, encoding="utf-8") as f:
            cache = json.load(f)
    items = [i for i in collect(pages, cfg) if i["id"] not in cache]
    log = [f"{len(items)} item(s) sent to the LLM, {len(cache)} cached"]
    if items:
        allowed = sorted({r["set"]["type"] for r in cfg["type_rules"] if r.get("set", {}).get("type")})
        try:
            answer = _call({"instructions": INSTRUCTIONS, "allowed_types": allowed, "items": items}, lc)
        except Exception as e:
            log.append(f"LLM call failed, continuing with rules only: {e}")
            answer = {"decisions": []}
        valid = {i["id"]: i for i in items}
        for d in answer.get("decisions", []):
            item = valid.get(d.get("id"))
            if item is None:
                continue
            ov = {"source": "llm", "confidence": lc.get("confidence", 0.7)}
            if item["task"] == "classify_device" and d.get("type") in allowed:
                ov["type"] = d["type"]
            elif item["task"] == "attach_text" and d.get("attach_to") in {c["id"] for c in item["candidates"]}:
                ov["attach_to"] = d["attach_to"]
            elif d.get("role") == "ignore":
                ov["ignore"] = True
            else:
                continue        # anything outside the offered choices is discarded
            cache[item["id"]] = ov
        log.append(f"{sum(1 for i in items if i['id'] in cache)} decision(s) accepted")
        if cache_path:
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump(cache, f, indent=1)
    return cache, log
