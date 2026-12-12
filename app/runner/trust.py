"""Mark folders as trusted in Claude Code's own config, so headless sessions honour the project's allow-list.

Claude Code ignores `.claude/settings.json` permissions in a folder nobody has trusted interactively (it says
"Ignoring N permissions.allow entries ... this workspace has not been trusted"). A project the app creates was
never opened by hand, so its sessions, and its subagents, were refused the run's own check (TODO W-37).
The owner agreed (2026-11-17) that the runner may set `hasTrustDialogAccepted` for:
  - a project the runner creates: in the app (`webapp.projects.create`) or with `oneshot --new` (W-49), and
  - a cell worktree, which is a copy of its project, when that project is already trusted (`army`).
Nothing else is ever marked. `AI_RULES_NO_TRUST=1` turns it off; `AI_RULES_CLAUDE_CONFIG` names the default
config file (tests). Every failure is reported, never raised: a run must not stop over this.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

FIELD = "hasTrustDialogAccepted"


def enabled() -> bool:
    return os.environ.get("AI_RULES_NO_TRUST", "").strip() not in ("1", "true", "yes")


def config_files() -> list[Path]:
    """Claude Code's config for the normal sign-in, then one per added Claude account (its own profile)."""
    raw = os.environ.get("AI_RULES_CLAUDE_CONFIG")
    if raw:
        files = [Path(raw).expanduser()]
    elif os.environ.get("CLAUDE_CONFIG_DIR"):
        files = [Path(os.environ["CLAUDE_CONFIG_DIR"]).expanduser() / ".claude.json"]
    else:
        files = [Path.home() / ".claude.json"]
    try:
        from . import accounts
        for acc in accounts.all_accounts().values():
            if acc.get("type") == "claude" and acc.get("config_dir"):
                files.append(Path(acc["config_dir"]) / ".claude.json")
    except Exception:  # a damaged account registry must not stop this
        pass
    return files


def key(path) -> str:
    """The form Claude Code keys its projects by: the absolute path with forward slashes ("E:/x/y" on Windows)."""
    return Path(path).resolve().as_posix()


def _read(cfg: Path) -> dict | None:
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def is_trusted(path, cfg: Path) -> bool:
    """The folder, or a folder above it, is trusted in this config file."""
    data = _read(cfg)
    projects = data.get("projects") if data else None
    if not isinstance(projects, dict):
        return False
    p = Path(key(path))
    for folder in (p, *p.parents):
        entry = projects.get(folder.as_posix())
        if isinstance(entry, dict) and entry.get(FIELD) is True:
            return True
    return False


def _mark(path, cfg: Path) -> str | None:
    """Set the flag for `path` in one config file. Returns a problem, or None. Only an existing, readable config
    is changed (an account never signed in has none), and only the one entry: everything else is kept."""
    if is_trusted(path, cfg):
        return None
    data = _read(cfg)
    if data is None:
        return None if not cfg.exists() else f"{cfg} isn't readable JSON; left as it is"
    projects = data.setdefault("projects", {})
    if not isinstance(projects, dict):
        return f"{cfg} has an unexpected 'projects' value; left as it is"
    entry = projects.setdefault(key(path), {})
    if not isinstance(entry, dict):
        return f"{cfg} has an unexpected entry for {key(path)}; left as it is"
    entry[FIELD] = True
    tmp = cfg.with_name(f"{cfg.name}.ai-rules-{os.getpid()}-{uuid.uuid4().hex[:6]}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        for _ in range(40):  # Windows refuses to replace a file another program has open: retry briefly
            try:
                os.replace(tmp, cfg)
                return None
            except PermissionError:
                time.sleep(0.05)
        return f"couldn't update {cfg}: in use"
    except OSError as e:
        return f"couldn't update {cfg}: {e}"
    finally:
        tmp.unlink(missing_ok=True)


def trust(path) -> list[str]:
    """Mark `path` trusted in every Claude config. Returns the problems (empty when all went well)."""
    if not enabled():
        return []
    return [p for p in (_mark(path, cfg) for cfg in config_files()) if p]


def trust_copy(copy, original) -> list[str]:
    """Mark `copy` (a cell worktree) trusted in each Claude config where `original` (its project) is trusted."""
    if not enabled():
        return []
    return [p for p in (_mark(copy, cfg) for cfg in config_files() if is_trusted(original, cfg)) if p]
