"""Planning council (maintainer/design/planning-council.md): three planners look at a goal separately, then one session
merges their proposals into the run plan.

The council runs as a small army: one cell per perspective, each in its own worktree and allowed to write only
its proposal file, so the ownership check keeps it read-only for the project. The adjudicator is the normal
planner session (templates/orchestration/plan-brief.md) with the proposals as extra input.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROLES = {
    "decomposer": (
        "cells and dependencies",
        "Propose how to split the goal into 2-6 parts that can be built in parallel without talking to each "
        "other. For each part give: a short id; what it delivers, in testable terms; the files it would own (globs; "
        "no file may belong to two parts); what it only reads; which parts it depends on and why; a check command "
        "that proves the part works on its own; and the least effort level that does it well (min, low, medium, "
        "high or max) with a one-line reason. Say which split you rejected, and why."),
    "contracts": (
        "interfaces, ownership and conventions",
        "Define the contracts between the natural parts of this goal: every interface one part provides and "
        "another uses (names, signatures, data shapes, file formats, error behaviour), and which part provides "
        "it. Give a file ownership map in which every file has exactly one owner, and shared files (registries, "
        "config, shared types) have one owner the others depend on. List the conventions every part must follow, "
        "taken from the existing code: style, naming, error handling and test patterns, with a file that shows "
        "each."),
    "skeptic": (
        "coupling and risks",
        "Look for what will go wrong if this goal is built as parallel parts: hidden coupling; files several "
        "parts would need to change (registries, config, lockfiles, shared types, doc indexes); steps that must "
        "happen first; checks that can't pass inside one part alone; checks that share a port, database, device or "
        "fixed path, so they can't run at the same time; and work that is harder than it looks and needs a higher "
        "effort level. For each risk, say how the plan should handle it: merge parts, add a "
        "dependency, give a file to one owner, change a check, or run a part alone (`exclusive`). Rank the risks, most serious first."),
}
MIN_CHARS = 200  # a proposal shorter than this didn't do the job


def folder(plan_id: str) -> str:
    """A one-shot run's thinking team writes into the run's own folder (W-44); a planning council beside its plan."""
    if plan_id.startswith("oneshot-"):
        return f"tasks/{plan_id}/council"
    return f"tasks/{plan_id}-council"


def proposal_path(plan_id: str, role: str) -> str:
    return f"{folder(plan_id)}/{role}.md"


def reply_path(plan_id: str, role: str) -> str:
    return f"{folder(plan_id)}/{role}-reply.md"


REPLY_SUFFIX = "-reply"  # round-two cell ids: <role>-reply


def _check(path: str) -> str:
    # No < > | & ^ in the command: cmd.exe on Windows would read them as operators.
    return (f'"{sys.executable}" -c "import pathlib,sys; p=pathlib.Path(\'{path}\'); '
            f'sys.exit(0 if p.is_file() and len(p.read_text(encoding=\'utf-8\').strip()) // {MIN_CHARS} else 1)"')


def council_plan(goal: str, plan_id: str, providers: list[str], effort: str = "medium", roles: dict | None = None) -> dict:
    """The army plan that runs the council: one read-only cell per perspective, all in one wave. `roles`
    replaces the planning perspectives, e.g. one-shot mode's thinking team (runner/oneshot.py)."""
    roles = roles or ROLES
    cells = []
    for role, (topic, job) in roles.items():
        path = proposal_path(plan_id, role)
        cells.append({
            "id": role,
            "objective": (f"**Planning council, {role} ({topic}).** {job} Read as much of the project as you "
                          f"need. Write your proposal as Markdown to `{path}`. Don't write the run plan JSON: "
                          "another session merges the three council proposals into it. Plan only: change no "
                          "other file apart from your state file."),
            "owns": [path], "providers": list(providers), "check": _check(path),
            "effort": effort, "effort_reason": "a planning council perspective: reading and analysis, no code",
            "recipe": "work alone; this is a short analysis", "mode": "worker", "agents": [], "skill": "",
            "depends_on": []})
    return {"version": 1, "goal": goal,
            "conventions": "planning only: read the project, write only your proposal file",
            "max_parallel": len(cells), "cells": cells}


def reply_plan(goal: str, plan_id: str, providers: list[str], found: list[str], effort: str = "medium",
               roles: dict | None = None) -> dict:
    """Round two (opt-in, `--council-rounds 2`): each member who wrote a proposal reads the others' and replies.
    Members still can't change the project: each owns only its reply file."""
    roles = roles or ROLES
    cells = []
    for role in found:
        others = [r for r in found if r != role]
        path = reply_path(plan_id, role)
        listed = ", ".join(f"`{proposal_path(plan_id, r)}` ({r})" for r in others)
        cells.append({
            "id": role + REPLY_SUFFIX,
            "objective": (f"**Planning council, round two: {role} ({roles[role][0]}).** Your round-one proposal is "
                          f"`{proposal_path(plan_id, role)}`. Read the other members' proposals: {listed}. Write a "
                          f"short reply as Markdown to `{path}`. For each material point of theirs, say whether you "
                          "agree, disagree (why, with evidence from the code), or what it misses from your "
                          "perspective. End with what you would now change in your own proposal. Don't rewrite your "
                          "proposal and don't write the run plan JSON. Plan only: change no other file apart from "
                          "your state file."),
            "owns": [path], "reads": [proposal_path(plan_id, r) for r in found], "providers": list(providers),
            "check": _check(path), "effort": effort,
            "effort_reason": "a planning council reply: reading and analysis, no code",
            "recipe": "work alone; this is a short analysis", "mode": "worker", "agents": [], "skill": "",
            "depends_on": []})
    return {"version": 1, "goal": goal,
            "conventions": "planning only: read the proposals and the project, write only your reply file",
            "max_parallel": len(cells), "cells": cells}


def replies(project: Path, plan_id: str, roles: list[str]) -> tuple[list[str], list[str]]:
    """(roles whose round-two reply exists and is long enough, roles without one)."""
    return _present(project, [reply_path(plan_id, r) for r in roles], roles)


def _present(project: Path, paths: list[str], roles: list[str]) -> tuple[list[str], list[str]]:
    found, missing = [], []
    for role, rel in zip(roles, paths):
        p = Path(project) / rel
        try:
            ok = p.is_file() and len(p.read_text(encoding="utf-8").strip()) >= MIN_CHARS
        except OSError:
            ok = False
        (found if ok else missing).append(role)
    return found, missing


def proposals(project: Path, plan_id: str, roles: dict | None = None) -> tuple[list[str], list[str]]:
    """(roles whose proposal exists and is long enough, roles without one)."""
    found, missing = [], []
    for role in (roles or ROLES):
        p = Path(project) / proposal_path(plan_id, role)
        try:
            ok = p.is_file() and len(p.read_text(encoding="utf-8").strip()) >= MIN_CHARS
        except OSError:
            ok = False
        (found if ok else missing).append(role)
    return found, missing


def section(plan_id: str, found: list[str], missing: list[str], replied: list[str] | None = None,
            roles: dict | None = None) -> str:
    """The adjudicator's extra brief: what the council wrote and how to use it."""
    roles = roles or ROLES
    if not found:
        return ""
    lines = ["**Planning council:** separate planners looked at this goal, each from one perspective. Their "
             "proposals:"]
    lines += [f"- `{proposal_path(plan_id, r)}`: {r} ({roles[r][0]})" for r in found]
    if missing:
        lines.append(f"- No proposal from: {', '.join(missing)} (it didn't finish). Cover "
                     f"{'that perspective' if len(missing) == 1 else 'those perspectives'} yourself.")
    if replied:
        lines.append("In a second round, members read each other's proposals and replied:")
        lines += [f"- `{reply_path(plan_id, r)}`: {r}'s reply" for r in replied]
        lines.append("Where a reply concedes a point, prefer the corrected version; where members still disagree, "
                     "you decide, and say so in **Council decisions**.")
    lines += ["",
              "Read every proposal before you decide. You are the adjudicator: where they disagree, choose. In the "
              "readable summary, add a section **Council decisions** that says which points you took or rejected "
              "and why. Deal with every risk the skeptic raised: change the split, or say why it doesn't apply.",
              ""]
    return "\n".join(lines) + "\n"
