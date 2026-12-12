"""How a runner session finds a workflow skill (W-44).

The runner's briefs name a skill and its size instead of repeating the process: "work with the `implement`
skill". A session must be able to read that skill from where it runs, and a headless session may only read
inside its own folder. So:
  - a skill installed in the folder (`.claude/skills/<name>/` or `.agents/skills/<name>/`) is named by that path;
  - otherwise the package's copy is placed in the folder's `.ai-work/skills/<name>/` (never merged, never
    committed), with the guides the skills point to in `.ai-work/skills/_guides/`.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from .state import WORK_DIR

PKG = Path(__file__).resolve().parents[1]
INSTALLED = (".claude/skills", ".agents/skills")
COPY_DIR = f"{WORK_DIR}/skills"


def path(folder: Path, name: str) -> tuple[str, bool]:
    """(the skill's SKILL.md relative to `folder`, whether it is a runner copy rather than an installed skill)."""
    folder = Path(folder)
    for root in INSTALLED:
        rel = f"{root}/{name}/SKILL.md"
        if (folder / rel).is_file():
            return rel, False
    src = PKG / "skills" / name
    if not (src / "SKILL.md").is_file():
        raise ValueError(f"no skill named '{name}' in the package")
    dst = folder / COPY_DIR / name
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst)
    guides = folder / COPY_DIR / "_guides"
    if not guides.is_dir():
        shutil.copytree(PKG / "guides", guides)
    return f"{COPY_DIR}/{name}/SKILL.md", True


def line(folder: Path, names: list[str], size: str | None = None) -> str:
    """The brief's sentence that hands the session its skills, e.g. "Work with the `implement` skill
    (`.claude/skills/implement/SKILL.md`), at the medium size." '' when no skill is named."""
    names = [n for n in names if n]
    if not names:
        return ""
    found = [path(folder, n) for n in names]
    listed = ", then ".join(f"the `{n}` skill (`{rel}`)" for n, (rel, _) in zip(names, found))
    text = f"Work with {listed}: read {'it' if len(names) == 1 else 'each'} before you start, and follow it"
    text += f", at the {size} size." if size else "."
    if any(copied for _, copied in found):
        text += (f" Where a skill points to `.ai-rules/guides/`, read `{COPY_DIR}/_guides/` instead: this folder "
                 "has no ai-rules install.")
    return text
