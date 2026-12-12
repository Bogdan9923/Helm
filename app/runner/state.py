"""Durable run state: run folder, event log, change manifests, secret scan and the continuation packet.

Everything here is written by the runner as work happens, so a handoff never depends on the
outgoing agent being alive. No LLM is used to build a packet.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent
PACKET_MAX_CHARS = 14000  # roughly 3.5k tokens; a size test keeps typical packets under this
SKIP_DIRS = {".git", ".agents", ".helm", ".ai-rules", ".ai-work", "node_modules", "__pycache__", ".venv", "venv"}
WORK_DIR = ".ai-work"  # everything the runner and agents write; .agents/ is read-only under Codex

SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{35}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key|token)\b\s*[:=]\s*['\"]?[^\s'\"]{8,}"),
]


def redact(text: str) -> tuple[str, int]:
    count = 0
    for pat in SECRET_PATTERNS:
        text, n = pat.subn("[REDACTED]", text)
        count += n
    return text, count


def now() -> float:
    return time.time()


def atomic_write(path: Path, text: str) -> None:
    """Write via a temp file and os.replace, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class RunPaths:
    def __init__(self, project: Path, run_id: str, task_id: str):
        self.project = project
        self.run = project / WORK_DIR / "runs" / run_id
        # Not under .agents/: Codex's workspace-write sandbox makes .git, .agents, .codex and .aws
        # read-only by default (codex-rs/protocol/src/permissions.rs), so agents couldn't update it.
        self.state = project / "tasks" / f"{task_id}-state.md"
        self.events = self.run / "events.jsonl"
        self.run_json = self.run / "run.json"
        self.board = self.run / "board.md"
        self.baseline = self.run / "baseline.json"

    def attempt_dir(self, n: int) -> Path:
        d = self.run / "attempts" / f"{n:03d}"
        d.mkdir(parents=True, exist_ok=True)
        return d


class EventLog:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def add(self, kind: str, **data) -> dict:
        rec = {"ts": round(now(), 3), "kind": kind, **data}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        return rec

    def read(self) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out


# ---------------------------------------------------------------- change manifests

def _project_files(project: Path, skip: set[str] = SKIP_DIRS) -> list[str]:
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=project, capture_output=True,
                             text=True, timeout=30)
        is_root = top.returncode == 0 and Path(top.stdout.strip()).resolve() == project.resolve()
        r = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=project,
                           capture_output=True, timeout=60) if is_root else None
        if r is not None and r.returncode == 0:
            files = [p for p in r.stdout.decode("utf-8", "replace").split("\0") if p]
            return [p for p in files if not set(Path(p).parts) & skip]
    except (OSError, subprocess.SubprocessError):
        pass
    out = []
    for root, dirs, names in os.walk(project):
        dirs[:] = [d for d in dirs if d not in skip]
        for n in names:
            out.append(os.path.relpath(os.path.join(root, n), project).replace(os.sep, "/"))
    return out


def manifest(project: Path, skip: set[str] = SKIP_DIRS) -> dict[str, list]:
    """Map each project file (relative, '/'-separated) to [size, sha256 of its raw bytes]."""
    result: dict[str, list] = {}
    for rel in _project_files(project, skip):
        p = project / rel
        if not p.is_file() or p.is_symlink():
            continue
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        result[rel] = [p.stat().st_size, h.hexdigest()]
    return result


def changes(baseline: dict, current: dict) -> dict[str, list[str]]:
    return {
        "added": sorted(set(current) - set(baseline)),
        "deleted": sorted(set(baseline) - set(current)),
        "modified": sorted(p for p in set(current) & set(baseline) if current[p][1] != baseline[p][1]),
    }


def changes_summary(ch: dict[str, list[str]], limit: int = 40) -> str:
    lines = []
    for kind in ("added", "modified", "deleted"):
        for p in ch[kind][:limit]:
            lines.append(f"- {kind}: `{p}`")
        if len(ch[kind]) > limit:
            lines.append(f"- … {len(ch[kind]) - limit} more {kind}")
    return "\n".join(lines) or "- no file changes since the run started"


# ---------------------------------------------------------------- task state

def ensure_task_state(paths: RunPaths, task: str) -> None:
    if paths.state.exists():
        return
    paths.state.parent.mkdir(parents=True, exist_ok=True)
    template = (PKG / "templates" / "task-state.md").read_text(encoding="utf-8")
    template = template.replace("<Task title>", task.splitlines()[0][:80])
    paths.state.write_text(template, encoding="utf-8")


def render(template_name: str, values: dict) -> str:
    text = (PKG / "templates" / "orchestration" / template_name).read_text(encoding="utf-8")
    for k, v in values.items():
        text = text.replace("{{" + k + "}}", str(v))
    return text


def _trim(text: str, max_chars: int) -> str:
    return text if len(text) <= max_chars else text[: max_chars - 40] + "\n… (trimmed; see the file itself)\n"


def recent_activity(events: list[dict], limit: int = 15) -> str:
    rows = []
    for e in events:
        if e.get("kind") != "agent":
            continue
        t, d = e.get("type"), e.get("data", {})
        if t == "tool":
            code = d.get("exit_code")
            rows.append(f"- [{e.get('provider')} #{e.get('attempt')}] {d.get('name')}: `{d.get('summary', '')}`"
                        + (f" → exit {code}" if code is not None else ""))
        elif t in ("error", "outage", "limit_reached", "auth_failure"):
            rows.append(f"- [{e.get('provider')} #{e.get('attempt')}] {t}: {d.get('detail') or d.get('window') or ''}")
    return "\n".join(rows[-limit:]) or "- none recorded"


def last_message(events: list[dict]) -> str:
    for e in reversed(events):
        if e.get("kind") == "agent" and e.get("type") == "message":
            return e["data"].get("text", "")
    return ""


def _section(markdown: str, title: str) -> str:
    m = re.search(rf"^## {re.escape(title)}\s*\n(.*?)(?=^## |\Z)", markdown, re.S | re.M)
    return m.group(1).strip() if m else ""


# Section budgets in characters (about 4 characters per token). Rules, next action, lessons and the
# user's answers are never trimmed; the large, re-readable sources are.
BUDGETS = {"task": 2500, "state": 3500, "changes": 1500, "activity": 1500, "last_message": 1000, "history": 800,
           "check": 1500}


def build_packet(paths: RunPaths, run: dict, events: list[dict], ch: dict, values: dict) -> tuple[str, int, bool]:
    """Assemble the continuation brief. Returns (text, secrets_redacted, state_stale).

    Every source is redacted before it is trimmed, so a cut can never split a secret past the scanner.
    """
    secrets = 0

    def clean(text: str, budget: int | None = None) -> str:
        nonlocal secrets
        text, n = redact(text or "")
        secrets += n
        return _trim(text, budget) if budget else text

    state_raw = paths.state.read_text(encoding="utf-8") if paths.state.exists() else "(missing)"
    last_change_ts = max((e["ts"] for e in events if e.get("kind") == "snapshot" and e.get("changed")), default=0)
    state_mtime = paths.state.stat().st_mtime if paths.state.exists() else 0
    stale = last_change_ts > state_mtime + 1
    history = run.get("history", [])[-10:]
    check = run.get("last_check") or {}
    check_line = (f"`{check.get('cmd')}` → {'passed' if check.get('ok') else 'failed'} (exit {check.get('code')})"
                  if check else "no check has run yet")
    if check and not check.get("ok") and check.get("tail"):
        check_line += "\n\nThe runner ran it outside your sandbox. End of its output:\n```\n" + clean(check["tail"], BUDGETS["check"]) + "\n```"
    body = render("relay-continue.md", {
        **values,
        "task": clean(values.get("task", ""), BUDGETS["task"]),
        "next_action": clean(_section(state_raw, "Next action")) or "(not recorded; work it out from the files)",
        "lessons": clean(_section(state_raw, "Lessons")) or "- none recorded",
        "state": clean(state_raw, BUDGETS["state"]),
        "stale_note": ("**The state file is older than the latest file changes. Rebuild 'in progress' from the "
                       "changes and activity below before trusting it.**" if stale else "The state file is current."),
        "changes": clean(changes_summary(ch), BUDGETS["changes"]),
        "activity": clean(recent_activity(events), BUDGETS["activity"]),
        "last_message": clean(last_message(events), BUDGETS["last_message"]) or "(none)",
        "last_check": check_line,
        "answers": clean("\n".join(f"- Q: {x['q']}\n  A (user): {x['a']}" for x in run.get("answers", []))) or "- none",
        "history": clean("\n".join(f"- attempt {h['attempt']}: {h['provider']} — {h['outcome']}" for h in history),
                         BUDGETS["history"]) or "- none",
    })
    return body, secrets, stale
