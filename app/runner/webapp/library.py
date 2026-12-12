"""Rules, hard rules and skills in the app (TODO W-21 stage 4).

Every base rule and skill from the package, and the user's own ones from their library
(`app/library/` in Helm's data folder), can be switched on or off: for every project (global), and per project, where a
project's choice overrides the global one. Nobody edits a base item. The user's own rules and skills are made or
changed only through the library chat, whose agent uses the rule-writer and skill-writer skills.

Choices reach a project through the installer (`install.py --toggles`, scripts/catalog.py). After every change
the app reinstalls each project whose installed choices differ (`sync`).
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from runner import projectdir

from . import projects, store

sys.path.insert(0, str(projects.PKG / "scripts"))
import catalog  # noqa: E402

TEMPLATE = projects.PKG / "templates" / "library"
WRITERS = ("rule-writer", "skill-writer")


_setup = threading.Lock()


def _same(a: Path, b: Path) -> bool:
    try:
        return a.read_bytes() == b.read_bytes()
    except OSError:
        return False


def library() -> Path:
    """The library folder, set up on first use; the writer skills and instructions follow the package.
    Several threads call this at once (requests, chat turns), so it changes files only when they differ."""
    lib = store.home() / "library"
    with _setup:
        for sub in ("rules", "skills"):
            (lib / sub).mkdir(parents=True, exist_ok=True)
        for name in ("CLAUDE.md", "AGENTS.md"):
            if not _same(TEMPLATE / name, lib / name):
                (lib / name).write_bytes((TEMPLATE / name).read_bytes())
        for root in (".claude/skills", ".agents/skills"):
            for w in WRITERS:
                src, dst = TEMPLATE / "skills" / w, lib / root / w
                if all(_same(f, dst / f.relative_to(src)) for f in src.rglob("*") if f.is_file()):
                    continue
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(src, dst)
    return lib


def pseudo_project() -> dict:
    """The library as a chat target (pid 'library')."""
    return {"id": "library", "name": "Rules and skills library", "path": str(library()), "exists": True,
            "profile": "standard", "client": "claude-code", "library": True}


# ------------------------------------------------------------------ choices

def _global_path() -> Path:
    return store.home() / "toggles.json"


def global_disabled() -> set[str]:
    """Items off for every project: those switched off, and default-off items not switched on."""
    data = store.read_json(_global_path(), {})
    return set(data.get("disabled") or []) | (catalog.DEFAULT_OFF - set(data.get("enabled") or []))


def set_global(item_id: str, enabled: bool) -> None:
    with store.locked():
        data = store.read_json(_global_path(), {})
        off, on = set(data.get("disabled") or []), set(data.get("enabled") or [])
        if item_id in catalog.DEFAULT_OFF:
            (on.add if enabled else on.discard)(item_id)
        else:
            (off.discard if enabled else off.add)(item_id)
        store.write_json(_global_path(), {"disabled": sorted(off), "enabled": sorted(on)})


def reply_style(project: dict | None) -> str:
    """'simplified' or 'normal' for this project (or globally)."""
    return "normal" if "style.simplified-replies" in disabled_for(project) else "simplified"


def set_project(pid: str, item_id: str, enabled: bool | None) -> dict:
    """enabled None: follow the global choice again."""
    p = projects.get(pid)
    over = dict(p.get("toggles") or {})
    if enabled is None:
        over.pop(item_id, None)
    else:
        over[item_id] = bool(enabled)
    return projects.update(pid, toggles=over)


def all_items() -> list[dict]:
    return catalog.base_items() + catalog.library_items(library())


def disabled_for(project: dict | None) -> set[str]:
    off = global_disabled()
    for item_id, on in ((project or {}).get("toggles") or {}).items():
        (off.discard if on else off.add)(item_id)
    return off


def items(project: dict | None) -> list[dict]:
    off_global, off = global_disabled(), disabled_for(project)
    over = (project or {}).get("toggles") or {}
    return [{**i, "enabled_global": i["id"] not in off_global, "override": over.get(i["id"]),
             "enabled": i["id"] not in off} for i in all_items()]


def toggles_for(project: dict | None) -> dict:
    """What the installer needs for this project (scripts/catalog.py)."""
    off = disabled_for(project)
    lib = catalog.library_items(library())
    known = {i["id"] for i in catalog.base_items()} | {i["id"] for i in lib}
    return {"disabled": sorted(i for i in off if i in known and not i.startswith(("user.", "style."))),
            "styles": sorted(i.split(".", 1)[1] for i in known if i.startswith("style.") and i not in off),
            "user_rules": [{"id": i["id"], "title": i["title"], "kind": i["kind"], "text": i["text"]}
                           for i in lib if i["kind"] != "skill" and i["id"] not in off],
            "user_skills": [{"name": i["id"].split(".", 2)[2], "path": i["path"]}
                            for i in lib if i["kind"] == "skill" and i["id"] not in off]}


# ------------------------------------------------------------------ applying them

def installed_toggles(project: dict) -> dict:
    return store.read_json(projectdir.rules_dir(project["path"]) / "toggles.json", {})


def apply(project: dict) -> str:
    return projects.install(Path(project["path"]), project.get("profile") or "standard",
                            project.get("client") or "claude-code", toggles=toggles_for(project))


_syncing = threading.Lock()


def sync() -> list[dict]:
    """Reinstall every project whose installed choices differ from what they should be now. One at a time:
    a toggle and a library chat's turn can end together, and two installs into one project would collide."""
    with _syncing:
        return _sync()


def _sync() -> list[dict]:
    out = []
    for p in projects.all_projects():
        if not p["exists"] or not projectdir.rules_dir(p["path"]).is_dir():
            continue
        want = toggles_for(p)
        have = installed_toggles(p)
        empty = not any(want.values())
        if (have == want or (empty and not have)) and not projectdir.is_legacy(p["path"]):
            continue  # a project installed before the rename is reinstalled once, which moves it to .helm/
        try:
            apply(p)
            out.append({"project": p["name"], "ok": True})
        except projects.ProjectError as e:
            out.append({"project": p["name"], "ok": False, "error": str(e)[-400:]})
    return out
