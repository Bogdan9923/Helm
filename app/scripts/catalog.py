"""The rules and skills catalog (TODO W-21 stage 4): every rule, hard rule and skill as a named item that can be
switched off, plus the user's own rules and skills from their library.

Items (ids are stable while titles don't change):
  core.hard.<n>             a core hard rule (core/CORE.md, "Hard rules")
  core.work.<slug>          a core working rule (core/CORE.md, "How to work")
  profile.<profile>.<slug>  a section of a profile (core/profiles/<profile>.md); HARD-… sections are hard rules
  skill.<name>              a package skill (skills/<name>/)
  user.rule.<name>          one of your rules (<library>/rules/<name>.md)
  user.skill.<name>         one of your skills (<library>/skills/<name>/)
  style.<name>              a reply style for the human (core/styles/<name>.md), off unless switched on

Most items are on unless switched off; items in DEFAULT_OFF are off unless switched on.

The installer applies a toggles file (`install.py --toggles FILE`): it leaves switched-off items out of the
copied rules and skills, and adds your enabled rules and skills. Package files are never changed.
"""
from __future__ import annotations

import re
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent
PROFILES = ("beginner", "standard", "strict")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
DEFAULT_OFF = {"style.simplified-replies"}


def slug(title: str) -> str:
    words = re.findall(r"[a-z0-9]+", title.lower())
    return "-".join(words)[:48] or "item"


def _section(lines: list[str], heading: str) -> tuple[int, int]:
    """[start, end) line range of a `## heading…` section's body, or (-1, -1)."""
    for i, line in enumerate(lines):
        if line.startswith("## ") and line[3:].strip().lower().startswith(heading.lower()):
            end = next((j for j in range(i + 1, len(lines)) if lines[j].startswith("## ")), len(lines))
            return i + 1, end
    return -1, -1


def core_blocks(text: str) -> list[dict]:
    """The items in CORE.md with their line ranges: {id, kind, title, text, start, end}."""
    lines = text.split("\n")
    out = []
    a, b = _section(lines, "Hard rules")
    for i in range(a, b) if a >= 0 else ():
        m = re.match(r"^(\d+)\. \*\*(.+?)\*\*", lines[i])
        if m:
            out.append({"id": f"core.hard.{m.group(1)}", "kind": "hard", "title": m.group(2).rstrip("."),
                        "start": i, "end": i + 1})
    a, b = _section(lines, "How to work")
    i = a
    while a >= 0 and i < b:
        m = re.match(r"^- \*\*(.+?)\*\*", lines[i])
        if not m:
            i += 1
            continue
        j = i + 1
        while j < b:  # the bullet goes on while lines are indented, or blank with an indented line after
            if lines[j].startswith("  ") or (not lines[j].strip() and j + 1 < b and lines[j + 1].startswith("  ")):
                j += 1
            else:
                break
        out.append({"id": f"core.work.{slug(m.group(1))}", "kind": "rule", "title": m.group(1).rstrip(".:,"),
                    "start": i, "end": j})
        i = j
    for item in out:
        item["text"] = "\n".join(lines[item["start"]:item["end"]]).strip()
    return out


def profile_blocks(profile: str, text: str) -> list[dict]:
    lines = text.split("\n")
    out = []
    for i, line in enumerate(lines):
        if line.startswith("## "):
            end = next((j for j in range(i + 1, len(lines)) if lines[j].startswith("## ")), len(lines))
            title = line[3:].strip()
            out.append({"id": f"profile.{profile}.{slug(title)}", "kind": "hard" if title.startswith("HARD-") else "rule",
                        "title": title, "profile": profile, "start": i, "end": end,
                        "text": "\n".join(lines[i:end]).strip()})
    return out


def _frontmatter(text: str) -> tuple[dict, str]:
    meta = {}
    if text.startswith("---\n") and "\n---" in text[4:]:
        head, body = text[4:].split("\n---", 1)
        for line in head.splitlines():
            if ":" in line and not line.startswith(" "):
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip().strip('"')
        return meta, body.lstrip("\n")
    return meta, text


def skill_item(folder: Path, prefix: str) -> dict | None:
    md = folder / "SKILL.md"
    if not md.is_file():
        return None
    meta, body = _frontmatter(md.read_text(encoding="utf-8", errors="replace"))
    return {"id": f"{prefix}.{folder.name}", "kind": "skill", "title": meta.get("name") or folder.name,
            "description": meta.get("description", ""), "text": body.strip()[:6000], "path": str(folder)}


def base_items() -> list[dict]:
    core = (PKG / "core" / "CORE.md").read_text(encoding="utf-8")
    items = [{**{k: v for k, v in b.items() if k not in ("start", "end")}, "source": "base", "where": "core"}
             for b in core_blocks(core)]
    for p in PROFILES:
        text = (PKG / "core" / "profiles" / f"{p}.md").read_text(encoding="utf-8")
        items += [{**{k: v for k, v in b.items() if k not in ("start", "end")}, "source": "base", "where": f"profile {p}"}
                  for b in profile_blocks(p, text)]
    for d in sorted((PKG / "skills").iterdir()):
        it = skill_item(d, "skill")
        if it:
            items.append({**it, "source": "base", "where": "package"})
    for f in sorted((PKG / "core" / "styles").glob("*.md")):
        text = f.read_text(encoding="utf-8")
        title = text.split("\n", 1)[0].lstrip("# ").strip()
        items.append({"id": f"style.{f.stem}", "kind": "rule", "title": title, "text": text.split("\n", 1)[1].strip(),
                      "source": "base", "where": "replies to you (off unless switched on)", "default_off": True})
    return items


def library_items(library: Path) -> list[dict]:
    items = []
    library = Path(library)
    for f in sorted((library / "rules").glob("*.md")) if (library / "rules").is_dir() else []:
        if not NAME_RE.match(f.stem):
            continue
        meta, body = _frontmatter(f.read_text(encoding="utf-8", errors="replace"))
        if not body.strip():
            continue
        items.append({"id": f"user.rule.{f.stem}", "kind": "hard" if meta.get("kind") == "hard" else "rule",
                      "title": meta.get("title") or f.stem, "text": body.strip(), "source": "user",
                      "where": "your library", "path": str(f)})
    for d in sorted((library / "skills").iterdir()) if (library / "skills").is_dir() else []:
        if NAME_RE.match(d.name):
            it = skill_item(d, "user.skill")
            if it:
                items.append({**it, "source": "user", "where": "your library"})
    return items


# ---------------------------------------------------------------- applying toggles (used by install.py)

def filter_core(text: str, disabled: set[str]) -> str:
    lines = text.split("\n")
    drop = set()
    for b in core_blocks(text):
        if b["id"] in disabled:
            drop.update(range(b["start"], b["end"]))
    off_skills = {i.split(".", 1)[1] for i in disabled if i.startswith("skill.")}
    for i, line in enumerate(lines):  # the skills table's rows for switched-off skills
        m = re.match(r"^\|.*\|\s*`([a-z0-9-]+)`\s*\|\s*$", line)
        if m and m.group(1) in off_skills:
            drop.add(i)
    return "\n".join(l for i, l in enumerate(lines) if i not in drop)


def filter_profile(profile: str, text: str, disabled: set[str]) -> str:
    lines = text.split("\n")
    drop = set()
    for b in profile_blocks(profile, text):
        if b["id"] in disabled:
            drop.update(range(b["start"], b["end"]))
    return "\n".join(l for i, l in enumerate(lines) if i not in drop)


def style_text(name: str) -> str:
    path = PKG / "core" / "styles" / f"{name}.md"
    return path.read_text(encoding="utf-8").strip() if NAME_RE.match(name) and path.is_file() else ""


def user_rules_text(rules: list[dict]) -> str:
    """The project's copy of your enabled rules (.ai-rules/user-rules.md)."""
    if not rules:
        return ""
    hard = [r for r in rules if r.get("kind") == "hard"]
    soft = [r for r in rules if r.get("kind") != "hard"]
    out = ["# Your rules", "", "Rules the user added to every project. They work like the rules above; hard rules "
           "here are hard rules too, and core hard rules still win where they conflict.", ""]
    for title, group in (("Hard rules", hard), ("Rules", soft)):
        if group:
            out += [f"## {title}", ""]
            for r in group:
                out += [f"### {r['title']}", "", r["text"].strip(), ""]
    return "\n".join(out).rstrip() + "\n"
