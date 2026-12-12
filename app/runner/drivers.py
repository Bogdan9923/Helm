"""Provider drivers: one interface over Codex and Claude Code headless modes, plus a fake for tests.

Signal sources (verified 2026-11-04, see maintainer/SOURCES.md):
- Claude Code `-p --output-format stream-json`: `rate_limit_event` with rate_limit_info.status
  (allowed | allowed_warning | rejected), resetsAt, rateLimitType, utilization; assistant
  messages carry `error` (rate_limit, overloaded, authentication_failed, ...); final `result`.
- Codex `exec --json`: thread.started, turn.completed{usage}, turn.failed{error.message},
  error{message}, item.*. No structured error codes, so failures are classified from the
  exact message texts in codex-rs/protocol/src/error.rs. No usage percentage is emitted.
Unknown failures are never treated as a reason to switch provider.
"""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

SESSION, MESSAGE, TOOL, FILE, PROGRESS, USAGE = "session", "message", "tool", "file", "progress", "usage"
LIMIT_WARNING, LIMIT_REACHED, OUTAGE, AUTH, ERROR, FINISHED = (
    "limit_warning", "limit_reached", "outage", "auth_failure", "error", "finished")
NOTE = "note"  # informational, never decides an outcome
AGENT = "agent"  # a subagent of the session started, reported progress or finished (W-36); never decides an outcome
MODEL_UNAVAILABLE = "model_unavailable"  # this model can't be used on this account (e.g. needs credits): not a limit
CLAUDE_MODEL_REFUSALS = {"credits_required"}  # rate_limit_event errorCodes that refuse one model, not the account

IS_WINDOWS = os.name == "nt"


@dataclass
class Event:
    type: str
    data: dict = field(default_factory=dict)
    attempt: int = 0


# ---------------------------------------------------------------- classification (pure)

def _epoch(value) -> float | None:
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v / 1000.0 if v > 1e12 else v


def _pct(value) -> float | None:
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v * 100.0 if v <= 1.0 else v


def classify_claude(obj: dict) -> list[Event]:
    t = obj.get("type")
    out: list[Event] = []
    if t == "system" and obj.get("subtype") == "init":
        out.append(Event(SESSION, {"session_id": obj.get("session_id"), "model": obj.get("model")}))
    elif t == "system" and str(obj.get("subtype") or "").startswith("task_"):
        # A subagent's life, as Claude Code reports it (seen live 2026-11-11, stream of the owner's one-shot run):
        # task_started, task_progress and task_notification, tied to the Agent tool call by tool_use_id.
        sub, usage = obj["subtype"], obj.get("usage") or {}
        if sub == "task_started" and obj.get("subagent_type") and obj.get("tool_use_id"):
            out.append(Event(AGENT, {"phase": "started", "id": obj["tool_use_id"], "name": obj["subagent_type"],
                                     "task": str(obj.get("description") or "")[:200]}))
        elif sub == "task_progress" and obj.get("subagent_type") and obj.get("tool_use_id"):
            out.append(Event(AGENT, {"phase": "progress", "id": obj["tool_use_id"],
                                     "activity": str(obj.get("description") or "")[:200],
                                     "tokens": usage.get("total_tokens"), "tool_uses": usage.get("tool_uses")}))
        elif sub == "task_notification" and obj.get("tool_use_id"):
            summary = obj.get("summary") or ""
            try:  # the summary arrives as a JSON-quoted string
                summary = json.loads(summary) if isinstance(summary, str) and summary.startswith('"') else summary
            except ValueError:
                pass
            out.append(Event(AGENT, {"phase": "finished", "id": obj["tool_use_id"], "status": obj.get("status"),
                                     "summary": str(summary)[:600], "tokens": usage.get("total_tokens"),
                                     "tool_uses": usage.get("tool_uses")}))
    elif t == "rate_limit_event":
        info = obj.get("rate_limit_info") or {}
        pct = _pct(info.get("utilization"))
        if pct is None:
            pct = _pct(info.get("surpassedThreshold"))
        data = {"window": info.get("rateLimitType"), "resets_at": _epoch(info.get("resetsAt")), "pct": pct}
        status = info.get("status")
        if status == "rejected" and info.get("errorCode") in CLAUDE_MODEL_REFUSALS:
            # Seen live with `--model fable` (2026-11-05): "requires usage credits", resetsAt weeks away. Treating it
            # as an account limit would shut out every Claude model on the machine until then.
            out.append(Event(MODEL_UNAVAILABLE, {"detail": info.get("errorCode")}))
        elif status == "rejected":
            out.append(Event(LIMIT_REACHED, data))
        elif status == "allowed_warning":
            out.append(Event(LIMIT_WARNING, data))
        elif data["pct"] is not None:
            out.append(Event(USAGE, {"window": data["window"], "pct": data["pct"], "resets_at": data["resets_at"]}))
    elif t == "assistant":
        err = obj.get("error")
        if err:
            if err == "rate_limit":
                out.append(Event(LIMIT_REACHED, {"window": None, "resets_at": None}))
            elif err in ("overloaded", "server_error"):
                out.append(Event(OUTAGE, {"detail": err}))
            elif err in ("authentication_failed", "oauth_org_not_allowed", "account_on_hold",
                         "verification_required", "billing_error", "cloud_credential_error"):
                out.append(Event(AUTH, {"detail": err}))
            else:
                out.append(Event(ERROR, {"detail": err}))
        # A subagent's own messages carry parent_tool_use_id. They aren't the session's words (a STATUS line in
        # one must never end the session's turn), and its activity arrives as task_progress above.
        inner = bool(obj.get("parent_tool_use_id"))
        for block in ([] if inner else (obj.get("message") or {}).get("content") or []):
            if block.get("type") == "text" and block.get("text", "").strip():
                out.append(Event(MESSAGE, {"text": block["text"]}))
            elif block.get("type") == "tool_use":
                inp = block.get("input") or {}
                summary = (inp.get("command") or inp.get("file_path") or inp.get("pattern")
                           or inp.get("subagent_type") or "")  # a started subagent: its name (W-35)
                out.append(Event(TOOL, {"name": block.get("name"), "summary": str(summary)[:200]}))
    elif t == "result":
        out.append(Event(USAGE, {"cost_usd": obj.get("total_cost_usd"), "usage": obj.get("usage"),
                                 "model_usage": obj.get("modelUsage")}))
        ok = obj.get("subtype") == "success" and not obj.get("is_error")
        out.append(Event(FINISHED, {"ok": ok, "text": obj.get("result") or "", "subtype": obj.get("subtype"),
                                    "session_id": obj.get("session_id")}))
    return out


_CODEX_LIMIT = re.compile(r"hit your usage limit|^quota exceeded", re.I)
_CODEX_OUTAGE = re.compile(r"experiencing high demand|is at capacity|capacity is unavailable|"
                           r"stream disconnected before completion|rate limit exceeded|request timed out|"
                           r"connection failed|unexpected status 5\d\d|internal server error|service unavailable|"
                           r"bad gateway|gateway timeout", re.I)
_CODEX_AUTH = re.compile(r"upgrade to plus|refresh token|log ?in again|not logged in|unauthorized|\b401\b", re.I)
_CODEX_RESET = re.compile(r"try again at (.+?)\.?\s*$", re.I)


def parse_codex_reset(message: str, now: datetime | None = None) -> float | None:
    """Parse Codex's 'try again at 3:42 PM' or 'try again at Nov 5th, 2026 3:42 PM' (local time)."""
    m = _CODEX_RESET.search(message.strip())
    if not m:
        return None
    text = re.sub(r"(\d)(st|nd|rd|th),", r"\1,", m.group(1).strip())
    now = now or datetime.now()
    for fmt in ("%I:%M %p", "%b %d, %Y %I:%M %p"):
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if fmt == "%I:%M %p":
            parsed = parsed.replace(year=now.year, month=now.month, day=now.day)
            if parsed < now - timedelta(minutes=1):
                parsed += timedelta(days=1)
        return parsed.timestamp()
    return None


def classify_codex_message(message: str, fatal: bool = True) -> Event:
    """Classify a Codex error text. Auth is only trusted from a failed turn (fatal=True), because
    tool and MCP output inside a turn can mention 401/Unauthorized without the session failing."""
    msg = message or ""
    if _CODEX_LIMIT.search(msg):
        return Event(LIMIT_REACHED, {"window": None, "resets_at": parse_codex_reset(msg), "detail": msg[:300]})
    if fatal and _CODEX_AUTH.search(msg):
        return Event(AUTH, {"detail": msg[:300]})
    if _CODEX_OUTAGE.search(msg):
        return Event(OUTAGE, {"detail": msg[:300]})
    return Event(ERROR if fatal else NOTE, {"detail": msg[:300]})


def classify_codex(obj: dict) -> list[Event]:
    t = obj.get("type")
    if t == "thread.started":
        return [Event(SESSION, {"session_id": obj.get("thread_id")})]
    if t == "turn.completed":
        return [Event(USAGE, {"usage": obj.get("usage")}), Event(FINISHED, {"ok": True, "text": ""})]
    if t == "turn.failed":
        ev = classify_codex_message((obj.get("error") or {}).get("message", ""))
        return [ev, Event(FINISHED, {"ok": False, "text": "", "failure": ev.type})]
    if t == "error":  # stream-level: reconnects, limits; Codex may still recover
        return [classify_codex_message(obj.get("message", ""), fatal=False)]
    if t == "item.completed":
        item = obj.get("item") or {}
        kind = item.get("type") or item.get("item_type")
        if kind == "agent_message":
            return [Event(MESSAGE, {"text": item.get("text", "")})]
        if kind == "command_execution":
            return [Event(TOOL, {"name": "shell", "summary": str(item.get("command", ""))[:200],
                                 "exit_code": item.get("exit_code"), "status": item.get("status")})]
        if kind == "file_change":
            return [Event(FILE, {"changes": item.get("changes")})]
        if kind == "error":  # non-fatal item inside a turn (tool, MCP, transport fallback)
            ev = classify_codex_message(item.get("message", ""), fatal=False)
            return [ev if ev.type in (LIMIT_REACHED, OUTAGE) else Event(NOTE, ev.data)]
        if kind == "todo_list":
            return [Event(PROGRESS, {"items": item.get("items")})]
    return []


def classify_fake(obj: dict) -> list[Event]:
    return [Event(obj["type"], obj.get("data") or {})] if "type" in obj else []


# ---------------------------------------------------------------- process sessions

class ProcessSession:
    """One headless agent process. Events are read on a thread and tagged with the attempt number."""

    def __init__(self, argv: list[str], cwd: str, classify, attempt: int, raw_log: str, env: dict | None = None,
                 stdin_text: str | None = None, keep_stdin: bool = False, split_stderr: bool = False):
        self.attempt = attempt
        self.queue: queue.Queue = queue.Queue()
        kwargs: dict = {}
        if IS_WINDOWS:
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        else:
            kwargs["start_new_session"] = True
        # Prompts go through stdin: on Windows the CLIs are often .cmd shims, and cmd.exe mangles
        # multi-line arguments containing characters such as & | % ^ and quotes.
        self.proc = subprocess.Popen(argv, cwd=cwd,
                                     stdin=subprocess.PIPE if (stdin_text is not None or keep_stdin) else subprocess.DEVNULL,
                                     stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE if split_stderr else subprocess.STDOUT,
                                     text=True, encoding="utf-8", errors="replace",
                                     env=env, **kwargs)
        self.pid = self.proc.pid
        self._job = _WinJob.attach(self.proc) if IS_WINDOWS else None
        self._classify = classify
        self._raw_log = raw_log
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()
        if split_stderr:  # keep stderr logs out of the JSON stream, so they can't break a line in two
            threading.Thread(target=self._drain_stderr, daemon=True).start()
        if stdin_text is not None:
            threading.Thread(target=self._write_stdin, args=(stdin_text,), daemon=True).start()

    def _write_stdin(self, text: str) -> None:
        try:
            assert self.proc.stdin is not None
            self.proc.stdin.write(text)
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass

    def _read(self) -> None:
        with open(self._raw_log, "a", encoding="utf-8") as raw:
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                raw.write(line)
                raw.flush()
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict):
                    self._on_message(obj)
                    for ev in self._classify(obj):
                        ev.attempt = self.attempt
                        self.queue.put(ev)
        self.queue.put(None)

    def _drain_stderr(self) -> None:
        try:
            with open(self._raw_log + ".stderr", "a", encoding="utf-8") as f:
                assert self.proc.stderr is not None
                for line in self.proc.stderr:
                    f.write(line)
        except (OSError, ValueError, AssertionError):
            pass

    def _on_message(self, obj: dict) -> None:
        """Hook for sessions that talk back to the agent (the Codex app-server protocol)."""

    def next_event(self, timeout: float) -> Event | None | str:
        """Return an Event, None at end of stream, or 'timeout'."""
        try:
            return self.queue.get(timeout=timeout)
        except queue.Empty:
            return "timeout"

    def exit_code(self) -> int | None:
        return self.proc.poll()

    def stop(self, grace: float = 10.0) -> tuple[bool, str]:
        """Stop the whole process tree and confirm it is gone. Returns (confirmed, detail)."""
        if IS_WINDOWS:
            return self._stop_windows(grace)
        if self.proc.poll() is None or self._group_alive():
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(self.proc.pid, sig)
                except (ProcessLookupError, OSError):
                    pass
                if self._wait_gone(grace):
                    return True, "stopped" if sig == signal.SIGTERM else "killed after grace period"
            return False, "process group still alive after SIGKILL"
        return True, f"already exited ({self.proc.returncode})"

    def _wait_gone(self, grace: float) -> bool:
        end = time.monotonic() + grace
        while time.monotonic() < end:
            if self.proc.poll() is not None and not self._group_alive():
                return True
            time.sleep(0.05)
        return self.proc.poll() is not None and not self._group_alive()

    def _stop_windows(self, grace: float) -> tuple[bool, str]:
        if self._job is not None:
            self._job.terminate()
            end = time.monotonic() + grace
            while time.monotonic() < end and self._job.active_processes() > 0:
                time.sleep(0.05)
            alive = self._job.active_processes()
            if alive == 0:
                try:
                    self.proc.wait(timeout=grace)
                except subprocess.TimeoutExpired:
                    return False, "parent did not exit"
                return True, "stopped (job object empty)"
            if alive > 0:
                return False, f"{alive} process(es) still in the job"
        # No job object (creation failed): best effort, parent-only confirmation.
        r = subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)], capture_output=True, timeout=30)
        try:
            self.proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            return False, f"parent did not exit (taskkill exit {r.returncode})"
        return True, "parent stopped with taskkill /T (children not individually confirmed)"

    def close(self) -> None:
        """Release pipes once the process has stopped and the reader has finished."""
        self._thread.join(timeout=5)
        if self.proc.stdout and not self._thread.is_alive():
            self.proc.stdout.close()

    def _group_alive(self) -> bool:
        if IS_WINDOWS:
            return False  # taskkill /T removes the tree; only the parent can be confirmed (documented limit)
        try:
            os.killpg(self.proc.pid, 0)
        except (ProcessLookupError, PermissionError, OSError):
            return False
        return True


class _WinJob:
    """Windows Job Object holding the agent and every process it starts (stdlib ctypes)."""

    def __init__(self, handle):
        self.handle = handle

    @classmethod
    def attach(cls, proc):
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)

            class BASIC(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                            ("SchedulingClass", wintypes.DWORD)]

            class IOC(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in ("R", "W", "O", "RT", "WT", "OT")]

            class EXTENDED(ctypes.Structure):
                _fields_ = [("Basic", BASIC), ("Io", IOC), ("ProcessMemoryLimit", ctypes.c_size_t),
                            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                            ("PeakJobMemoryUsed", ctypes.c_size_t)]

            k32.CreateJobObjectW.restype = wintypes.HANDLE
            k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
            job = k32.CreateJobObjectW(None, None)
            if not job:
                return None
            info = EXTENDED()
            info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info))
            if not k32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(int(proc._handle))):
                k32.CloseHandle(wintypes.HANDLE(job))
                return None
            return cls(job)
        except Exception:  # noqa: BLE001 - any ctypes failure falls back to taskkill
            return None

    def terminate(self) -> None:
        import ctypes
        from ctypes import wintypes
        ctypes.WinDLL("kernel32").TerminateJobObject(wintypes.HANDLE(self.handle), 1)

    def active_processes(self) -> int:
        import ctypes
        from ctypes import wintypes

        class ACCT(ctypes.Structure):
            _fields_ = [("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64),
                        ("ThisPeriodTotalUserTime", ctypes.c_int64), ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                        ("TotalPageFaultCount", wintypes.DWORD), ("TotalProcesses", wintypes.DWORD),
                        ("ActiveProcesses", wintypes.DWORD), ("TotalTerminatedProcesses", wintypes.DWORD)]
        acct = ACCT()
        ok = ctypes.WinDLL("kernel32").QueryInformationJobObject(wintypes.HANDLE(self.handle), 1, ctypes.byref(acct),
                                                                 ctypes.sizeof(acct), None)
        return int(acct.ActiveProcesses) if ok else -1


def pid_alive(pid: int) -> bool:
    """True if a process with this pid exists (used to refuse resuming over a live writer)."""
    if not pid:
        return False
    if IS_WINDOWS:
        import ctypes
        k32 = ctypes.WinDLL("kernel32")
        h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# ---------------------------------------------------------------- drivers

# ---------------------------------------------------------------- Codex app-server (JSON-RPC over stdio)
#
# Verified against codex-rs at rust-v0.166.0 (app-server-protocol v2): newline-delimited JSON, JSON-RPC
# without the "jsonrpc" field. Flow: initialize -> initialized -> thread/start -> turn/start ->
# notifications until turn/completed. Unlike `codex exec --json`, it reports usage percentages and reset
# times (account/rateLimits/updated) and error codes (codexErrorInfo), so Codex can switch proactively.

APP_SERVER_OUTAGE = {"serverOverloaded", "httpConnectionFailed", "responseStreamConnectionFailed",
                     "internalServerError", "responseStreamDisconnected", "responseTooManyFailedAttempts",
                     "rateLimitExceeded", "policyCapacityUnavailable", "flexUnavailable"}


def _window_name(mins) -> str | None:
    if not isinstance(mins, (int, float)):
        return None
    return {300: "five_hour", 10080: "seven_day"}.get(int(mins), f"{int(mins)}_min")


def _error_code(info) -> str | None:
    if isinstance(info, str):
        return info
    if isinstance(info, dict) and info:
        return next(iter(info))
    return None


def _http_status(info) -> int | None:
    if isinstance(info, dict) and info:
        inner = next(iter(info.values()))
        if isinstance(inner, dict) and isinstance(inner.get("httpStatusCode"), int):
            return inner["httpStatusCode"]
    return None


def _app_server_error(err: dict) -> list[Event]:
    info = (err or {}).get("codexErrorInfo")
    code = _error_code(info)
    full = (err or {}).get("message", "") or ""
    detail = full[:300]
    status = _http_status(info)
    if code == "usageLimitExceeded":  # parse the whole message: the reset time comes after any promo text
        return [Event(LIMIT_REACHED, {"window": None, "resets_at": parse_codex_reset(full), "detail": detail})]
    if code == "modelNotFound":
        return [Event(MODEL_UNAVAILABLE, {"detail": f"{code}: {detail}"})]
    if code == "unauthorized" or status in (401, 403):
        return [Event(AUTH, {"detail": f"{code}{f' {status}' if status else ''}: {detail}"})]
    if status is not None and 400 <= status < 500 and status != 429:  # a bad request, not an outage
        return [Event(ERROR, {"detail": f"{code} {status}: {detail}"})]
    if code in APP_SERVER_OUTAGE:
        return [Event(OUTAGE, {"detail": f"{code}{f' {status}' if status else ''}: {detail}"})]
    return [Event(ERROR, {"detail": f"{code or 'error'}: {detail}"})]


def classify_codex_appserver(obj: dict) -> list[Event]:
    method, params = obj.get("method"), obj.get("params") or {}
    if "id" in obj and "method" not in obj:  # a response to one of our requests
        if obj.get("error"):
            return [Event(ERROR, {"detail": f"app-server request failed: {str(obj['error'].get('message', ''))[:300]}"})]
        return []
    if method == "account/rateLimits/updated":
        snap = params.get("rateLimits") or {}
        if snap.get("limitId") not in (None, "codex"):  # a model-specific bucket, not the account's main limit
            return []
        out = []
        for key in ("primary", "secondary"):
            w = snap.get(key)
            if isinstance(w, dict) and isinstance(w.get("usedPercent"), (int, float)):
                out.append(Event(USAGE, {"window": _window_name(w.get("windowDurationMins")),
                                         "pct": float(w["usedPercent"]), "resets_at": w.get("resetsAt")}))
        if snap.get("rateLimitReachedType"):
            windows = [snap.get(k) or {} for k in ("primary", "secondary")]
            full = [w for w in windows if (w.get("usedPercent") or 0) >= 100] or windows
            worst = max(full, key=lambda w: w.get("resetsAt") or 0, default={})  # blocked until the latest one
            out.append(Event(LIMIT_REACHED, {"window": _window_name(worst.get("windowDurationMins")),
                                             "resets_at": worst.get("resetsAt"),
                                             "detail": str(snap["rateLimitReachedType"])}))
        return out
    if method == "error":
        if params.get("willRetry"):
            return [Event(NOTE, {"detail": f"retrying: {(params.get('error') or {}).get('message', '')[:200]}"})]
        return _app_server_error(params.get("error") or {})
    if method == "item/completed":
        item = params.get("item") or {}
        kind = item.get("type")
        if kind == "agentMessage" and item.get("text"):
            return [Event(MESSAGE, {"text": item["text"]})]
        if kind == "commandExecution":
            return [Event(TOOL, {"name": "shell", "summary": str(item.get("command", ""))[:200],
                                 "exit_code": item.get("exitCode")})]
        if kind == "fileChange":
            return [Event(FILE, {"paths": [c.get("path") for c in item.get("changes") or [] if isinstance(c, dict)]})]
        return []
    if method == "thread/tokenUsage/updated":
        last = (params.get("tokenUsage") or {}).get("last") or {}
        usage = {k: last[c] for k, c in (("input_tokens", "inputTokens"), ("output_tokens", "outputTokens"))
                 if isinstance(last.get(c), (int, float))}
        return [Event(USAGE, {"usage": usage})] if usage else []
    if method == "turn/completed":
        turn = params.get("turn") or {}
        status = turn.get("status")
        events = _app_server_error(turn["error"]) if status == "failed" and turn.get("error") else []
        return events + [Event(FINISHED, {"ok": status == "completed", "subtype": status})]
    return []


class AppServerSession(ProcessSession):
    """Drives one turn through `codex app-server --stdio`, then closes stdin so the server exits."""

    def __init__(self, argv, cwd, attempt, raw_log, env, prompt: str, thread_params: dict, turn_params: dict | None = None):
        self._prompt, self._thread_params = prompt, thread_params
        self._turn_params = dict(turn_params or {})
        self._wlock = threading.Lock()
        self._next_id = 0
        self._pending: dict[int, str] = {}
        self.thread_id: str | None = None  # our thread; sub-agent threads also report to this connection
        self.turn_id: str | None = None
        self._totals: dict[str, dict] = {}  # last token totals per thread: notifications repeat them
        super().__init__(argv, cwd, self._classify_obj, attempt, raw_log, env=env, keep_stdin=True, split_stderr=True)
        self._request("initialize", {"clientInfo": {"name": "ai_rules_runner", "title": "ai-rules runner",
                                                    "version": "1"}})

    def _send(self, msg: dict) -> None:
        with self._wlock:
            try:
                assert self.proc.stdin is not None
                self.proc.stdin.write(json.dumps(msg) + "\n")
                self.proc.stdin.flush()
            except (OSError, ValueError, AssertionError):
                pass

    def _request(self, method: str, params: dict) -> None:
        self._next_id += 1
        self._pending[self._next_id] = method
        self._send({"id": self._next_id, "method": method, "params": params})

    def _finish_input(self) -> None:
        with self._wlock:
            try:
                if self.proc.stdin:
                    self.proc.stdin.close()
            except (OSError, ValueError):
                pass

    def _ours(self, params: dict) -> bool:
        tid = params.get("threadId")
        return tid is None or self.thread_id is None or tid == self.thread_id

    def _classify_obj(self, obj: dict) -> list[Event]:
        method, params = obj.get("method"), obj.get("params") or {}
        if method == "thread/tokenUsage/updated":
            total = (params.get("tokenUsage") or {}).get("total") or {}
            prev = self._totals.get(params.get("threadId") or "?", {})
            usage = {}
            for key, field in (("input_tokens", "inputTokens"), ("output_tokens", "outputTokens")):
                if isinstance(total.get(field), (int, float)):
                    delta = total[field] - prev.get(field, 0)
                    if delta > 0:
                        usage[key] = delta
            if total:
                self._totals[params.get("threadId") or "?"] = total
            return [Event(USAGE, {"usage": usage})] if usage else []  # every thread spends the account's tokens
        if method == "account/rateLimits/updated":
            return classify_codex_appserver(obj)  # account-wide, whichever thread reported it
        if "method" in obj and not self._ours(params):
            if method == "turn/completed":
                return [Event(NOTE, {"detail": "a sub-agent finished its turn"})]
            return []  # a sub-agent's items and errors aren't this turn's result
        if method == "turn/completed" and self.turn_id and (params.get("turn") or {}).get("id") not in (None, self.turn_id):
            return [Event(NOTE, {"detail": "another turn finished"})]
        return classify_codex_appserver(obj)

    def _on_message(self, obj: dict) -> None:
        if "method" in obj and "id" in obj:  # a server request (approval, elicitation): nobody can answer here
            self._send({"id": obj["id"], "error": {"code": -32601, "message": "declined: unattended runner"}})
            return
        if "id" in obj:
            method = self._pending.pop(obj["id"], None)
            if obj.get("error"):
                self._finish_input()
                return
            result = obj.get("result") or {}
            if method == "initialize":
                self._send({"method": "initialized"})
                self._request("thread/start", self._thread_params)
            elif method == "thread/start":
                self.thread_id = (result.get("thread") or {}).get("id")
                self._request("turn/start", {"threadId": self.thread_id, **self._turn_params,
                                             "input": [{"type": "text", "text": self._prompt}]})
            elif method == "turn/start":
                self.turn_id = (result.get("turn") or {}).get("id")
            return
        params = obj.get("params") or {}
        if obj.get("method") == "turn/completed" and self._ours(params) and \
                (not self.turn_id or (params.get("turn") or {}).get("id") in (None, self.turn_id)):
            self._finish_input()  # only our own turn ends the session


class Driver:
    name = "base"

    def __init__(self, executable: str | None = None, model: str | None = None, env: dict | None = None,
                 account: str | None = None, env_remove: tuple = ()):
        self.executable = executable or self.default_exe
        self.model = model
        self.env = dict(env or {})  # per-account overrides, e.g. CLAUDE_CONFIG_DIR for an added Claude account
        self.env_remove = tuple(env_remove)  # e.g. sign-in tokens that would override that account's profile
        if account:
            self.name = account
        self.allowed_commands: list[str] = []  # the run's check command(s), which the agent may run
        self.attempt_settings: dict = {}  # {'model'?, 'effort'?} for the next session (effort tiers)
        self.subagents: dict = {}  # this session's subagent definitions (runner/subagents.py); none for one-shots

    kind = "base"  # provider type: "claude" or "codex"

    def _model(self) -> str | None:
        return self.attempt_settings.get("model") or self.model

    def _effort(self) -> str | None:
        return self.attempt_settings.get("effort")

    default_exe = ""

    def probe(self, cwd: str | None = None) -> dict:
        path = shutil.which(self.executable)
        if not path:
            return {"available": False, "reason": f"'{self.executable}' not found on PATH"}
        try:
            r = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30)
            version = (r.stdout or r.stderr).strip().splitlines()[0] if (r.stdout or r.stderr) else "unknown"
        except (OSError, subprocess.SubprocessError) as e:
            return {"available": False, "reason": f"could not run --version: {e}"}
        return {"available": True, "path": path, "version": version}

    def argv(self) -> list[str]:
        raise NotImplementedError

    classify = staticmethod(classify_fake)
    prompt_via_stdin = True

    def oneshot_argv(self) -> list[str]:
        """A tool-less, read-only call for the super orchestrator's own questions (summaries, plan checks)."""
        return self.argv()

    def start(self, prompt: str, cwd: str, attempt: int, raw_log: str, oneshot: bool = False) -> ProcessSession:
        argv = self.oneshot_argv() if oneshot else self.argv()
        env = None
        if self.env or self.env_remove:
            env = {k: v for k, v in os.environ.items() if k not in self.env_remove}
            env.update(self.env)
        return ProcessSession(argv, cwd, self.classify, attempt, raw_log, env=env,
                              stdin_text=prompt if self.prompt_via_stdin else None)

    def resume(self, *_args) -> None:
        return None  # v1: every attempt is a fresh session built from saved state


def uses_permission_profile(cwd: str) -> bool:
    """True if the project's .codex/config.toml selects a Codex permission profile (install.py
    --native-permissions). Codex ignores profiles whenever `--sandbox` is passed, so the runner mustn't."""
    try:
        text = (Path(cwd) / ".codex" / "config.toml").read_text(encoding="utf-8")
    except OSError:
        return False
    return re.search(r"(?m)^\s*default_permissions\s*=", text) is not None


class CodexDriver(Driver):
    name = "codex"
    kind = "codex"
    default_exe = "codex"
    classify = staticmethod(classify_codex)
    app_server = False  # config relay.codex_driver = "app-server": usage percentages and error codes
    permission_profile = False  # set per session: the project's own permission profile replaces --sandbox

    def start(self, prompt: str, cwd: str, attempt: int, raw_log: str, oneshot: bool = False) -> ProcessSession:
        self.permission_profile = uses_permission_profile(cwd)
        if not self.app_server or oneshot:
            return super().start(prompt, cwd, attempt, raw_log, oneshot=oneshot)
        params = {"cwd": cwd, "approvalPolicy": "never"}
        if not self.permission_profile:
            params["sandbox"] = "workspace-write"
        if self._model():
            params["model"] = self._model()
        env = {k: v for k, v in os.environ.items() if k not in self.env_remove}
        env.update(self.env)
        if self.subagents.get("codex_overrides"):
            params["config"] = dict(self.subagents["codex_overrides"])
        turn = {"effort": self._effort()} if self._effort() else {}
        return AppServerSession(self.app_server_argv(), cwd, attempt, raw_log, env, prompt, params, turn)

    def app_server_argv(self) -> list[str]:
        return [shutil.which(self.executable) or self.executable, "app-server", "--stdio"]

    def argv(self) -> list[str]:
        exe = shutil.which(self.executable) or self.executable
        args = [exe, "exec", "--json", "--skip-git-repo-check"]
        if not self.permission_profile:  # with a profile, --sandbox would make Codex ignore it
            args += ["--sandbox", "workspace-write"]
        args += ["-c", 'approval_policy="never"']
        for key, value in (self.subagents.get("codex_overrides") or {}).items():
            args += ["-c", f"{key}={json.dumps(value)}"]  # a JSON string is a TOML string
        return args + self._tier_args() + ["-"]  # "-": read the prompt from stdin

    def _tier_args(self) -> list[str]:
        args = ["-m", self._model()] if self._model() else []
        if self._effort():
            args += ["-c", f'model_reasoning_effort="{self._effort()}"']
        return args

    def oneshot_argv(self) -> list[str]:
        exe = shutil.which(self.executable) or self.executable
        args = [exe, "exec", "--json", "--skip-git-repo-check", "--sandbox", "read-only", "-c", 'approval_policy="never"']
        return args + self._tier_args() + ["-"]


class ClaudeDriver(Driver):
    name = "claude"
    kind = "claude"
    default_exe = "claude"
    classify = staticmethod(classify_claude)

    def probe(self, cwd: str | None = None) -> dict:
        result = super().probe(cwd)
        if not result.get("available") or not self.env.get("CLAUDE_CONFIG_DIR") or self.name == "claude":
            return result
        # An added account: usable only with its own verified claude.ai sign-in, checked from the project folder
        # (a project setting such as apiKeyHelper could otherwise sign it in as someone else).
        from . import accounts
        st = accounts.claude_status({"name": self.name, "type": "claude", "config_dir": self.env["CLAUDE_CONFIG_DIR"]},
                                    [result["path"]], cwd=cwd)
        if not st.get("ok"):
            why = st.get("error") or "not signed in"
            return {"available": False, "reason": f"{why}; {accounts.login_hint(self.name)}"}
        return {**result, "account": st.get("email_masked") or self.name}

    def oneshot_argv(self) -> list[str]:
        exe = shutil.which(self.executable) or self.executable
        # No tools, no MCP servers, and (with the brain's folder outside the project) no project settings.
        args = [exe, "-p", "--output-format", "stream-json", "--verbose", "--tools", "", "--strict-mcp-config",
                "--max-turns", "2"]
        return args + self._tier_args()

    def _tier_args(self) -> list[str]:
        args = ["--model", self._model()] if self._model() else []
        return args + (["--effort", self._effort()] if self._effort() else [])

    def argv(self) -> list[str]:
        exe = shutil.which(self.executable) or self.executable
        # No prompt argument: `claude -p` reads it from stdin.
        args = [exe, "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "acceptEdits"]
        # Headless Claude can only run allow-listed commands; let it run exactly the run's check. A rule can't
        # hold parentheses, so a check that has them stays runner-only.
        rules = [f"Bash({c.strip()})" for c in self.allowed_commands if c.strip() and not set(c) & set("()\n")]
        args += self._tier_args()  # before --allowedTools: its list takes every value that follows
        if self.subagents.get("claude_agents_file"):
            args += ["--agents", self.subagents["claude_agents_file"]]  # with -p, a file path (Claude Code 2.1.319)
        if rules:
            args += ["--allowedTools", *rules]
        return args


class FakeDriver(Driver):
    """Runs runner/fake_agent.py, which plays a scripted attempt from a scenario file."""

    def __init__(self, name: str, scenario: str, model: str | None = None, env: dict | None = None):
        super().__init__(sys.executable, model, env=env)
        self.name = name
        self.kind = "codex" if name.startswith("codex") else "claude"
        self.scenario = scenario

    def probe(self, cwd: str | None = None) -> dict:
        return {"available": True, "path": sys.executable, "version": "fake"}

    prompt_via_stdin = False

    def argv(self) -> list[str]:
        agent = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_agent.py")
        return [sys.executable, agent, self.scenario, self.name]

    def start(self, prompt: str, cwd: str, attempt: int, raw_log: str, oneshot: bool = False) -> ProcessSession:
        with open(os.path.join(os.path.dirname(raw_log), f"prompt-{self.name}.txt"), "w", encoding="utf-8") as f:
            f.write(prompt)
        if self.subagents and not oneshot:  # tests: what the real CLI would have been given
            with open(os.path.join(os.path.dirname(raw_log), f"subagents-{self.name}.json"), "w", encoding="utf-8") as f:
                json.dump(self.subagents, f)
        return super().start(prompt, cwd, attempt, raw_log, oneshot=oneshot)


def make_driver(name: str, config: dict) -> Driver:
    """`name` is a provider or an added account (`claude-2`); see runner/accounts.py."""
    from . import accounts
    exes = config.get("executables", {})
    models = config.get("models", {})
    try:
        acc = accounts.get(name)
    except accounts.AccountError as e:
        raise ValueError(str(e)) from e
    kind = acc["type"]
    model = models.get(name) or models.get(kind)
    if kind == "codex":
        d = CodexDriver(exes.get("codex"), model, account=name)
        d.app_server = config.get("codex_driver") == "app-server"
        return d
    return ClaudeDriver(exes.get("claude"), model, env=accounts.env_for(acc), account=name,
                        env_remove=accounts.env_remove_for(acc))


class MissingDriver(Driver):
    """Stands in for an account that was removed after a run started: the run sees it as unavailable."""

    def __init__(self, name: str, reason: str):
        super().__init__("missing", None, account=name)
        self.reason = reason

    def probe(self, cwd: str | None = None) -> dict:
        return {"available": False, "reason": self.reason}
