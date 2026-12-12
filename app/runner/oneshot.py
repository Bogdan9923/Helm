"""One-shot mode (maintainer/design/one-shot-mode.md, TODO W-20): a whole app or task from one line.

The super orchestrator turns a single line into a finished, checked result, with cells doing the work:
  1. think: a thinking team (product, architecture, skeptic) looks at the line separately, as a planning
     council does (runner/council.py), each writing a proposal;
  2. decide: the planner session merges them into a spec (with every assumption listed) and an army plan;
  3. checkpoint: depending on the autonomy mode, the user approves the spec and plan once;
  4. build: the army runs the plan's cells in waves;
  5. finish: one session runs the check, has the work reviewed (critic and conservative), fixes what the
     review and the check find, and writes the report.
The run's progress is saved in .ai-work/runs/<oneshot-id>/oneshot.json, so `oneshot --resume` continues it.
"""
from __future__ import annotations

import glob
import json
import subprocess
from datetime import datetime
from pathlib import Path

AUTONOMY = ("checkpoint", "autonomous", "big-decisions")
DEFAULT_AUTONOMY = "checkpoint"
PHASES = ("think", "decide", "checkpoint", "build", "finish", "release", "done")
RELEASE = ("none", "ship", "deploy", "both")  # the user's answer to the last question (W-44)
RELEASE_QUESTION = ("The run is done; the report is {report}, with how to deploy it by hand. Do you also want: "
                    "ship = prepare a release (version, changelog, release notes; nothing committed) · "
                    "deploy = write deploy instructions, a runbook (nothing deployed) · both · no?")
# What a cell is told when it asks during the build in `checkpoint` and `autonomous` modes: the user approved
# (or waived) decisions up front, so cells decide and list their choice instead of waiting.
AUTO_ANSWER = ("No one will answer during this one-shot build. Decide yourself, following the spec and the plan, "
               "choose the simplest option that meets them, and add it to the Assumptions section of your state "
               "file with a one-line reason. Then continue.")

ROLES = {
    "product": (
        "what it must do",
        "Turn the one-line request into what the result must do: who uses it, the main use cases, the features "
        "in scope and out of scope for a first version, and concrete acceptance criteria that a test or a person "
        "can check. Keep the first version small but complete. List every guess you make as an assumption with a "
        "one-line reason, and any choice the user really should make."),
    "architecture": (
        "stack, structure and interfaces",
        "Choose how to build it: language and framework (prefer what the project already uses; for a new app, "
        "prefer few, well-known dependencies), the folder and module structure, the data model, and the "
        "interfaces between the parts, with the file each part lives in. Say how to run it and how to test it, "
        "with exact commands. List every guess as an assumption with a one-line reason."),
    "skeptic": (
        "risks and verification",
        "Look for what will go wrong: unclear requirements, risky choices, security and data problems, parts "
        "that are harder than they look, and how each part and the whole will be verified (tests, a smoke run). "
        "Look for parts whose checks share a port, database, device or fixed path. For each risk, say how the "
        "plan should handle it. Rank the risks, most serious first."),
}
CLAIMS = (" Mark each finding confirmed (you saw it), likely or suspected, and say what you didn't check "
          "(.ai-rules/guides/workflow.md).")
ROLES = {role: (topic, job + CLAIMS) for role, (topic, job) in ROLES.items()}


def new_id() -> str:
    return "oneshot-" + datetime.now().strftime("%Y%m%d-%H%M%S")


def state_path(project: Path, oneshot_id: str) -> Path:
    return Path(project) / ".ai-work" / "runs" / oneshot_id / "oneshot.json"


def load(project: Path, oneshot_id: str) -> dict | None:
    try:
        return json.loads(state_path(project, oneshot_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save(project: Path, state: dict) -> None:
    path = state_path(project, state["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(path)


LAYOUT = 2  # one folder per run (W-44); a run recorded before has no `layout` and keeps its old paths


def paths(oneshot_id: str, layout: int = 1) -> dict:
    """The run's files, relative to the project. Layout 2 (W-44): everything in `tasks/<oneshot-id>/`, the thinking
    team's proposals in its `council/` (runner/council.py). Layout 1: the files the first runs wrote."""
    if layout >= 2:
        d = f"tasks/{oneshot_id}"
        return {"dir": d, "plan_id": oneshot_id, "spec": f"{d}/spec.md", "design": f"{d}/design.md",
                "plan": f"{d}/plan.json", "plan_md": f"{d}/plan.md", "review": f"{d}/review.md",
                "report": f"{d}/report.md", "release": f"{d}/release.md"}
    plan_id = oneshot_id[len("oneshot-"):]
    plan = f"tasks/{plan_id}-run-plan.json"
    return {"dir": "tasks", "plan_id": plan_id, "spec": f"tasks/{oneshot_id}-spec.md",
            "design": f"tasks/{oneshot_id}-design.md", "plan": plan, "plan_md": plan[:-5] + ".md",
            "review": f"tasks/{oneshot_id}-review.md", "report": f"tasks/{oneshot_id}-report.md",
            "release": f"tasks/{oneshot_id}-release.md"}


def files(project: Path, state) -> dict:
    """The run's files: `state` is the run's saved state, or its id (then read from the project)."""
    if isinstance(state, str):
        state = load(project, state) or {"id": state}
    return paths(state["id"], state.get("layout", 1))


def finished(state: dict) -> bool:
    """The work is built, checked and reported: the run is done, or only its release question is left."""
    return state.get("phase") in ("release", "done")


def release_choice(answer: str | None) -> str:
    """The user's answer to the release question, as one of RELEASE. No answer is "none"."""
    text = " ".join(str(answer or "").lower().replace(",", " ").split())
    if text.startswith("both") or ("ship" in text and "deploy" in text):
        return "both"
    for word in ("ship", "deploy"):
        if text.startswith(word):
            return word
    return "none"


def autonomy_of(cli_value: str | None, cfg: dict) -> str:
    value = cli_value or ((cfg.get("oneshot") or {}).get("autonomy")) or DEFAULT_AUTONOMY
    if value not in AUTONOMY:
        raise ValueError(f"autonomy must be one of {', '.join(AUTONOMY)} (got '{value}')")
    return value


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def create_new_app(folder: Path, line: str) -> list[str]:
    """A fresh folder for a new app: git init and one first commit (army mode needs a commit). Returns notes.
    Refuses a folder that already has files in it."""
    folder = Path(folder)
    if folder.exists() and any(folder.iterdir()):
        raise ValueError(f"{folder} isn't empty; give a new folder, or use --project for an existing one")
    folder.mkdir(parents=True, exist_ok=True)
    notes = []
    if _git(["init", "-q"], folder).returncode != 0:
        raise ValueError(f"git init failed in {folder}")
    (folder / "README.md").write_text(f"# {folder.name}\n\nBuilt by an ai-rules one-shot run from this request:\n\n"
                                      f"> {line}\n", encoding="utf-8")
    _git(["add", "README.md"], folder)
    r = _git(["commit", "-q", "-m", "Start: the one-shot request"], folder)
    if r.returncode != 0:  # no git identity on this machine: commit this first commit under a local one
        r = _git(["-c", "user.name=ai-rules one-shot", "-c", "user.email=oneshot@localhost", "commit", "-q",
                  "-m", "Start: the one-shot request"], folder)
        notes.append("git has no user name or email here, so the first commit uses 'ai-rules one-shot'")
    if r.returncode != 0:
        raise ValueError(f"the first commit failed: {r.stderr.strip()[-300:]}")
    from . import trust  # the runner made this folder: let Claude Code honour its allow-list (W-37, W-49)
    notes += [f"not marked trusted for Claude Code: {p}" for p in trust.trust(folder)]
    return notes


# ---------------------------------------------------------------- requests the user adds during a run (W-21)
# The web app's supervisor chat is the only way to change the task list. It records each request in
# requests.json (the app writes that file); the run records which requests it used in its own state:
# `requests_planned` (given to a planning session) and `requests_finish` (given to the finishing session).

def requests_path(project: Path, oneshot_id: str) -> Path:
    return Path(project) / ".ai-work" / "runs" / oneshot_id / "requests.json"


def load_requests(project: Path, oneshot_id: str) -> list[dict]:
    try:
        data = json.loads(requests_path(project, oneshot_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [r for r in data if isinstance(r, dict) and r.get("id") and r.get("text")] if isinstance(data, list) else []


def open_requests(project: Path, state: dict, used_key: str | None = None) -> list[dict]:
    """Requests not withdrawn and not yet handed to a session (of the kind `used_key`, or of either kind)."""
    used = set(state.get("requests_finish") or [])
    used |= set(state.get(used_key) or []) if used_key else set(state.get("requests_planned") or [])
    return [r for r in load_requests(project, state["id"]) if r.get("status") != "withdrawn" and r["id"] not in used]


def requests_text(items: list[dict], intro: str) -> str:
    if not items:
        return ""
    return "\n" + intro + "\n" + "".join(f"- {r['text']}\n" for r in items)


# ---------------------------------------------------------------- after a partial build (W-28)

def build_record(project: Path, state: dict) -> dict | None:
    """The build army's record, or None."""
    army = state.get("build_army")
    if not army:
        return None
    try:
        return json.loads((Path(project) / ".ai-work" / "runs" / army / "army.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def skipped_path(project: Path, oneshot_id: str) -> Path:
    return Path(project) / ".ai-work" / "runs" / oneshot_id / "skipped.json"


def skipped_cells(project: Path, state: dict) -> list[str]:
    """Plan cells the user chose to skip in the supervisor chat (W-29). The app writes the file; the run only reads
    it, so a run saving its own state never loses a skip."""
    try:
        data = json.loads(skipped_path(project, state["id"]).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [str(c) for c in data] if isinstance(data, list) else []


def unbuilt_cells(project: Path, state: dict, plan: dict) -> list[dict]:
    """The plan's cells the build didn't merge (blocked, partial or stopped build), without those the user skipped."""
    rec = build_record(project, state) or {}
    cells = rec.get("cells") or {}
    skipped = set(skipped_cells(project, state))
    return [c for c in plan.get("cells", []) if (cells.get(c["id"]) or {}).get("status") != "integrated"
            and c["id"] not in skipped]


def owned_files_exist(project: Path, cell: dict) -> bool:
    """True when every `owns` pattern of the cell matches at least one file in the project."""
    pats = cell.get("owns") or []
    if not pats:
        return False
    for pat in pats:
        if not any(Path(m).is_file() for m in glob.glob(str(Path(project) / pat), recursive=True)):
            return False
    return True


def build_note(plan_path: str, status: str | None, reason: str | None, unbuilt: list[dict],
               skipped: list[str] = ()) -> str:
    """The finishing session's first sentence about the build: all merged, or which cells it must still build."""
    skip = (f"\n\nThe user chose to skip these cells: {', '.join(f'`{s}`' for s in skipped)}. Don't build them, and "
            "don't count their acceptance criteria as failed: list them in the report as skipped by the user."
            if skipped else "")
    if not unbuilt:
        return f"The plan, `{plan_path}`, has been built: its cells' work is merged into this project." + skip
    why = f" ({reason})" if reason else ""
    lines = [f"The plan, `{plan_path}`, was built only in part: the build ended {status or 'early'}{why}. "
             "**These cells weren't built. Build them first**, following each one's objective, contracts and owned "
             "files in the plan, as the cell would have:"]
    lines += [f"- `{c['id']}`: {' '.join(str(c.get('objective', '')).split())[:300]}" for c in unbuilt]
    return "\n".join(lines) + skip


def how_to_run(report_text: str, limit: int = 1500) -> str:
    """The report's 'how to run' section (the finishing session writes one), or ''."""
    lines = report_text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("#") and "run" in line.lower():
            level = len(line) - len(line.lstrip("#"))
            body = []
            for nxt in lines[i + 1:]:
                if nxt.startswith("#") and len(nxt) - len(nxt.lstrip("#")) <= level:
                    break
                body.append(nxt)
            while body and body[-1].strip() in ("", "---", "***"):  # a closing rule isn't part of it
                body.pop()
            text = "\n".join(body).strip()
            return text[:limit] + (" …" if len(text) > limit else "")
    return ""
