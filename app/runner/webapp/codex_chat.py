"""A chat turn on Codex (TODO W-22): `codex app-server --stdio`, so tool approvals reach the chat's buttons.

`codex exec` can't ask anyone, so the chat drives the app-server instead, as the runner's preview driver does
(runner/drivers.py, AppServerSession; protocol checked against codex-rs rust-v0.166.0, see maintainer/SOURCES.md):
initialize → initialized → thread/start (or thread/resume with the chat's thread id) → turn/start → notifications
until turn/completed, then stdin closes and the server exits.

The thread runs with approvalPolicy `on-request` in the `workspace-write` sandbox (or the project's own permission
profile), so Codex asks before it leaves the sandbox. Each `item/commandExecution/requestApproval` and
`item/fileChange/requestApproval` becomes Allow / Deny buttons; the answer goes back as `{"decision": "accept"}`
or `"decline"`. No answer in time, a stopped chat or any other request is declined, never accepted.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

APPROVALS = {"item/commandExecution/requestApproval": "shell", "item/fileChange/requestApproval": "file change"}


def default_argv() -> list[str]:
    return [shutil.which("codex") or "codex", "app-server", "--stdio"]


class Client:
    def __init__(self, proc: subprocess.Popen):
        self.proc = proc
        self.next_id = 0
        self.pending: dict[int, str] = {}
        self.lock = threading.Lock()

    def send(self, msg: dict) -> None:
        with self.lock:
            try:
                self.proc.stdin.write(json.dumps(msg) + "\n")
                self.proc.stdin.flush()
            except (OSError, ValueError):
                pass

    def request(self, method: str, params: dict) -> None:
        self.next_id += 1
        self.pending[self.next_id] = method
        self.send({"id": self.next_id, "method": method, "params": params})

    def close(self) -> None:
        with self.lock:
            try:
                self.proc.stdin.close()
            except (OSError, ValueError):
                pass


def _summary(method: str, params: dict) -> tuple[str, dict]:
    if method == "item/commandExecution/requestApproval":
        data = {"command": params.get("command") or "", "cwd": params.get("cwd"), "reason": params.get("reason")}
    else:
        data = {"reason": params.get("reason"), "grant_root": params.get("grantRoot")}
    return APPROVALS[method], {k: v for k, v in data.items() if v}


def run_turn(manager, c, project: Path, text: str, instructions: str, argv: list[str]) -> tuple[str, str | None]:
    """One message to Codex in this chat. Returns (final agent text, error or None)."""
    from runner.drivers import uses_permission_profile
    chat_key = f"{Path(project).resolve()}|{c.id}"
    thread_id = c.meta().get("session_id")
    settings = {"cwd": str(project), "approvalPolicy": "on-request"}
    if not uses_permission_profile(str(project)):
        settings["sandbox"] = "workspace-write"
    final, failed, state = "", None, {"turn_done": False}
    err_path = c.dir / "stderr.log"
    try:
        with err_path.open("w", encoding="utf-8") as err_file:
            c.proc = subprocess.Popen(argv, cwd=str(project), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=err_file, env=dict(os.environ), text=True, encoding="utf-8",
                                      errors="replace")
            client = Client(c.proc)
            client.request("initialize", {"clientInfo": {"name": "ai_rules_app", "title": "Helm (ai-rules app)", "version": "1"}})
            with c.proc.stdout:
                for line in c.proc.stdout:
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    final, failed = _handle(manager, c, client, obj, chat_key, thread_id, settings, text,
                                            instructions, final, failed, state)
                    if state["turn_done"]:
                        client.close()
            c.proc.wait()
            if not state["turn_done"] and not failed:
                err = err_path.read_text(encoding="utf-8", errors="replace")[-1500:].strip()
                failed = err or f"Codex stopped before finishing the turn (exit code {c.proc.returncode})"
    except OSError as e:
        failed = f"Couldn't start Codex: {e}"
    return final, failed


def _handle(manager, c, client, obj, chat_key, thread_id, settings, text, instructions, final, failed, state):
    method, params = obj.get("method"), obj.get("params") or {}
    if method and "id" in obj:  # a request from the server: an approval, or something we can't answer
        if method in APPROVALS:
            tool, data = _summary(method, params)

            def opened(item):
                c.add("approval", id=item["id"], tool=tool, summary=f"{tool}: {data.get('command') or data.get('reason') or ''}"[:200])
            decision = manager.approvals.ask(chat_key, tool, data, on_open=opened)
            allow = decision.get("behavior") == "allow"
            c.add("approved" if allow else "denied", tool=tool)
            client.send({"id": obj["id"], "result": {"decision": "accept" if allow else "decline"}})
        else:
            client.send({"id": obj["id"], "error": {"code": -32601, "message": f"Helm's chat can't answer {method}"}})
        return final, failed
    if "id" in obj:  # a response to one of our requests
        sent = client.pending.pop(obj["id"], None)
        if obj.get("error"):
            client.close()
            return final, f"Codex refused {sent}: {str(obj['error'].get('message', ''))[:400]}"
        result = obj.get("result") or {}
        if sent == "initialize":
            client.send({"method": "initialized"})
            if thread_id:
                client.request("thread/resume", {"threadId": thread_id, **settings})
            else:
                client.request("thread/start", {**settings, "developerInstructions": instructions})
        elif sent in ("thread/start", "thread/resume"):
            tid = (result.get("thread") or {}).get("id") or thread_id
            if tid and tid != c.meta().get("session_id"):
                c.set_meta(session_id=tid)
            state["thread"] = tid
            client.request("turn/start", {"threadId": tid, "input": [{"type": "text", "text": text}]})
        elif sent == "turn/start":
            state["turn"] = (result.get("turn") or {}).get("id")
        return final, failed
    if params.get("threadId") not in (None, state.get("thread")):
        return final, failed  # a sub-agent's thread
    if method == "item/completed":
        item = params.get("item") or {}
        kind = item.get("type")
        if kind == "agentMessage" and (item.get("text") or "").strip():
            c.add("assistant", text=item["text"])
            final = item["text"]
        elif kind == "commandExecution":
            c.add("tool", name="shell", summary=f"shell: {str(item.get('command', ''))[:200]}")
        elif kind == "fileChange":
            paths = [ch.get("path") for ch in item.get("changes") or [] if isinstance(ch, dict)]
            c.add("tool", name="edit", summary="edit: " + ", ".join(p for p in paths if p)[:200])
    elif method == "error" and not params.get("willRetry"):
        failed = str((params.get("error") or {}).get("message") or "Codex reported an error")[:600]
    elif method == "turn/completed":
        turn = params.get("turn") or {}
        if state.get("turn") and turn.get("id") not in (None, state["turn"]):
            return final, failed
        status = turn.get("status")
        c.add("result", is_error=status != "completed", cost=None, duration_ms=None, denials=0, status=status)
        if status == "failed" and not failed:
            failed = str((turn.get("error") or {}).get("message") or "the turn failed")[:600]
        state["turn_done"] = True
    return final, failed
