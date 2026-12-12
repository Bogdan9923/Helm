"""Projects this app has started or added (`app/projects.json` in Helm's data folder)."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path

from runner import projectdir

from . import store

PKG = Path(__file__).resolve().parents[2]
PROFILES = ("beginner", "standard", "strict")
CLIENTS = ("claude-code", "codex", "both")


class ProjectError(ValueError):
    pass


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _path() -> Path:
    return store.home() / "projects.json"


def all_projects() -> list[dict]:
    items = store.read_json(_path(), [])
    for p in items:
        p["exists"] = Path(p["path"]).is_dir()
    return sorted(items, key=lambda p: p.get("last_opened") or p.get("created") or "", reverse=True)


def by_path(path) -> dict | None:
    resolved = str(Path(path).resolve())
    return next((p for p in all_projects() if p["path"] == resolved), None)


def provider_of(project: dict | None) -> str | None:
    """The one provider the app uses for this project (V1-25): its client. None for `both` or unknown."""
    return {"codex": "codex", "claude-code": "claude"}.get((project or {}).get("client"))


def get(pid: str) -> dict:
    for p in all_projects():
        if p["id"] == pid:
            return p
    raise ProjectError(f"no project {pid}")


def _save(items: list[dict]) -> None:
    store.write_json(_path(), [{k: v for k, v in p.items() if k != "exists"} for p in items])


def update(pid: str, **fields) -> dict:
    with store.locked():
        items = store.read_json(_path(), [])
        for p in items:
            if p["id"] == pid:
                p.update(fields)
                _save(items)
                return p
    raise ProjectError(f"no project {pid}")


def forget(pid: str) -> None:
    """Remove from the list only; the folder and its files stay."""
    with store.locked():
        items = [p for p in store.read_json(_path(), []) if p["id"] != pid]
        _save(items)


def _register(path: Path, name: str, profile: str, client: str, origin: str, needs_init: bool) -> dict:
    with store.locked():
        items = store.read_json(_path(), [])
        resolved = str(path.resolve())
        for p in items:
            if p["path"] == resolved:
                raise ProjectError(f"{resolved} is already in your projects (as {p['name']})")
        project = {"id": uuid.uuid4().hex[:10], "name": name, "path": resolved, "profile": profile, "client": client,
                   "origin": origin, "needs_init": needs_init, "created": _now(), "last_opened": _now()}
        items.append(project)
        _save(items)
        return project


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def _commit(cwd: Path, message: str) -> None:
    _git(["add", "-A"], cwd)
    r = _git(["commit", "-q", "-m", message], cwd)
    if r.returncode != 0 and "nothing to commit" not in (r.stdout + r.stderr):
        _git(["-c", "user.name=Helm", "-c", "user.email=helm@localhost", "commit", "-q", "-m", message], cwd)


def install(path: Path, profile: str, client: str, toggles: dict | None = None) -> str:
    """Install (or update) Helm into the project with the installer; returns its output. `toggles`: the
    rules and skills switched off and the user's own ones (library.toggles_for); None = the global choices."""
    if toggles is None:
        from . import library
        toggles = library.toggles_for(None)
    args = [sys.executable, str(PKG / "scripts" / "install.py"), "--project", str(path), "--client", client,
            "--profile", profile]
    tmp = None
    if any(toggles.values()) or (projectdir.rules_dir(path) / "toggles.json").exists():
        tmp = store.home() / f"toggles-{uuid.uuid4().hex[:8]}.json"
        store.write_json(tmp, toggles)
        args += ["--toggles", str(tmp)]
    try:
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)
    if r.returncode != 0:
        raise ProjectError(f"adding Helm's rules and skills failed: {(r.stdout + r.stderr)[-800:]}")
    return r.stdout


def _check(profile: str, client: str) -> None:
    if profile not in PROFILES:
        raise ProjectError(f"profile must be one of {', '.join(PROFILES)}")
    if client not in CLIENTS:
        raise ProjectError(f"client must be one of {', '.join(CLIENTS)}")


def create(name: str, parent: str, profile: str, client: str, description: str = "") -> dict:
    """A fresh project: a new folder, git init, a README, Helm installed, two commits."""
    _check(profile, client)
    name = (name or "").strip()
    if not name or not re.match(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}$", name):
        raise ProjectError("give a project name: letters, digits, spaces, dot, dash or underscore (max 64)")
    parent_dir = Path(parent or "").expanduser()
    if not parent or not parent_dir.is_absolute() or not Path(parent_dir.anchor).is_dir():
        raise ProjectError("give a folder (an absolute path, on a drive that exists) to create the project in")
    if parent_dir.exists() and not parent_dir.is_dir():
        raise ProjectError(f"{parent_dir} is a file, not a folder")
    try:
        parent_dir.mkdir(parents=True, exist_ok=True)  # a valid path whose folder doesn't exist yet is created (W-31)
    except OSError as e:
        raise ProjectError(f"couldn't create {parent_dir}: {e.strerror or e}")
    folder = parent_dir / name
    if folder.exists() and any(folder.iterdir()):
        raise ProjectError(f"{folder} already exists and isn't empty")
    folder.mkdir(parents=True, exist_ok=True)
    if _git(["init", "-q"], folder).returncode != 0:
        raise ProjectError(f"git init failed in {folder}")
    (folder / "README.md").write_text(f"# {name}\n\n{description.strip()}\n" if description.strip() else f"# {name}\n",
                                      encoding="utf-8")
    _commit(folder, "Start the project")
    install(folder, profile, client)
    _commit(folder, "Add Helm's rules and skills")
    from runner import trust  # the app made this folder: let Claude Code honour its allow-list (W-37)
    trust.trust(folder)
    return _register(folder, name, profile, client, "new", needs_init=False)


def add_existing(path: str, profile: str, client: str) -> dict:
    """An existing folder: Helm installed (merged with what's there); the first chat runs init-project."""
    _check(profile, client)
    folder = Path(path or "").expanduser()
    if not path or not folder.is_absolute() or not folder.is_dir():
        raise ProjectError("give an existing project folder (an absolute path)")
    if _git(["rev-parse", "--show-toplevel"], folder).returncode != 0:
        raise ProjectError(f"{folder} isn't a git repository yet: run `git init` there and commit once first")
    install(folder, profile, client)
    return _register(folder, folder.resolve().name, profile, client, "added", needs_init=True)


def activity(project: dict) -> dict:
    """What's going on in a project, from its run records: active one-shot and army runs."""
    root = Path(project["path"]) / ".ai-work" / "runs"
    out = {"oneshot": [], "army": []}
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir(), reverse=True)[:30]:
        if d.name.startswith("oneshot-"):
            st = store.read_json(d / "oneshot.json", {})
            if st:
                out["oneshot"].append({"id": st.get("id"), "line": st.get("line"), "phase": st.get("phase"),
                                       "autonomy": st.get("autonomy")})
        elif d.name.startswith("army-"):
            rec = store.read_json(d / "army.json", {})
            if rec:
                cells = rec.get("cells", {})
                out["army"].append({"id": rec.get("army_id"), "status": rec.get("status"),
                                    "goal": (rec.get("plan") or {}).get("goal"),
                                    "cells": {c: v.get("status") for c, v in cells.items()}})
    return out


# ---------------------------------------------------------------- the folder picker (W-31)

def _roots() -> list[str]:
    if os.name == "nt":
        return [f"{d}:\\" for d in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if Path(f"{d}:\\").exists()]
    return ["/"]


def list_folders(path: str | None) -> dict:
    """The folders inside `path` (your home folder when empty), for the app's Browse button. Names only; hidden
    folders (a leading dot) are left out. A path that doesn't exist yet shows its nearest existing parent."""
    folder = Path(path).expanduser() if path else Path.home()
    if not folder.is_absolute():
        raise ProjectError("give an absolute path")
    missing = None
    while not folder.is_dir():
        if folder.parent == folder:
            raise ProjectError("that drive doesn't exist")
        missing, folder = folder.name if missing is None else f"{folder.name}/{missing}", folder.parent
    try:
        names = sorted((e.name for e in os.scandir(folder) if e.is_dir() and not e.name.startswith(".")),
                       key=str.lower)
    except OSError as e:
        raise ProjectError(f"can't read {folder}: {e.strerror or e}")
    parent = str(folder.parent) if folder.parent != folder else None
    return {"path": str(folder), "parent": parent, "folders": names[:500], "more": len(names) > 500,
            "roots": _roots(), "home": str(Path.home()), "missing": missing}


def new_folder(path: str, name: str) -> dict:
    """Create the folder `name` inside `path` (the picker's New folder)."""
    name = (name or "").strip()
    if not name or not re.match(r"^[^\\/:*?\"<>|]{1,64}$", name) or name in (".", ".."):
        raise ProjectError("give a folder name without \\ / : * ? \" < > |")
    parent = Path(path or "").expanduser()
    if not parent.is_absolute() or not parent.is_dir():
        raise ProjectError("give an existing folder to create it in")
    target = parent / name
    try:
        target.mkdir(exist_ok=True)
    except OSError as e:
        raise ProjectError(f"couldn't create {target}: {e.strerror or e}")
    return list_folders(str(target))
