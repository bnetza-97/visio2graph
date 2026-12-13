"""Static HTML report and the local review server (stdlib only)."""
from __future__ import annotations
import json
import os
import copy
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import gui

_HERE = os.path.dirname(__file__)


def _viewer():
    with open(os.path.join(_HERE, "viewer.html"), encoding="utf-8") as f:
        return f.read()


def render_report(state):
    data = json.dumps(state, ensure_ascii=False).replace("</", "<\\/").replace("<!--", "<\\!--").replace("<script", "<\\script")
    return _viewer().replace("/*__DATA__*/", f"window.DATA = {data};")


class ReviewApp:
    """Keeps parsed documents in memory; every re-run reloads config + corrections.

    Two files in the output folder hold everything a user changes in the page:
      overrides.json       corrections of single shapes
      review_config.yaml   settings and rules (an ordinary config file, see gui.py)"""

    def __init__(self, paths, config_paths, outdir, use_llm=None, link_data=None):
        self.paths, self.config_paths, self.outdir, self.use_llm = paths, config_paths, outdir, use_llm
        self.link_data = link_data or []
        self.ov_path = os.path.join(outdir, "overrides.json")
        self.rc_path = os.path.join(outdir, "review_config.yaml")
        self.config_paths = [p for p in self.config_paths if os.path.abspath(p) != os.path.abspath(self.rc_path)]
        self.token = secrets.token_urlsafe(18)
        self.docs = None
        self.res = self.cfg = None
        self.lock = threading.RLock()
        self.state = None
        os.makedirs(outdir, exist_ok=True)
        self.rerun()

    def overrides(self):
        from .app import load_overrides
        return load_overrides(self.ov_path)

    def _config(self):
        from .config import load_config, merge
        from .rules import validate
        base = load_config(*self.config_paths)
        rc = gui.load_review_config(self.rc_path)
        from .config import check_keys
        problems = check_keys(rc, base)
        if problems:
            raise ValueError("Configuration problems: " + "; ".join(problems))
        cfg = merge(base, rc)
        problems = validate(cfg)
        if problems:
            raise ValueError("Configuration problems: " + "; ".join(problems))
        cfg["link_data"] = list(cfg.get("link_data") or []) + self.link_data
        return cfg, rc, base

    def rerun(self):
        from .app import run, write_outputs
        with self.lock:
            cfg, rc, base = self._config()
            ov = self.overrides()
            res = run(self.paths, cfg, ov, self.outdir, self.use_llm, docs=self.docs)
            self.docs, self.res, self.cfg = res.docs, res, cfg
            state = write_outputs(res, cfg, self.outdir)
            state["overrides"] = ov
            state["accepted"] = getattr(res, "accepted", 0)
            state["gui"] = gui.describe(cfg, rc, res, self.rc_path, base)
            self.state = state
            return state

    def set_override(self, key, patch, patches=None):
        """One correction (key, patch) or several at once (patches = {key: patch}); patch None removes it."""
        with self.lock:
            ov = self.overrides()
            todo = dict(patches or {})
            if key is not None:
                todo[key] = patch
            for key, patch in todo.items():
                if patch is None:
                    ov.pop(key, None)
                    continue
                if not isinstance(patch, dict):
                    raise ValueError("a correction must be a set of fields")
                cur = ov.get(key, {})
                for k, v in patch.items():
                    if v in (None, "", {}, False):
                        cur.pop(k, None)
                    else:
                        cur[k] = v
                if cur:
                    ov[key] = cur
                else:
                    ov.pop(key, None)
            tmp = self.ov_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(ov, f, indent=1, ensure_ascii=False)
            os.replace(tmp, self.ov_path)
            return self.rerun()

    # ---- settings and rules: change the saved config, re-run; if that fails, put the old file back
    def _change(self, fn):
        with self.lock:
            old = gui.load_review_config(self.rc_path)
            rc = copy.deepcopy(old)
            fn(rc)
            gui.save_review_config(self.rc_path, rc)
            try:
                return self.rerun()
            except Exception:
                gui.save_review_config(self.rc_path, old)
                self.rerun()
                raise

    def set_config(self, changes):
        if not isinstance(changes, dict) or not changes:
            raise ValueError("nothing to change")
        vals = {path: gui.coerce(path, v) for path, v in changes.items()}
        return self._change(lambda rc: [gui.set_path(rc, p, v) for p, v in vals.items()])

    def rule(self, action, section=None, rule=None, name=None, enabled=True):
        if action == "add":
            gui.check_rule(section, rule)
            return self._change(lambda rc: gui.add_rule(rc, section, rule))
        if action == "remove":
            return self._change(lambda rc: gui.remove_rule(rc, name))
        if action == "toggle":
            base = list(self._config()[2].get("disable_rules") or [])
            return self._change(lambda rc: gui.toggle_rule(rc, name, bool(enabled), base))
        raise ValueError(f"unknown action '{action}'")

    def color_key(self, entry=None, index=None):
        if entry is not None:
            col, on, st = str(entry.get("color", "")).lower(), entry.get("on"), entry.get("set")
            if not re.fullmatch(r"#[0-9a-f]{6}", col) or on not in ("text", "line") or not isinstance(st, dict) or not st:
                raise ValueError("a colour key needs a colour (#rrggbb), 'text' or 'line', and what it means")
            return self._change(lambda rc: rc.setdefault("color_keys_append", []).append({"color": col, "on": on, "set": st}))

        def drop(rc):
            keys = rc.get("color_keys_append") or []
            if isinstance(index, int) and 0 <= index < len(keys):
                keys.pop(index)
            if not keys:
                rc.pop("color_keys_append", None)
        return self._change(drop)

    def set_yaml(self, text):
        import yaml
        try:
            d = yaml.safe_load(text or "") or {}
        except yaml.YAMLError as e:
            raise ValueError(f"not valid YAML: {e}") from e
        if not isinstance(d, dict):
            raise ValueError("expected 'key: value' sections")

        def replace(rc):
            rc.clear()
            rc.update(d)
        return self._change(replace)

    def preview(self, section, when, result):
        rule = {"name": "preview", "when": when, "set": result or {}}
        gui.check_rule(section, rule)
        with self.lock:
            return gui.preview(self.res, section, when, result or {})


def make_server(app, host="127.0.0.1", port=8765):
    local = host in ("127.0.0.1", "localhost", "::1")

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def _host_ok(self):
            # bound to this computer only: refuse requests that reached us under another host name
            h = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
            return not local or h in ("127.0.0.1", "localhost", "::1")

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, "forbidden", "text/plain")
            if self.path in ("/", "/index.html"):
                self._send(200, _viewer().replace("/*__DATA__*/", f"window.TOKEN = {json.dumps(app.token)};"), "text/html")
            elif self.path == "/api/state":
                self._send(200, json.dumps(app.state, ensure_ascii=False))
            elif self.path == "/api/review_config.yaml":
                self._send(200, (app.state.get("gui") or {}).get("yaml", ""), "text/yaml")
            else:
                self._send(404, "{}")

        def do_POST(self):
            # changes are only accepted from the page this server handed out itself
            if not self._host_ok() or not secrets.compare_digest(self.headers.get("X-V2G-Token") or "", app.token):
                return self._send(403, "This page is out of date. Reload it.", "text/plain")
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("expected a JSON object")
                if self.path == "/api/override":
                    if isinstance(body.get("patches"), dict):
                        out = app.set_override(None, None, body["patches"])
                    else:
                        out = app.set_override(str(body["key"]), body.get("patch"))
                elif self.path == "/api/rerun":
                    out = app.rerun()
                elif self.path == "/api/config":
                    out = app.set_config(body.get("set"))
                elif self.path == "/api/rule":
                    out = app.rule(body.get("action"), body.get("section"), body.get("rule"), body.get("name"), body.get("enabled", True))
                elif self.path == "/api/colorkey":
                    out = app.color_key(body.get("entry"), body.get("index"))
                elif self.path == "/api/yaml":
                    out = app.set_yaml(body.get("text"))
                elif self.path == "/api/preview":
                    out = app.preview(body.get("section"), body.get("when"), body.get("set"))
                else:
                    return self._send(404, "{}")
                self._send(200, json.dumps(out, ensure_ascii=False))
            except (ValueError, KeyError, TypeError) as e:          # something the user can fix
                self._send(400, str(e) if not isinstance(e, KeyError) else f"missing field {e}", "text/plain")
            except SystemExit as e:
                self._send(400, str(e), "text/plain")
            except Exception as e:
                self._send(500, f"{type(e).__name__}: {e}", "text/plain")

    return ThreadingHTTPServer((host, port), H)
