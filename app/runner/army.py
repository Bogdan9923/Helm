"""Army mode (M2 v1): run a validated plan as parallel cells, each one a relay run in its own git worktree.

The runner is the super orchestrator. Cells never talk to each other or to the user. Their
questions are queued and asked on the main console, labelled with the cell. A cell's work reaches
the project only through the runner, in four steps:
- changed files are found by hashing (symlinks are recorded as links, never followed);
- every changed path must be inside the cell's `owns` globs;
- every target in the project must still be what the cell started from: an added path must not
  exist at all (this also catches ignored files and case variants), and no folder on the way may
  be a symlink;
- files are copied, deletions first, each through a temp file and `os.replace`.
A merge is idempotent: files that already hold the cell's version are skipped, so an
interrupted merge finishes on resume.
Plan: maintainer/design/agent-orchestration-plan.md ("M2 v1").
"""
from __future__ import annotations

import fnmatch
import hashlib
import copy
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import drivers as dv
from .relay import UI, Relay
from .state import WORK_DIR, atomic_write, redact, render
from .threads import CellInbox, Thread

# Never synced, collected or merged: git, the runner's work folder, and caches that tests and tools
# leave behind (in projects that don't ignore them they'd otherwise reject a cell).
ARMY_SKIP = {".git", WORK_DIR, "__pycache__", "node_modules", ".venv", "venv", ".pytest_cache", ".mypy_cache",
             ".ruff_cache", ".tox"}
PROTECTED = (".git", WORK_DIR, ".agents", ".codex", ".claude", ".helm", ".ai-rules")  # .ai-rules: before W-56
WIN_DEVICES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
KNOWN_PROVIDERS = ("codex", "claude")
DONE = ("done", "done-unverified")
def user_skips(army_dir: Path) -> set[str]:
    """Cells the user chose to skip (W-29): `skip.json` in the army's folder, or the file a one-shot run names in
    HELM_SKIP_FILE (the web app's supervisor writes it). Read before each wave."""
    out: set[str] = set()
    for path in (Path(army_dir) / "skip.json", os.environ.get("HELM_SKIP_FILE")):
        if not path:
            continue
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, list):
            out |= {str(c) for c in data}
    return out


RESUMABLE = ("pending", "running", "paused", "waiting-user", "blocked", "locked", "skipped", "failed", "stopped")
# Finished cells whose merge didn't happen or didn't succeed: a resume tries the merge again (after the
# user fixed the files in the kept worktree, or in the project).
REMERGE = (*DONE, "rejected", "conflict", "merge-failed")
CELL_KEYS = {"id", "objective", "owns", "reads", "contracts", "providers", "check", "depends_on", "recipe",
             "effort", "effort_reason", "effort_override", "agent", "exclusive", "title", "summary", "mode", "team",
             "agents", "skill"}
CELL_SKILLS = ("implement", "document")  # the workflow skill a cell works with (W-44); "" for none
CELL_MODES = ("worker", "supervisor")  # W-35: the session does the work, or leads agents it picks per task
PLAN_KEYS = {"version", "goal", "conventions", "check", "max_parallel", "cells"}


class ArmyError(RuntimeError):
    pass


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


# ---------------------------------------------------------------- globs and the plan

def _is_glob(g: str) -> bool:
    return "*" in g or "?" in g or g.endswith("/")


def _literal_prefix(g: str) -> str:
    m = re.search(r"[*?]", g)
    return g[: m.start()] if m else g


def _glob_re(g: str) -> re.Pattern:
    """`**` crosses folders, `*` and `?` don't; everything else (including `[slug]`) is literal."""
    out, i = "", 0
    while i < len(g):
        if g.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif g.startswith("**", i):
            out, i = out + ".*", i + 2
        elif g[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif g[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(g[i]), i + 1
    return re.compile(out + r"\Z")


def owned(path: str, globs: list[str]) -> bool:
    for g in globs:
        if g.endswith("/"):
            if path.startswith(g):
                return True
        elif not _is_glob(g):
            if path == g or path.startswith(g + "/"):  # a plain path owns that file or that whole folder
                return True
        elif _glob_re(g).match(path):
            return True
    return False


def globs_overlap(a: list[str], b: list[str]) -> list[str]:
    """Conservative static test, case-insensitive (Windows and macOS file systems are). The merge
    still re-checks every file at run time, so a miss here can't overwrite anything."""
    hits = []
    for x0 in a:
        for y0 in b:
            x, y = _fold(x0), _fold(y0)
            gx, gy = _is_glob(x), _is_glob(y)
            if not gx and not gy:
                clash = x == y or x.startswith(y + "/") or y.startswith(x + "/")
            elif not gx or not gy:
                lit, pat = (x, y) if not gx else (y, x)
                clash = (owned(lit, [pat]) or owned(lit + "/x", [pat]) or owned(lit + "/x/x", [pat])
                         or _literal_prefix(pat).startswith(lit + "/"))
            else:
                px, py = _literal_prefix(x), _literal_prefix(y)
                clash = px.startswith(py) or py.startswith(px)
            if clash:
                hits.append(f"{x0} ~ {y0}")
    return hits


def _owns_problem(g: str) -> str | None:
    if g != g.strip():
        return "has leading or trailing spaces"
    if g.startswith(("/", "\\", "./")) or ":" in g or "\\" in g:
        return "must be a relative '/'-separated path inside the project, without './'"
    parts = [p for p in g.rstrip("/").split("/")]
    if any(p in ("", ".", "..") for p in parts):
        return "has an empty, '.' or '..' part"
    if any(p.endswith((" ", ".")) or _fold(p.split(".")[0]) in WIN_DEVICES for p in parts):
        return "has a part Windows can't use (ends with a space or dot, or a device name such as 'con')"
    if g.startswith("**") or g in ("*", "*/"):
        return "covers the whole project; name the files or folders"
    first = _fold(parts[0])
    if any(first == p or (_is_glob(first) and _glob_re(first).match(p)) for p in PROTECTED):
        return "points into a protected folder (.git, .agents, .codex, .claude, .helm, .ai-work)"
    return None


def load_plan(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ArmyError(f"can't read the plan {path}: {e}") from e


def validate_plan(plan, providers: tuple = KNOWN_PROVIDERS) -> list[str]:
    errs: list[str] = []
    if not isinstance(plan, dict):
        return ["the plan must be a JSON object"]
    if plan.get("version") != 1:
        errs.append("version must be 1")
    for k in sorted(set(plan) - PLAN_KEYS):
        errs.append(f"unknown top-level key '{k}'")
    if not isinstance(plan.get("goal"), str) or not plan["goal"].strip():
        errs.append("goal must be a non-empty string")
    for k in ("conventions", "check"):
        if plan.get(k) is not None and not isinstance(plan[k], str):
            errs.append(f"{k} must be a string")
    mp = plan.get("max_parallel", 3)
    if not isinstance(mp, int) or isinstance(mp, bool) or not 1 <= mp <= 8:
        errs.append("max_parallel must be a whole number from 1 to 8")
    cells = plan.get("cells")
    if not isinstance(cells, list) or not cells:
        return errs + ["cells must be a non-empty list"]
    if len(cells) > 20:
        errs.append("at most 20 cells")
    seen: set[str] = set()
    for i, c in enumerate(cells):
        where = f"cell {i + 1}"
        if not isinstance(c, dict):
            errs.append(f"{where} must be an object")
            continue
        cid = c.get("id")
        if (not isinstance(cid, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", cid)
                or _fold(cid) in WIN_DEVICES):
            errs.append(f"{where}: id must be 1-40 letters, digits, '-' or '_' (not a Windows device name)")
            cid = f"#{i + 1}"
        elif _fold(cid) in seen:
            errs.append(f"duplicate cell id '{cid}' (ids are compared ignoring case)")
        seen.add(_fold(cid))
        where = f"cell '{cid}'"
        for k in sorted(set(c) - CELL_KEYS):
            errs.append(f"{where}: unknown key '{k}'")
        if not isinstance(c.get("objective"), str) or not c["objective"].strip():
            errs.append(f"{where}: objective must be a non-empty string")
        if "mode" in c and c["mode"] not in CELL_MODES:
            errs.append(f"{where}: mode must be one of {', '.join(CELL_MODES)}")
        if "skill" in c and c["skill"] not in CELL_SKILLS + ("",):
            errs.append(f"{where}: skill must be one of {', '.join(CELL_SKILLS)}, or \"\" for none")
        from .effort import LEVELS as _LEVELS
        from .subagents import KINDS as _KINDS
        if "agents" in c:  # the kinds of agent this cell's job needs (W-38); left out: every kind
            if (not isinstance(c["agents"], list) or len(set(map(str, c["agents"]))) != len(c["agents"])
                    or not all(k in _KINDS for k in c["agents"])):
                errs.append(f"{where}: agents must be a list of different kinds from {', '.join(_KINDS)} "
                            "(an empty list: the cell works alone)")
        if "team" in c:  # the levels the user fixed per kind of agent (W-36)
            team = c["team"]
            if not isinstance(team, dict) or not all(
                    k in _KINDS and isinstance(v, dict) and set(v) == {"level"} and v["level"] in _LEVELS
                    for k, v in team.items()):
                errs.append(f"{where}: team must be {{kind: {{\"level\": one of {', '.join(_LEVELS)}}}}} "
                            f"with kinds from {', '.join(_KINDS)}")
        for key, limit in (("title", 40), ("summary", 200)):  # shown to the user in the app (W-30)
            if key in c and (not isinstance(c[key], str) or not c[key].strip() or len(c[key]) > limit):
                errs.append(f"{where}: {key} must be a non-empty string of at most {limit} characters")
        owns = c.get("owns")
        if not isinstance(owns, list) or not owns or not all(isinstance(g, str) and g for g in owns):
            errs.append(f"{where}: owns must be a non-empty list of path globs")
        else:
            for g in owns:
                problem = _owns_problem(g)
                if problem:
                    errs.append(f"{where}: owns entry '{g}' {problem}")
        for k in ("reads", "depends_on", "providers"):
            v = c.get(k, [])
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                errs.append(f"{where}: {k} must be a list of strings")
        for p in c.get("providers", []) if isinstance(c.get("providers", []), list) else []:
            if p not in providers:
                errs.append(f"{where}: unknown provider '{p}' (allowed: {', '.join(providers)})")
        for k in ("check", "contracts", "recipe", "effort_reason"):
            if c.get(k) is not None and not isinstance(c[k], str):
                errs.append(f"{where}: {k} must be a string")
        if c.get("exclusive") is not None and not isinstance(c["exclusive"], bool):
            errs.append(f"{where}: exclusive must be true or false")
        from .effort import validate_cell
        errs += validate_cell(c, providers)
    if errs:
        return errs
    by_id = {c["id"]: c for c in cells}
    for c in cells:
        for d in c.get("depends_on", []):
            if d not in by_id:
                errs.append(f"cell '{c['id']}': depends on unknown cell '{d}'")
            elif d == c["id"]:
                errs.append(f"cell '{c['id']}': depends on itself")
    for i, a in enumerate(cells):
        for b in cells[i + 1:]:
            hits = globs_overlap(a["owns"], b["owns"])
            if hits:
                errs.append(f"cells '{a['id']}' and '{b['id']}' may own the same files: {'; '.join(hits[:3])}")
    if not errs:
        try:
            waves(plan)
        except ArmyError as e:
            errs.append(str(e))
    return errs


def waves(plan: dict) -> list[list[dict]]:
    """Topological layers: a cell runs in the first wave after all the cells it depends on."""
    remaining = {c["id"]: set(c.get("depends_on", [])) for c in plan["cells"]}
    order = [c["id"] for c in plan["cells"]]
    by_id = {c["id"]: c for c in plan["cells"]}
    placed: set[str] = set()
    out = []
    while remaining:
        layer = [cid for cid in order if cid in remaining and remaining[cid] <= placed]
        if not layer:
            raise ArmyError(f"depends_on has a cycle among: {', '.join(sorted(remaining))}")
        out.append([by_id[cid] for cid in layer])
        placed |= set(layer)
        for cid in layer:
            del remaining[cid]
    return out


def describe(plan: dict) -> str:
    """Everything the user approves, including every command the plan will run."""
    lines = [f"Goal: {plan['goal']}", f"Integration check (runs in your project): {plan.get('check') or 'none'}",
             f"Parallel cells at most: {plan.get('max_parallel', 3)}"]
    for n, wave in enumerate(waves(plan), 1):
        lines.append(f"Wave {n}:")
        for c in wave:
            lines.append(f"  - {c['id']}: {c['objective'].splitlines()[0][:100]}")
            lines.append(f"      owns {', '.join(c['owns'])} · providers {', '.join(c.get('providers') or ['default'])}"
                         + (f" · after {', '.join(c['depends_on'])}" if c.get("depends_on") else ""))
            if c.get("check"):
                lines.append(f"      cell check (runs in its worktree): {c['check']}")
            from .effort import decide, describe as describe_effort
            d = decide(plan, c)
            lines.append(f"      {describe_effort(d, c.get('agent'))} — {'; '.join(d['reasons'])}")
    return "\n".join(lines)


# ---------------------------------------------------------------- snapshots

def _skipped(rel: str) -> bool:
    return bool({_fold(p) for p in rel.split("/")} & {_fold(s) for s in ARMY_SKIP})


def _entry(p: Path) -> list | None:
    """['f', size, sha256] for a regular file, ['l', target] for a symlink, None for missing or a folder."""
    if p.is_symlink():
        return ["l", os.readlink(p)]
    if not p.is_file():
        return None
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return ["f", p.stat().st_size, h.hexdigest()]


def _listing(root: Path) -> list[str]:
    if not (root / ".git").exists():  # without it git would silently list the parent repository instead
        raise ArmyError(f"{root} is not a git worktree any more (its .git is missing)")
    top = _git(["rev-parse", "--show-toplevel"], root)
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != root.resolve():
        raise ArmyError(f"{root} is not the top of a git worktree")
    try:
        r = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=root, capture_output=True,
                           timeout=600)
    except (OSError, subprocess.SubprocessError) as e:
        raise ArmyError(f"can't list the files in {root}: {e}") from e
    if r.returncode != 0:
        raise ArmyError(f"can't list the files in {root}: {r.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    return [p for p in r.stdout.decode("utf-8", "replace").split("\0") if p and not _skipped(p.rstrip("/"))]


def snapshot(root: Path, also=()) -> dict:
    """Entries for every non-ignored file, plus the paths in `also` (so a file that a cell's own
    .gitignore change hides still counts as present). Never guesses: a missing folder is an error."""
    if not root.is_dir():
        raise ArmyError(f"{root} is missing")
    out = {}
    for rel in set(_listing(root)) | set(also):
        try:
            e = _entry(root / rel)
        except OSError as err:
            raise ArmyError(f"can't read {rel}: {err}") from err
        if e:
            out[rel] = e
    return out


def diff(baseline: dict, after: dict, exclude: set[str]) -> dict:
    return {"added": sorted(p for p in set(after) - set(baseline) if p not in exclude),
            "deleted": sorted(p for p in set(baseline) - set(after) if p not in exclude),
            "modified": sorted(p for p in set(after) & set(baseline) if after[p] != baseline[p] and p not in exclude)}


def changed_paths(ch: dict) -> list[str]:
    return sorted(ch["added"] + ch["modified"] + ch["deleted"])


# ---------------------------------------------------------------- git worktrees

def _git(args: list[str], cwd: Path, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


def require_repo(project: Path) -> None:
    r = _git(["rev-parse", "--show-toplevel"], project)
    if r.returncode != 0:
        raise ArmyError(f"{project} is not a git repository; army mode needs one (`git init` and one commit)")
    if Path(r.stdout.strip()).resolve() != project.resolve():
        raise ArmyError(f"use the repository's top folder ({r.stdout.strip()}), not a subfolder")
    if _git(["rev-parse", "--verify", "--quiet", "HEAD"], project).returncode != 0:
        raise ArmyError("the repository has no commit yet; army mode needs at least one")


OWNER_FILE = "army-owner"  # inside the worktree's own .ai-work/: which army run made it


def worktrees_root(project: Path) -> Path:
    """Where this project's cell worktrees live: outside the project (TODO W-14), so a check or a tool that
    scans the project never sees another cell's half-written files or a failed cell's kept copy.
    `worktrees/<folder name>-<hash of its path>/` in Helm's data folder (runner/datahome.py, W-55; it was
    ~/.ai-rules/worktrees/ before); HELM_WORKTREES moves the base (tests)."""
    from runner import datahome
    base = Path(os.environ.get("HELM_WORKTREES") or datahome.folder("worktrees")).expanduser()
    resolved = Path(project).resolve()
    key = hashlib.sha256(str(resolved).lower().encode("utf-8")).hexdigest()[:8]
    name = re.sub(r"[^A-Za-z0-9._-]", "_", resolved.name)[:20] or "project"
    return base / f"{name}-{key}"


def legacy_worktrees_root(project: Path) -> Path:
    """Before W-14 (2026-11-09) worktrees lived inside the project. Old runs keep their recorded paths."""
    return Path(project) / WORK_DIR / "wt"


def create_worktree(project: Path, path: Path, owner: str = "") -> None:
    """Callers serialise all `git worktree` commands (Army._git_lock) and prune before a wave."""
    if path.exists():
        marker = path / WORK_DIR / OWNER_FILE
        found = marker.read_text(encoding="utf-8").strip() if marker.exists() else ""
        if found and found != owner:
            raise ArmyError(f"{path} belongs to army run {found}; not touching it")
        remove_worktree(project, path)
    if path.exists():
        raise ArmyError(f"can't reuse {path}: a leftover folder is still there (a program may hold a file "
                        "open); close it or delete the folder, then resume")
    path.parent.mkdir(parents=True, exist_ok=True)
    r = _git(["worktree", "add", "--detach", str(path), "HEAD"], project, timeout=600)
    if r.returncode != 0:
        raise ArmyError(f"git worktree add failed: {r.stderr.strip()[-400:]}")
    if owner:
        (path / WORK_DIR).mkdir(exist_ok=True)
        (path / WORK_DIR / OWNER_FILE).write_text(owner, encoding="utf-8")
    from . import trust  # a copy of a trusted project is trusted too, so its sessions keep the allow-list (W-37)
    trust.trust_copy(path, project)


def sweep_empty_worktree_folders(project: Path) -> list[str]:
    """Remove empty folders under the worktree root (and the old in-project one) that no registered worktree
    uses: leftovers of crashed or old runs (TODO W-02). A folder with anything in it is never touched."""
    r = _git(["worktree", "list", "--porcelain"], project)
    live = {Path(line[len("worktree "):]).resolve() for line in r.stdout.splitlines() if line.startswith("worktree ")}
    removed = []
    for root in (worktrees_root(project), legacy_worktrees_root(project)):
        if root.is_dir():
            removed += _sweep(root, live)
    return removed


def _sweep(root: Path, live: set) -> list[str]:
    removed = []
    for run_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        for cell_dir in sorted(p for p in run_dir.iterdir() if p.is_dir()):
            if cell_dir.resolve() not in live and not any(cell_dir.iterdir()):
                try:
                    cell_dir.rmdir()
                    removed.append(cell_dir.relative_to(root).as_posix())
                except OSError:
                    pass
        if run_dir.resolve() not in live and not any(run_dir.iterdir()):
            try:
                run_dir.rmdir()
                removed.append(run_dir.relative_to(root).as_posix())
            except OSError:
                pass
    return removed


def cell_tmp_dir(wt: Path) -> Path:
    """A cell's own temp folder, next to its worktree, never inside it (it would count as changed files)."""
    return wt.parent / f"{wt.name}.tmp"


def cell_env(cid: str, army_id: str, tmp: Path) -> dict:
    """What a cell's sessions and its check see (TODO W-15): its own temp folder, so parallel cells' tests can't
    collide on temp file names, and its ids, so a project's tests can pick unique ports or database names."""
    return {"TMP": str(tmp), "TEMP": str(tmp), "TMPDIR": str(tmp), "HELM_CELL": cid, "HELM_RUN": army_id}


def remove_worktree(project: Path, path: Path) -> bool:
    """True when the folder is gone."""
    _git(["worktree", "remove", "--force", str(path)], project, timeout=600)
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
    _git(["worktree", "prune"], project)
    for folder in (path.parent, path.parent.parent):  # the run's folder, then the project's, once empty
        try:
            folder.rmdir()
        except OSError:
            break
    return not path.exists()


# ---------------------------------------------------------------- sync and merge

def _remove(root: Path, rel: str) -> None:
    p = root / rel
    if p.is_symlink() or p.is_file():
        p.unlink()
    d = p.parent
    while d != root and d.is_dir() and not d.is_symlink() and not any(d.iterdir()):  # tidy empty folders
        d.rmdir()
        d = d.parent


def _place(src: Path, dst: Path) -> None:
    """Copy a regular file into place through a temp file next to it, so the target is never half-written."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.parent / f".{dst.name}.ai-merge-{uuid.uuid4().hex[:6]}"
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            tmp.unlink()


def sync_into(project: Path, worktree: Path) -> tuple[dict, list[str]]:
    """Make the worktree's files match the project's current files, uncommitted and untracked work
    included (ignored files such as node_modules are not copied). Returns (baseline, notes)."""
    src = snapshot(project)
    dst = snapshot(worktree, also=src)
    notes = []
    for rel in sorted(set(dst) - set(src)):
        _remove(worktree, rel)
    for rel, e in sorted(src.items()):
        if dst.get(rel) == e:
            continue
        target = worktree / rel
        if target.is_symlink() or target.is_file():
            target.unlink()
        if e[0] == "f":
            _place(project / rel, target)
        else:
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(e[1], target)
            except OSError as err:
                notes.append(f"symlink {rel} not copied ({err})")
    return snapshot(worktree, also=src), notes


def plan_merge(project: Path, worktree: Path, baseline: dict, after: dict, ch: dict) -> tuple[list, list, list]:
    """Check a cell's changes against the project now. Returns (to_delete, to_copy, problems).
    Paths that already hold the cell's version are left out (the merge is idempotent)."""
    deleting = set(ch["deleted"])
    to_delete, to_copy, problems = [], [], []
    real_root = os.path.realpath(project)
    for rel in changed_paths(ch):
        new = after.get(rel)
        if new is not None and new[0] != "f":
            problems.append(f"{rel}: the cell made a symlink; only regular files are merged")
            continue
        parts = rel.split("/")
        bad_parent = None
        for i in range(1, len(parts)):
            q = project.joinpath(*parts[:i])
            if q.is_symlink():
                bad_parent = f"{rel}: '{'/'.join(parts[:i])}' is a symlink in your project"
                break
            if q.exists() and not q.is_dir() and "/".join(parts[:i]) not in deleting:
                bad_parent = f"{rel}: '{'/'.join(parts[:i])}' is a file in your project"
                break
        if bad_parent:
            problems.append(bad_parent)
            continue
        target = project / rel
        if not (os.path.realpath(target.parent) + os.sep).startswith(real_root + os.sep):
            problems.append(f"{rel}: resolves outside the project")
            continue
        if target.exists() and target.is_dir() and not target.is_symlink():
            problems.append(f"{rel}: is a folder in your project")
            continue
        cur = _entry(target)
        if cur == new:
            continue  # already merged
        if rel in ch["added"]:
            if os.path.lexists(target) or cur is not None:  # also ignored files and case variants
                problems.append(f"{rel}: already exists in your project")
                continue
        elif cur != baseline.get(rel):
            problems.append(f"{rel}: your project changed it since the cell started")
            continue
        if cur is not None and cur[0] == "l":
            problems.append(f"{rel}: is a symlink in your project")
            continue
        (to_delete if new is None else to_copy).append(rel)
    return to_delete, to_copy, problems


def apply_merge(project: Path, worktree: Path, to_delete: list[str], to_copy: list[str]) -> None:
    for rel in to_delete:
        _remove(project, rel)
    for rel in to_copy:
        _place(worktree / rel, project / rel)


# ---------------------------------------------------------------- console plumbing

class CellUI(UI):
    """What one cell's relay sees: labelled output, questions answered by the main console, the army's stop."""

    def __init__(self, army: "Army", cell_id: str):
        self.army, self.cell_id = army, cell_id

    def notify(self, text: str) -> None:
        self.army.notify(f"[{self.cell_id}] {text}")

    def ask(self, question: str) -> str | None:
        relay = self.army.relays.get(self.cell_id)
        # The agent's own question (the relay set waiting-user); runner approvals get no plan suggestion.
        agent_question = relay is not None and relay.run.get("status") == "waiting-user"
        return self.army.request_answer(self.cell_id, question, suggest=agent_question)

    def poll_command(self) -> str | None:
        if self.army.stop_event.is_set():
            return "stop"
        flags = self.army.flags[self.cell_id]
        if "restart" in flags:  # an urgent message: end this turn, start a fresh one with it
            flags.discard("restart")
            return "restart"
        if "switch" in flags:  # /switch in the cell console: this cell moves to its next ready provider
            flags.discard("switch")
            return "switch"
        if "pause" in flags or "stop" in flags:  # this cell only; the flag is read again when the relay ends
            return "stop"
        return None


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- the army run

class Army:
    def __init__(self, project: Path, plan: dict | None, ui: UI, driver_factory, policy_factory,
                 army_id: str | None = None, profile: str = "standard", keep_worktrees: bool = False,
                 preapproved_route: bool = False, providers: tuple = KNOWN_PROVIDERS, shared_limits=None,
                 brain=None, effort_profiles: dict | None = None):
        self.project = Path(project).resolve()
        self.ui = ui
        self.driver_factory = driver_factory  # (cell_id, provider) -> Driver
        self.policy_factory = policy_factory  # (providers or None) -> Policy
        self.keep = keep_worktrees
        self.preapproved_route = preapproved_route
        self.shared_limits = shared_limits
        self.allowed_providers = tuple(providers)
        self.consented: set[str] | None = None  # providers the user agreed to send files to (None: not tracked)
        self.record_consent = None  # (provider) -> None, set by the CLI to save a new consent
        from .effort import profiles as effort_profiles_from
        self.effort_profiles = effort_profiles or effort_profiles_from({})
        self.stop_event = threading.Event()
        self.questions: queue.Queue = queue.Queue()
        self._lock = threading.RLock()  # guards self.rec and saving
        self._git_lock = threading.Lock()  # one `git worktree` command at a time (they share .git/worktrees)
        self._print_lock = threading.Lock()
        self._asking = False
        self._held: list[str] = []
        self.army_id = army_id or "army-" + datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        self.dir = self.project / WORK_DIR / "runs" / self.army_id
        self.record_path = self.dir / "army.json"
        if self.record_path.exists():
            self.rec = json.loads(self.record_path.read_text(encoding="utf-8"))
            self.plan = self.rec["plan"]
        else:
            if plan is None:
                raise ArmyError(f"no army run {self.army_id} in this project")
            errs = validate_plan(plan, tuple(providers))
            if errs:
                raise ArmyError("the plan is not valid:\n- " + "\n- ".join(errs))
            self.plan = plan
            short = hashlib.sha256(self.army_id.encode()).hexdigest()[:8]
            self.rec = {"army_id": self.army_id, "status": "new", "profile": profile, "plan": plan,
                        "started": _now(), "waves": [[c["id"] for c in w] for w in waves(plan)],
                        "check_due": False, "checks": [],
                        "cells": {c["id"]: {"status": "pending", "wave": n + 1, "run_id": None,
                                            "worktree": str(worktrees_root(self.project) / short
                                                            / str(plan["cells"].index(c) + 1)),
                                            "worktree_live": False, "provider": None, "attempts": 0,
                                            "check": None, "changed": [], "detail": "", "state_file": None,
                                            "relay_status": None}
                                  for n, w in enumerate(waves(plan)) for c in w}}
        self.board_path = self.dir / "board.md"
        self.auth_problem: str | None = None  # set when a cell stops on a sign-in problem (W-32)
        self._lock_path = self.project / WORK_DIR / "runs" / ".lock"
        self._have_lock = False
        # M3 cell console: one relayed thread per cell, per-cell commands, and the brain for summaries/checks.
        self.brain = brain
        if brain is not None:
            # Outside the project, so the brain's sessions load no project instructions, settings or MCP servers.
            from .accounts import home as accounts_home
            brain.workdir = accounts_home().parent / "brain" / self.army_id
            brain.cancel = self.stop_event
        self.threads = {cid: Thread(self.dir / "cells" / cid / "thread.jsonl") for cid in self.rec["cells"]}
        self.flags: dict[str, set] = {cid: set() for cid in self.rec["cells"]}
        self.relays: dict[str, Relay] = {}
        self.user_paused: set[str] = set()
        self.resume_requests: queue.Queue = queue.Queue()
        self.pending_questions: dict[str, dict] = {}  # cell -> its open question, answerable from the cell console

    # ------------------------------------------------------------ records and console

    def notify(self, text: str) -> None:
        with self._print_lock:
            if self._asking:  # don't scroll other cells' output over an open question
                self._held.append(text)
            else:
                self.ui.notify(text)

    def inbox_mode(self) -> bool:
        """Questions wait in the "needs you" inbox (key n) instead of interrupting, when someone can type."""
        return bool(getattr(self.ui, "interactive", False))

    def request_answer(self, cell_id: str, question: str, suggest: bool = False) -> str | None:
        """Called from a cell's thread; the main thread asks, so input never blocks a worker or Ctrl+C.
        In inbox mode the question waits for the user in the inbox, and meanwhile this (blocked) cell thread
        asks the brain whether the plan already states the answer."""
        if suggest and getattr(self, "auto_answer", None):  # one-shot: decisions were made up front (W-20)
            thread = self.threads.get(cell_id)
            if thread:
                qid = thread.add("cell", "question", question)
                thread.add("orchestrator", "answer", self.auto_answer, answers=qid, automatic=True)
            self.notify(f"[{cell_id}] asked: {question[:160]} → answered automatically (decide and list it)")
            return self.auto_answer
        item = {"cell": cell_id, "q": question, "done": threading.Event(), "answer": None, "asked": _now(),
                "suggestion": None, "suggesting": False}
        self.pending_questions[cell_id] = item
        self.questions.put(item)
        if suggest and self.brain is not None and self.inbox_mode():
            item["suggesting"] = True
            try:
                item["suggestion"] = self.brain.suggest(self.plan, cell_id, question, cancel=self.stop_event)
            except Exception:  # a suggestion is optional; never lose the question over it
                item["suggestion"] = None
            finally:
                item["suggesting"] = False
        while not item["done"].wait(0.2):
            # The run stops, or the user pauses or stops this cell while it waits: give up the question.
            if self.stop_event.is_set() or self.flags[cell_id] & {"pause", "stop"}:
                if self.pending_questions.get(cell_id) is item:
                    self.pending_questions.pop(cell_id, None)
                item["done"].set()
                return None
        return item["answer"]

    def open_questions(self) -> list[dict]:
        return sorted((q for q in list(self.pending_questions.values()) if not q["done"].is_set()),
                      key=lambda q: q.get("asked") or "")

    def _announce(self, item: dict) -> None:
        """Inbox mode: record the question and say so in one line; the cell waits, the console doesn't."""
        thread = self.threads.get(item["cell"])
        item["qid"] = thread.add("cell", "question", item["q"]) if thread else None
        n = len(self.open_questions())
        self.notify(f"[needs you] {item['cell']} asks: {item['q']}  → press n to answer ({n} open)")
        self._inbox_reminded = time.monotonic()

    def _remind(self) -> None:
        open_now = self.open_questions()
        if open_now and time.monotonic() - getattr(self, "_inbox_reminded", time.monotonic()) > 600:
            self.notify(f"[needs you] {len(open_now)} question(s) still open "
                        f"({', '.join(q['cell'] for q in open_now)}): press n.")
            self._inbox_reminded = time.monotonic()

    def _answer_pending(self) -> None:
        while True:
            try:
                item = self.questions.get_nowait()
            except queue.Empty:
                if self.inbox_mode():
                    self._remind()
                return
            if item["done"].is_set():  # already answered from the cell console
                continue
            if self.inbox_mode():
                self._announce(item)
                continue
            try:
                if not self.stop_event.is_set():
                    thread = self.threads.get(item["cell"])
                    qid = thread.add("cell", "question", item["q"]) if thread else None
                    with self._print_lock:
                        self._asking = True
                    try:
                        item["answer"] = self.ui.ask(f"[cell {item['cell']}] {item['q']}")
                        if thread:
                            thread.add("user", "answer", item["answer"] or "(no answer yet)", answers=qid)
                    finally:
                        with self._print_lock:
                            self._asking = False
                            held, self._held = self._held, []
                        for line in held:
                            self.ui.notify(line)
            finally:
                self.pending_questions.pop(item["cell"], None)
                item["done"].set()  # a Ctrl+C here propagates to _run_wave, which stops every cell

    def _set(self, cid: str, **fields) -> None:
        with self._lock:
            self.rec["cells"][cid].update(fields)
            self.save()

    def save(self) -> None:
        with self._lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            ignore = self.dir.parent / ".gitignore"
            if not ignore.exists():
                ignore.write_text("# Helm relay run records (local only)\n*\n", encoding="utf-8")
            atomic_write(self.record_path, json.dumps(self.rec, indent=2, default=str))
            atomic_write(self.board_path, self.board())

    def board(self) -> str:
        r = self.rec
        lines = [f"# Army run {r['army_id']}", "", f"**Goal:** {self.plan['goal'].splitlines()[0][:160]}",
                 f"**Status:** {r['status']} · profile {r['profile']} · "
                 f"integration check `{self.plan.get('check') or 'none configured'}`", ""]
        if r.get("block_reason") and r["status"] == "blocked":
            lines += [f"**Blocked:** {r['block_reason']}", ""]
        lines += ["| Cell | Wave | Status | Effort | Provider | Attempts | Cell check | Files | Notes |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for cid, c in r["cells"].items():
            notes = (c.get("detail") or "").replace("|", "/").replace("\n", " ")[:200]
            lines.append(f"| {cid} | {c['wave']} | {c['status']} | {c.get('effort') or '—'} | {c.get('provider') or '—'} "
                         f"| {c.get('attempts', 0)} "
                         f"| {c.get('check') or '—'} | {len(c.get('changed') or [])} | {notes} |")
        for chk in r.get("checks", [])[-5:]:
            lines += ["", f"**Check after wave {chk['wave']}:** `{chk['cmd']}` → {'passed' if chk['ok'] else 'failed'}"]
        kept = [(cid, c["worktree"]) for cid, c in r["cells"].items() if c.get("worktree_live")]
        if kept:
            lines += ["", f"**Worktrees kept** (inspect or fix, then `orchestrate.py army --project <project> --resume "
                      f"{r['army_id']}`):"] + [f"- {cid}: `{w}`" for cid, w in kept]
        return "\n".join(lines) + "\n"

    def _acquire_lock(self) -> None:
        from .relay import RunLocked, legacy_lock_check
        try:
            legacy_lock_check(self.project)
        except RunLocked as e:
            raise ArmyError(str(e)) from e
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self._lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w") as f:
                    f.write(f"{os.getpid()} {self.army_id}")
                self._have_lock = True
                return
            except FileExistsError:
                try:
                    pid = int(self._lock_path.read_text().split()[0])
                except (ValueError, IndexError, OSError):
                    pid = None
                if pid and dv.pid_alive(pid):
                    raise ArmyError(f"another relay or army run (pid {pid}) is active in this project")
                self._lock_path.unlink(missing_ok=True)
        raise ArmyError("could not take the project lock")

    # ------------------------------------------------------------ run

    def start(self) -> str:
        try:
            require_repo(self.project)
            self._acquire_lock()
        except ArmyError as e:
            self.notify(f"■ Not started: {e}")
            return "not-started"
        try:
            return self._run()
        except KeyboardInterrupt:
            self.stop_event.set()
            with self._lock:
                self.rec["status"] = "paused"
                self.save()
            raise
        finally:
            if self._have_lock:
                self._lock_path.unlink(missing_ok=True)
                self._have_lock = False

    def _block(self, reason: str, kind: str | None = None) -> str:
        with self._lock:
            self.rec["status"] = "blocked"
            self.rec["block_reason"] = reason
            if kind:
                self.rec["block_kind"] = kind
            else:
                self.rec.pop("block_kind", None)
            self.save()
        self.notify(f"BLOCKED: {reason}")
        return "blocked"

    def _run(self) -> str:
        with self._lock:
            self.rec["status"] = "running"
            self.rec.pop("block_reason", None)
            self.save()
        with self._git_lock:
            _git(["worktree", "prune"], self.project)
            swept = sweep_empty_worktree_folders(self.project)
        if swept:
            self.notify(f"Removed {len(swept)} empty leftover worktree folder(s): {', '.join(swept)}")
        by_id = {c["id"]: c for c in self.plan["cells"]}
        if (self.plan.get("check") and "check_baseline" not in self.rec and not self.stop_event.is_set()
                and not any(c["status"] == "integrated" for c in self.rec["cells"].values())):
            self._baseline()  # does the check pass before any cell's work? (W-27)
        last = len(self.rec["waves"])
        for n, wave_ids in enumerate(self.rec["waves"], 1):
            if self.stop_event.is_set():
                break
            todo, finished = [], []
            skips = user_skips(self.dir)
            for cid in wave_ids:
                c = self.rec["cells"][cid]
                if cid in skips and c["status"] in RESUMABLE and c["status"] != "running":
                    self._set(cid, status="skipped", detail="skipped: the user's choice")
                    continue
                if c["status"] in REMERGE and c.get("worktree_live"):
                    finished.append(by_id[cid])  # ran before; merge (again)
                    continue
                if c["status"] not in RESUMABLE:
                    continue
                missing = [d for d in by_id[cid].get("depends_on", [])
                           if self.rec["cells"][d]["status"] != "integrated"]
                if missing:
                    self._set(cid, status="skipped", detail=f"waits for {', '.join(missing)} to be merged")
                    continue
                todo.append(by_id[cid])
            if todo:
                shared = [c for c in todo if not c.get("exclusive")]
                alone = [c for c in todo if c.get("exclusive")]
                self.notify(f"== Wave {n}: {', '.join(c['id'] for c in shared)}"
                            + (f"; then alone: {', '.join(c['id'] for c in alone)}" if alone else ""))
                with self._git_lock:
                    _git(["worktree", "prune"], self.project)  # forget worktrees whose folders were deleted
                if shared:
                    self._run_wave(shared)
                for c in alone:  # exclusive: its check needs a port, database or device to itself (W-15)
                    if self.stop_event.is_set():
                        break
                    self.notify(f"[{c['id']}] runs alone (exclusive)")
                    self._run_wave([c])
            for cell in [c for c in self.plan["cells"] if c in todo or c in finished]:  # plan order, one at a time
                self._integrate(cell)
            if self.plan.get("check") and self.rec["check_due"] and not self.stop_event.is_set():
                if not self._check(n):
                    if n < last and not (self.rec.get("check_baseline") or {}).get("ok", True):
                        # it didn't pass before the run either: a later wave may add what it needs (the tests)
                        self.notify(f"The integration check doesn't pass yet after wave {n}; it didn't pass before "
                                    "the run either, so the next wave starts. It must pass after the last wave.")
                        continue
                    return self._block(f"the integration check failed after wave {n}; fix the project, then resume "
                                       "(the check runs again first)")
        if self.auth_problem:
            with self._git_lock:
                _git(["worktree", "prune"], self.project)
            return self._block(f"sign-in problem: {self.auth_problem} Cells that were running were stopped; their "
                               "work so far is kept.", kind="auth")
        statuses = [c["status"] for c in self.rec["cells"].values()]
        with self._lock:
            if all(s == "integrated" for s in statuses):
                if not self.plan.get("check"):
                    self.rec["status"] = "done-unverified"
                else:
                    self.rec["status"] = "paused" if self.rec["check_due"] else "done"
            elif self.stop_event.is_set():
                self.rec["status"] = "paused"
            else:
                self.rec["status"] = "partial"
            self.save()
        with self._git_lock:
            _git(["worktree", "prune"], self.project)
        return self.rec["status"]

    def _run_wave(self, cells: list[dict]) -> None:
        limit = int(self.plan.get("max_parallel", 3))
        pool = ThreadPoolExecutor(max_workers=limit, thread_name_prefix="cell")
        by_id = {c["id"]: c for c in cells}
        futures = {pool.submit(self._run_cell, c): c for c in cells}
        told_paused = False
        try:
            while not all(f.done() for f in futures) or (self.user_paused & set(by_id) and not self.stop_event.is_set()):
                try:
                    self._answer_pending()
                    while not self.resume_requests.empty():  # /resume from the cell console
                        cid = self.resume_requests.get_nowait()
                        if cid in self.user_paused and cid in by_id and not self.stop_event.is_set():
                            self.user_paused.discard(cid)
                            self.flags[cid].clear()
                            futures[pool.submit(self._run_cell, by_id[cid])] = by_id[cid]
                            told_paused = False
                    if all(f.done() for f in futures) and self.user_paused and not told_paused:
                        self.notify(f"Waiting for paused cell(s) {', '.join(sorted(self.user_paused))}: press c and "
                                    "/resume them, or q to stop.")
                        told_paused = True
                    cmd = self.ui.poll_command()
                    if cmd == "stop" and not self.stop_event.is_set():
                        self.notify("Stopping all cells (work so far is kept; resume with army --resume).")
                        self.stop_event.set()
                    elif cmd == "cells":
                        from .cellconsole import open_console
                        open_console(self)
                    elif cmd == "inbox":
                        from .cellconsole import open_inbox
                        open_inbox(self)
                    elif cmd == "switch":
                        self.notify("To switch one cell's provider, press c, open the cell and type /switch.")
                    service = getattr(self.ui, "service", None)  # the web app's bridge (runner/bridge.py)
                    if service:
                        service(self)
                    time.sleep(0.2)
                except KeyboardInterrupt:
                    if not self.stop_event.is_set():
                        self.notify("Interrupted: stopping all cells before exiting…")
                    self.stop_event.set()
                except Exception as e:  # the console or a question failed: report it, keep supervising the cells
                    self.notify(f"! Console error ({e!r}); the cells keep running.")
                    with self._print_lock:
                        self._asking = False
                    time.sleep(0.2)
            self._answer_pending()  # release anything still waiting
        except BaseException:
            self.stop_event.set()  # never leave cells waiting for a main thread that has gone
            raise
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        for f, c in futures.items():
            exc = None if f.cancelled() else f.exception()
            if exc is not None:
                self._set(c["id"], status="failed", detail=f"runner error: {exc!r}"[:300])

    def default_providers(self) -> list[str]:
        return list(self.policy_factory(None).providers)

    def cell_config(self, cid: str) -> dict:
        """What the plan says this cell runs on now: the single source of truth for its relay."""
        from .effort import decide, describe as describe_effort
        with self._lock:
            cell = next(c for c in self.plan["cells"] if c["id"] == cid)
            agent = dict(cell["agent"]) if cell.get("agent") else None
            decision = decide(self.plan, cell)
            providers = [agent["provider"]] if agent else list(cell.get("providers") or self.default_providers())
            if self.consented is not None:  # never widen to a provider this project hasn't agreed to
                providers = [p for p in providers if p in self.consented] or providers[:1]
            mode = cell.get("mode")
            team = copy.deepcopy(cell.get("team") or {})
            kinds = list(cell["agents"]) if isinstance(cell.get("agents"), list) else None  # None: every kind
            planned = decide(self.plan, {k: v for k, v in cell.items() if k != "effort_override"})
        policy = self.policy_factory(providers)
        # Cell supervisor mode (W-35), opt-in: the session leads and picks an agent per task. Never for a pinned
        # agent; small cells (planned min or low) work alone unless the plan says otherwise. A level the user
        # set for the cell (W-36: the strength of its lead session) becomes the supervisor's fixed level.
        from .effort import LEVELS, RANK
        supervisor = None
        if (not agent and policy.cell_supervisor_level in LEVELS
                and (mode == "supervisor" or (mode is None and policy.cell_mode == "supervisor"
                                              and RANK[planned["build"]] >= RANK["medium"]))):
            supervisor = decision["build"] if decision.get("source") == "user" else policy.cell_supervisor_level
        return {"effort": None if agent else decision, "agent": agent, "providers": providers,
                "supervisor": supervisor, "agents_from": planned["build"], "team": team, "kinds": kinds,
                "describe": describe_effort(planned if supervisor else decision, agent, supervisor)
                            + (" (fixed by you)" if supervisor and decision.get("source") == "user" else "")}

    def _cell_task(self, cell: dict, wt: Path | None = None) -> str:
        """The cell's brief. With its worktree (`wt`), the brief also hands it its workflow skill (W-44): the
        plan cell's `skill`, `implement` when the plan doesn't say, none for "" (a planning council)."""
        from . import skillref
        skill = cell.get("skill", "implement")
        how = skillref.line(wt, [skill]) if wt is not None and skill else ""
        return render("cell-brief.md", {"skill": f"- **How to work:** {how}\n" if how else "",
            "army_id": self.army_id, "cell_id": cell["id"], "goal": self.plan["goal"],
            "objective": cell["objective"], "owns": ", ".join(f"`{g}`" for g in cell["owns"]),
            "reads": ", ".join(f"`{g}`" for g in cell.get("reads", [])) or "anything you need (read-only)",
            "contracts": cell.get("contracts") or "none stated",
            "conventions": self.plan.get("conventions") or "follow the existing code",
            "recipe": cell.get("recipe") or "your choice: work alone, or use the agents this session lists",
            "check": f"`{cell['check']}`" if cell.get("check") else "none set; run the relevant tests yourself"})

    def _run_cell(self, cell: dict) -> None:
        if self.stop_event.is_set():  # queued behind max_parallel when q was pressed: don't start
            return
        cid = cell["id"]
        rec = self.rec["cells"][cid]
        wt = Path(rec["worktree"])
        cdir = self.dir / "cells" / cid
        cdir.mkdir(parents=True, exist_ok=True)
        base_file = cdir / "baseline.json"
        resume = bool(rec.get("run_id") and rec.get("worktree_live") and wt.is_dir() and base_file.exists())
        if not resume:
            self._set(cid, worktree_live=False)
            with self._git_lock:
                create_worktree(self.project, wt, owner=self.army_id)
            self._set(cid, worktree_live=True)
            baseline, notes = sync_into(self.project, wt)
            atomic_write(base_file, json.dumps(baseline))
            self._set(cid, run_id=f"{self.army_id}-{cid}", detail="; ".join(notes)[:300])
        conf = self.cell_config(cid)
        self._set(cid, status="running", effort=conf["describe"], supervisor=conf["supervisor"])
        cell_tmp = cell_tmp_dir(wt)
        cell_tmp.mkdir(parents=True, exist_ok=True)
        policy = self.policy_factory(conf["providers"])
        drivers = {p: self.driver_factory(cid, p) for p in policy.providers}
        inbox = CellInbox(cid, self.threads[cid], self.brain, on_post=self.notify,
                          on_delivered=lambda: self.flags[cid].discard("restart"), cancel=self.stop_event)
        relay = Relay(wt, self._cell_task(cell, wt), drivers, policy, CellUI(self, cid), run_id=rec["run_id"],
                      task_id=f"cell-{cid}", check_cmd=cell.get("check"), profile=self.rec["profile"],
                      preapproved_route=self.preapproved_route, shared_limits=self.shared_limits, inbox=inbox,
                      effort=conf["effort"], effort_profiles=self.effort_profiles, agent=conf["agent"],
                      supervisor=conf["supervisor"], team=conf["team"], agents_from=conf["agents_from"],
                      kinds=conf["kinds"],
                      config_source=lambda: self.cell_config(cid),
                      driver_factory=lambda p: self.driver_factory(cid, p),
                      env=cell_env(cid, self.army_id, cell_tmp))
        relay.run["task"] = self._cell_task(cell, wt)  # the current plan, including plan changes made in the console
        self.relays[cid] = relay
        if relay.run["status"] in DONE:
            status = relay.run["status"]
        else:
            if resume and relay.run["status"] != "new":
                relay.run["status"] = "resumed"
                relay.log.add("resumed", by="army")
            status = relay.start()
        if relay.raised_build():
            self._set(cid, effort=f"{self.cell_config(cid)['describe']} (raised to {relay.raised_build()} "
                                  "after trouble)")
        flags = self.flags[cid]
        if status == "paused" and "stop" in flags:
            status = "stopped"  # the user stopped this cell from its thread
            self.threads[cid].add("orchestrator", "note", "Stopped by you. Its work so far is kept in the worktree.")
        elif status == "paused" and "pause" in flags:
            self.user_paused.add(cid)
            self.threads[cid].add("orchestrator", "note", "Paused by you. /resume continues from where it stopped.")
        flags.discard("pause")
        flags.discard("stop")
        lc = relay.run.get("last_check")
        if relay.paths.state.exists():
            shutil.copy2(relay.paths.state, cdir / "state.md")

        if status == "blocked" and relay.run.get("block_kind") == "auth" and not self.auth_problem:
            # a sign-in problem fails every cell on this account: start no more, and say it once (W-32)
            self.auth_problem = relay.run.get("block_reason") or "a sign-in problem"
            self.notify(f"[{cid}] sign-in problem: no more cells start. {self.auth_problem}")
            self.stop_event.set()
        if relay.run.get("agents_used"):
            self._set(cid, agents_used=dict(relay.run["agents_used"]))  # which agents its sessions started (W-35)
        self._set(cid, status=status, relay_status=status, provider=relay.run.get("current"),
                  attempts=relay.run.get("attempt", 0), check=("passed" if lc["ok"] else "failed") if lc else None,
                  detail=(relay.run.get("block_reason", "") if status == "blocked"
                          else relay.run.get("pending_question") or ""),
                  state_file=relay.paths.state.relative_to(wt).as_posix())
        if status in DONE or status == "stopped":
            # Messages sent too late for the last turn: the status is final now, so new ones are answered from the
            # record by the console; drain what slipped in before that.
            from .cellconsole import answer_from_record
            while True:
                waiting = inbox.pending()
                if not waiting:
                    break
                for m in waiting:
                    answer_from_record(self, cid, m["id"], m["text"], say=False)
        self.notify(f"[{cid}] finished: {status}")

    def _integrate(self, cell: dict) -> None:
        cid = cell["id"]
        rec = self.rec["cells"][cid]
        if rec["status"] not in REMERGE or rec.get("relay_status") not in DONE:
            return
        wt = Path(rec["worktree"])
        try:
            baseline = json.loads((self.dir / "cells" / cid / "baseline.json").read_text(encoding="utf-8"))
            after = snapshot(wt, also=baseline)  # raises if the worktree is gone: never read that as "all deleted"
            ch = diff(baseline, after, exclude={rec.get("state_file") or ""})
            paths = changed_paths(ch)
            outside = [p for p in paths if not owned(p, cell["owns"])]
            if outside:
                self._set(cid, status="rejected", changed=paths,
                          detail=f"changed files it doesn't own: {', '.join(outside[:5])}" + (" …" if len(outside) > 5 else ""))
                self.notify(f"[{cid}] REJECTED, not merged: {rec['detail']}")
                return
            to_delete, to_copy, problems = plan_merge(self.project, wt, baseline, after, ch)
            if problems:
                self._set(cid, status="conflict", changed=paths, detail="; ".join(problems[:4])
                          + (" …" if len(problems) > 4 else ""))
                self.notify(f"[{cid}] CONFLICT, nothing merged: {rec['detail']}")
                return
            self._set(cid, status="merge-failed", changed=paths, detail="merge in progress")  # until it completes
            apply_merge(self.project, wt, to_delete, to_copy)
        except (ArmyError, OSError) as e:
            self._set(cid, status="merge-failed", detail=f"merge stopped: {e}"[:300])
            self.notify(f"[{cid}] MERGE FAILED: {e}. Resume retries it; files already merged are skipped.")
            return
        with self._lock:
            self.rec["check_due"] = True
            self._set(cid, status="integrated", detail=f"{len(paths)} file(s) merged"
                      + ("" if rec.get("check") else "; no cell check configured"))
        self.notify(f"[{cid}] merged {len(paths)} file(s) into the project")
        self._keep_sessions(cid, wt)
        if not self.keep:
            shutil.rmtree(cell_tmp_dir(wt), ignore_errors=True)
        with self._git_lock:
            removed = not self.keep and remove_worktree(self.project, wt)
        if removed:
            self._set(cid, worktree_live=False)

    def _keep_sessions(self, cid: str, wt: Path) -> None:
        """Copy the cell's session records (models, prompts, streams, run log) out of its worktree before the
        worktree is removed, to `cells/<cid>/sessions/`, so the audit trail survives the merge."""
        src = wt / WORK_DIR / "runs" / self.rec["cells"][cid]["run_id"]
        if not src.is_dir():
            return
        try:
            shutil.copytree(src, self.dir / "cells" / cid / "sessions", dirs_exist_ok=True)
        except (OSError, shutil.Error) as e:  # never block a merge over the copy
            self.notify(f"[{cid}] couldn't keep the session records: {e}"[:300])

    def _run_check(self) -> tuple[bool, int | None, str]:
        try:
            r = subprocess.run(self.plan["check"], shell=True, cwd=self.project, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=1800)
            return r.returncode == 0, r.returncode, (r.stdout + r.stderr)[-1500:]
        except subprocess.TimeoutExpired:
            return False, None, "timed out"

    def _baseline(self) -> None:
        """Run the check once before wave 1. If it passes, every later failure blocks the run (something broke);
        if it fails (often: the tests are written by a later wave), only a failure after the last wave blocks."""
        self.notify(f"Running the integration check once before the first wave: {self.plan['check']}")
        ok, code, tail = self._run_check()
        with self._lock:
            self.rec["check_baseline"] = {"ok": ok, "code": code, "tail": redact(tail)[0][-600:]}
            self.save()
        if not ok:
            self.notify("It doesn't pass yet. Early waves go on if it still fails; it must pass after the last wave.")

    def _check(self, wave: int) -> bool:
        cmd = self.plan["check"]
        self.notify(f"Running the integration check after wave {wave}: {cmd}")
        ok, code, tail = self._run_check()
        with self._lock:
            self.rec["checks"].append({"wave": wave, "cmd": cmd, "ok": ok, "code": code, "tail": redact(tail)[0]})
            if ok:
                self.rec["check_due"] = False
            self.save()
        return ok
