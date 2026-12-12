"""Where Helm keeps its own data on this computer (W-55): one folder named for the app, in the place each
system expects, never inside a project or the package.

- Windows: %LOCALAPPDATA%\\Helm
- macOS:   ~/Library/Application Support/Helm
- Linux:   $XDG_DATA_HOME/helm-app (~/.local/share/helm-app; "helm" there belongs to Kubernetes' Helm)

HELM_HOME moves it. Inside: `app/` (projects, library, rule choices), `worktrees/` (cells' working copies
during a run) and `accounts/` (extra Claude profiles, parked). Data from before W-55 lived in ~/.ai-rules/;
`app/` and `accounts/` are copied from there once, the first time they are needed, and the old folder is left
alone so nothing is lost.
"""
from __future__ import annotations

import os
import shutil
import sys
import threading
from pathlib import Path

OLD = Path.home() / ".ai-rules"
MIGRATE = ("app", "accounts")
_lock = threading.Lock()


def root() -> Path:
    raw = os.environ.get("HELM_HOME")
    if raw:
        return Path(raw).expanduser()
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Helm"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Helm"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "helm-app"


def folder(name: str, old: Path | None = None) -> Path:
    """root()/name; the first time, a copy of the same folder from before W-55 if there was one."""
    path = root() / name
    if old is None and os.environ.get("HELM_HOME"):
        old = Path("/nonexistent")  # a moved data folder (tests, a portable copy) never picks up the real old data
    old = old if old is not None else OLD / name
    if name in MIGRATE and not path.exists():
        with _lock:
            if not path.exists() and old.is_dir():
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(old, path)
    return path
