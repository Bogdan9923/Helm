"""The folder Helm installs into a project (W-56): `.helm/`, called `.ai-rules/` before the rename. An install
from before is moved over the next time the installer runs (scripts/install.py); until then, readers use it."""
from __future__ import annotations

from pathlib import Path

RULES_DIR = ".helm"
LEGACY_DIR = ".ai-rules"


def rules_dir(project) -> Path:
    """.helm/, or the older .ai-rules/ while only that one exists."""
    new, old = Path(project) / RULES_DIR, Path(project) / LEGACY_DIR
    return old if old.is_dir() and not new.exists() else new


def is_legacy(project) -> bool:
    """An install from before the rename, not moved yet."""
    return rules_dir(project).name == LEGACY_DIR
