"""The app's HTTP server: standard library only, bound to 127.0.0.1, every API call needs the session token.

Security: only this PC can connect (127.0.0.1). The Host header must be 127.0.0.1 or localhost (against DNS
rebinding). Every /api call needs the X-AI-Rules-Token header, which only the page opened from the printed
link knows. The app never touches Claude or Codex credentials: only the official CLIs, started by the
runner, talk to the providers.
"""
from __future__ import annotations

import json
import mimetypes
import re
import secrets
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import projects, settings

STATIC = Path(__file__).resolve().parent / "static"
ROUTES: list[tuple[str, re.Pattern, object]] = []


def route(method: str, pattern: str):
    def wrap(fn):
        ROUTES.append((method, re.compile("^" + pattern + "$"), fn))
        return fn
    return wrap


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class App:
    """Shared state for request handlers (one per server). Later stages attach chats, runs and the hub here."""

    def __init__(self, token: str | None = None, claude_cmd: list[str] | None = None, brain_factory=None,
                 oneshot_args: list[str] | None = None, codex_cmd: list[str] | None = None):
        from .approvals import Approvals
        from .chat import ChatManager
        from .runs import Runs
        self.token = token or secrets.token_urlsafe(24)
        # The permission hook runs inside the agent's environment, where the agent's own commands can read it.
        # So it gets a separate key that can only *ask* for approval (/api/hook/permission), never answer.
        self.hook_token = secrets.token_urlsafe(24)
        self.lock = threading.Lock()
        self.extensions: dict = {}  # name -> object, for the run and rules stages
        self.url_ref: dict = {}  # {"url": "http://127.0.0.1:<port>"} once listening (the permission hook calls it)
        self.approvals = Approvals()
        self.chats = ChatManager(self.url_ref, self.hook_token, self.approvals, claude_cmd=claude_cmd,
                                 brain_factory=brain_factory or default_brain, codex_cmd=codex_cmd)
        self.runs = Runs(brain_factory=brain_factory or default_brain, extra_args=oneshot_args)

    def version(self) -> str:
        import sys
        sys.path.insert(0, str(projects.PKG / "scripts"))
        try:
            import install
            return install.version()
        except Exception:
            return "unknown"


def make_handler(app: App, port_ref: dict):
    class Handler(BaseHTTPRequestHandler):
        server_version = "helm-app"

        def log_message(self, fmt, *args):  # quiet: the console shows what matters
            pass

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0]
            return host in ("127.0.0.1", "localhost")

        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data):
            self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _static(self, rel: str):
            path = (STATIC / rel).resolve()
            if STATIC not in path.parents or not path.is_file():
                return self._json(404, {"error": "not found"})
            ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            self._send(200, path.read_bytes(), ctype + ("; charset=utf-8" if ctype.startswith("text/") or
                                                        ctype.endswith("javascript") else ""),
                       {"Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'"})

        def _dispatch(self, method: str):
            if not self._host_ok():
                return self._json(403, {"error": "this app only answers on 127.0.0.1 or localhost"})
            url = urlparse(self.path)
            if method == "GET" and not url.path.startswith("/api/"):
                if url.path in ("/", "/index.html"):
                    return self._static("index.html")
                if url.path.startswith("/static/"):
                    return self._static(url.path[len("/static/"):])
                return self._json(404, {"error": "not found"})
            expected = app.hook_token if url.path == "/api/hook/permission" else app.token
            if not secrets.compare_digest(self.headers.get("X-AI-Rules-Token", ""), expected):
                return self._json(401, {"error": "missing or wrong token: open the app from the link it printed"})
            body = {}
            if method in ("POST", "PUT", "DELETE"):
                length = int(self.headers.get("Content-Length") or 0)
                if length > 5_000_000:
                    return self._json(413, {"error": "request too large"})
                raw = self.rfile.read(length) if length else b""
                if raw:
                    if "application/json" not in (self.headers.get("Content-Type") or ""):
                        return self._json(415, {"error": "send JSON"})
                    try:
                        body = json.loads(raw)
                    except ValueError:
                        return self._json(400, {"error": "invalid JSON"})
            query = {k: v[-1] for k, v in parse_qs(url.query).items()}
            for m, pattern, fn in ROUTES:
                match = pattern.match(url.path)
                if m == method and match:
                    try:
                        result = fn(app, body=body, query=query, handler=self, **match.groupdict())
                    except ApiError as e:
                        return self._json(e.status, {"error": str(e)})
                    except (projects.ProjectError, ValueError) as e:
                        return self._json(400, {"error": str(e)})
                    except Exception as e:  # never leak a stack trace to the page; keep it in the console
                        traceback.print_exc()
                        return self._json(500, {"error": f"internal error: {e}"})
                    if result is STREAMED:
                        return None
                    return self._json(200, result)
            return self._json(404, {"error": f"no {method} {url.path}"})

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_DELETE(self):
            self._dispatch("DELETE")

    return Handler


STREAMED = object()  # a route that wrote its own response returns this


# ------------------------------------------------------------------ routes: status, projects, settings

@route("GET", "/api/status")
def status(app, **_):
    import os
    import sys
    sys.path.insert(0, str(projects.PKG / "scripts"))
    cfg = store_cfg()
    return {"version": app.version(), "provider": (cfg.get("relay") or {}).get("provider") or "claude",
            "pid": os.getpid()}


def store_cfg() -> dict:
    from . import store
    return store.read_json(settings.config_path(), {})


@route("GET", "/api/projects")
def list_projects(app, **_):
    return {"projects": projects.all_projects()}


@route("GET", "/api/dashboard")
def dashboard(app, **_):
    out = []
    for p in projects.all_projects():
        item = dict(p)
        item["activity"] = projects.activity(p) if p["exists"] else {"oneshot": [], "army": []}
        out.append(item)
    return {"projects": out}


@route("POST", "/api/projects/new")
def new_project(app, body, **_):
    cfg = store_cfg()
    return {"project": projects.create(body.get("name", ""), body.get("parent", ""),
                                       body.get("profile") or cfg.get("profile") or "standard",
                                       body.get("client") or cfg.get("client") or "claude-code",
                                       body.get("description", ""))}


@route("GET", "/api/folders")
def folders(app, query, **_):
    return projects.list_folders(query.get("path") or "")


@route("POST", "/api/folders/new")
def make_folder(app, body, **_):
    return projects.new_folder(body.get("path", ""), body.get("name", ""))


@route("POST", "/api/projects/add")
def add_project(app, body, **_):
    cfg = store_cfg()
    return {"project": projects.add_existing(body.get("path", ""),
                                             body.get("profile") or cfg.get("profile") or "standard",
                                             body.get("client") or cfg.get("client") or "claude-code")}


@route("POST", r"/api/projects/(?P<pid>[0-9a-f]{10}|library)/open")
def open_project(app, pid, **_):
    from datetime import datetime
    if pid == "library":
        return {"project": _project(pid)}
    return {"project": projects.update(pid, last_opened=datetime.now().isoformat(timespec="seconds"))}


@route("POST", r"/api/projects/(?P<pid>[0-9a-f]{10})/forget")
def forget_project(app, pid, **_):
    projects.forget(pid)
    return {"ok": True}


@route("GET", "/api/settings")
def get_settings(app, **_):
    return {"settings": settings.read()}


@route("POST", "/api/settings")
def save_settings(app, body, **_):
    problems = settings.write(body.get("values") or {})
    if problems:
        raise ApiError(400, "; ".join(problems))
    return {"settings": settings.read()}


# ------------------------------------------------------------------ routes: chat (stage 2)

def default_brain(project):
    """The supervisor's tool-less calls (memory updates) on the configured provider, at the `low` level."""
    import sys
    sys.path.insert(0, str(projects.PKG))
    from runner import drivers as dv, effort as ef
    from runner.brain import Brain
    cfg = (store_cfg().get("relay") or {})
    # One provider (V1-25): the project's own client, else the configured one.
    provider = projects.provider_of(projects.by_path(project)) or cfg.get("provider") or "claude"
    driver = dv.make_driver(provider, cfg)
    driver.attempt_settings = ef.settings_for(getattr(driver, "kind", "claude"), "low", ef.profiles(cfg))
    from . import store
    return Brain({provider: driver}, [provider], store.home() / "brain")


def _project(pid: str) -> dict:
    if pid == "library":  # the rules and skills library: chats only (stage 4)
        from . import library
        return library.pseudo_project()
    p = projects.get(pid)
    if not p["exists"]:
        raise ApiError(404, f"the folder {p['path']} is missing")
    return p


PID = r"(?P<pid>[0-9a-f]{10}|library)"
CID = r"(?P<cid>[0-9A-Za-z-]{8,40})"


@route("GET", rf"/api/projects/{PID}/chats")
def list_chats(app, pid, **_):
    p = _project(pid)
    return {"chats": app.chats.list(Path(p["path"])), "project": p,
            "memory": app.chats.memory(Path(p["path"]))}


@route("POST", rf"/api/projects/{PID}/chats")
def new_chat(app, pid, body, **_):
    p = _project(pid)
    return {"chat": app.chats.create(Path(p["path"]), body.get("title", ""))}


@route("GET", rf"/api/projects/{PID}/chats/{CID}")
def chat_events(app, pid, cid, query, **_):
    p = _project(pid)
    c = app.chats.chat(Path(p["path"]), cid)
    key = f"{Path(p['path']).resolve()}|{cid}"
    return {"meta": c.meta(), "running": c.running, "events": c.events(int(query.get("after") or 0)),
            "approvals": app.approvals.pending(key)}


@route("POST", rf"/api/projects/{PID}/chats/{CID}/send")
def chat_send(app, pid, cid, body, **_):
    p = _project(pid)
    text = (body.get("text") or "").strip()
    if not text:
        raise ApiError(400, "write a message")

    def done(chat, final, failed):
        if p.get("needs_init") and not failed:
            projects.update(pid, needs_init=False)
        if p.get("library"):  # a rule or skill may have changed: bring the projects up to date
            from . import library
            results = library.sync()
            if results:
                chat.add("memory", text="Applied to your projects: " + ", ".join(
                    r["project"] + ("" if r["ok"] else " (failed: " + r["error"][-120:] + ")") for r in results))
    extra = ""
    if p.get("library"):  # the library has no install of its own: its chat gets the global reply style here
        from runner.style import rules as style_rules
        from . import library
        extra = style_rules(library.reply_style(None))
    app.chats.send(Path(p["path"]), p["name"], cid, text, on_done=done, system_extra=extra,
                   client=p.get("client") or "claude-code")
    return {"ok": True}


@route("POST", rf"/api/projects/{PID}/chats/{CID}/stop")
def chat_stop(app, pid, cid, **_):
    p = _project(pid)
    return {"stopped": app.chats.stop(Path(p["path"]), cid)}


@route("POST", "/api/hook/permission")
def hook_permission(app, body, **_):
    """The chat's PermissionRequest hook (permission_hook.py) waits here for your click."""
    chat_key = body.get("chat") or ""
    project_path, _, cid = chat_key.partition("|")

    def opened(item):
        try:
            app.chats.chat(Path(project_path), cid).add("approval", id=item["id"], tool=item["tool_name"],
                                                        summary=_summ(item["tool_name"], item["tool_input"]))
        except ValueError:
            pass
    decision = app.approvals.ask(chat_key, body.get("tool_name") or "?", body.get("tool_input"), on_open=opened)
    try:
        app.chats.chat(Path(project_path), cid).add("approved" if decision.get("behavior") == "allow" else "denied",
                                                    tool=body.get("tool_name"))
    except ValueError:
        pass
    return decision


def _summ(name, data):
    from .chat import _tool_summary
    return _tool_summary(name, data)


@route("POST", r"/api/approvals/(?P<aid>[0-9a-f]{12})")
def answer_approval(app, aid, body, **_):
    if not app.approvals.answer(aid, bool(body.get("allow"))):
        raise ApiError(404, "that request was already answered or has expired")
    return {"ok": True}


# ------------------------------------------------------------------ routes: one-shot runs and the hub (stage 3)

RID = r"(?P<rid>oneshot-[0-9]{8}-[0-9]{6}(?:-[0-9a-f]{4})?)"


@route("GET", rf"/api/projects/{PID}/runs")
def list_runs(app, pid, **_):
    p = _project(pid)
    from runner import oneshot as osm
    cfg = store_cfg()
    return {"runs": app.runs.list(Path(p["path"])), "project": p,
            "autonomy": ((cfg.get("relay") or {}).get("oneshot") or {}).get("autonomy") or osm.DEFAULT_AUTONOMY,
            "autonomies": list(osm.AUTONOMY)}


@route("POST", rf"/api/projects/{PID}/runs")
def start_run(app, pid, body, **_):
    p = _project(pid)
    return {"id": app.runs.start(Path(p["path"]), body.get("line", ""), body.get("autonomy") or "checkpoint")}


@route("GET", rf"/api/projects/{PID}/runs/{RID}")
def run_view(app, pid, rid, query, **_):
    p = _project(pid)
    return app.runs.view(Path(p["path"]), rid, int(query.get("after") or 0))


@route("POST", rf"/api/projects/{PID}/runs/{RID}/resume")
def run_resume(app, pid, rid, **_):
    app.runs.resume(Path(_project(pid)["path"]), rid)
    return {"ok": True}


@route("POST", rf"/api/projects/{PID}/runs/{RID}/stop")
def run_stop(app, pid, rid, **_):
    app.runs.stop(Path(_project(pid)["path"]), rid)
    return {"ok": True}


@route("POST", rf"/api/projects/{PID}/runs/{RID}/answer")
def run_answer(app, pid, rid, body, **_):
    app.runs.answer(Path(_project(pid)["path"]), rid, body.get("id", ""), str(body.get("text") or ""))
    return {"ok": True}


@route("POST", rf"/api/projects/{PID}/runs/{RID}/cell")
def run_cell(app, pid, rid, body, **_):
    app.runs.cell_command(Path(_project(pid)["path"]), rid, body.get("cell", ""), body.get("line", ""),
                          body.get("army"))
    return {"ok": True}


@route("POST", rf"/api/projects/{PID}/runs/{RID}/supervisor")
def run_supervisor(app, pid, rid, body, **_):
    app.runs.supervise(Path(_project(pid)["path"]), rid, body.get("text", ""))
    return {"ok": True}


# ------------------------------------------------------------------ routes: rules, hard rules and skills (stage 4)

@route("GET", "/api/catalog")
def catalog_items(app, query, **_):
    from . import library
    pid = query.get("pid") or ""
    p = projects.get(pid) if pid else None
    return {"items": library.items(p), "project": p,
            "projects": [{"id": x["id"], "name": x["name"]} for x in projects.all_projects() if x["exists"]]}


@route("POST", "/api/catalog/toggle")
def catalog_toggle(app, body, **_):
    """{id, enabled, pid?}: global when there is no pid; for a project, enabled null follows the global choice."""
    from . import library
    item_id = body.get("id") or ""
    if item_id not in {i["id"] for i in library.all_items()}:
        raise ApiError(404, f"no rule or skill {item_id}")
    enabled = body.get("enabled")
    if body.get("pid"):
        library.set_project(body["pid"], item_id, None if enabled is None else bool(enabled))
    else:
        if enabled is None:
            raise ApiError(400, "say enabled true or false")
        library.set_global(item_id, bool(enabled))
    return {"applied": library.sync()}


# ------------------------------------------------------------------ running it

def serve(port: int = 0, open_browser: bool = True, app: App | None = None, ready=None):
    """Start the server (port 0: any free port). Prints the link; blocks until Ctrl+C."""
    app = app or App()
    port_ref: dict = {}
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app, port_ref))
    httpd.daemon_threads = True
    port_ref["port"] = httpd.server_address[1]
    app.url_ref["url"] = f"http://127.0.0.1:{port_ref['port']}"
    url = f"http://127.0.0.1:{port_ref['port']}/#token={app.token}"
    if ready:
        ready(httpd, url, app)
        return httpd
    print(f"Helm: {url}\n(Only this PC can open it. Keep the link private: it carries the session key. "
          "Ctrl+C or closing this window stops it.)", flush=True)
    from . import library  # projects installed before the rename move to .helm/ (W-56), in the background
    threading.Thread(target=library.sync, daemon=True).start()
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nThe app stopped.")
    finally:
        httpd.server_close()
    return httpd
