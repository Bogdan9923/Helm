"""The user's reply style (TODO W-23): `normal`, or `simplified` (core/styles/simplified-replies.md).

It is a rules item (`style.simplified-replies`, off unless the user switches it on), applied to a project by the
installer, which records it in `.helm/toggles.json`. Runs pass it to their sessions and the brain through
HELM_REPLY_STYLE, because cells work in worktrees that may not have the project's latest install.
Only text for the human uses it: messages between agents and documents always follow guides/writing.md.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from runner import projectdir

PKG = Path(__file__).resolve().parent.parent
ENV = "HELM_REPLY_STYLE"
STYLES = ("normal", "simplified")
FILE = PKG / "core" / "styles" / "simplified-replies.md"


def from_project(project) -> str:
    try:
        data = json.loads((projectdir.rules_dir(project) / "toggles.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "normal"
    return "simplified" if "simplified-replies" in (data.get("styles") or []) else "normal"


def current() -> str:
    value = os.environ.get(ENV, "normal")
    return value if value in STYLES else "normal"


def adopt(project) -> str:
    """At the start of a run: take the project's style unless the caller (the app) already set one."""
    if os.environ.get(ENV) not in STYLES:
        os.environ[ENV] = from_project(project)
    return current()


def rules(style: str | None = None) -> str:
    """The rules text to add to anything written for the user ('' for normal)."""
    if (style or current()) != "simplified":
        return ""
    body = FILE.read_text(encoding="utf-8").split("\n", 1)[1].strip()  # without the file's own heading
    return "\n\nWrite for the user in the simplified reply style:\n\n" + body + "\n"
