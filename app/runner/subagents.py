"""Native subagent definitions for each session (maintainer/design/subagents.md).

A session's team is made of four **kinds** of agent, and a session has only the kinds its job needs (W-38):
- `explorer`: read-only search (`ai-rules-explorer`), always at `min`;
- `implementer`: one precisely described change (`ai-rules-implementer`), at the session's build level;
- `writer`: documentation for users and operators (`ai-rules-writer`, W-44), at the build level, at most `medium`;
  only when the plan cell lists it;
- `reviewer`: an independent, read-only review (`ai-rules-reviewer`), one level above the build level, up to
  `high` (a `high` or `max` cell keeps its own level). For hard work the reviewer has a stronger form: two
  reviewers who debate, `ai-rules-critic` and `ai-rules-conservative`, the `review` skill's pair. Their stances
  come from the skill's debate protocol, so the text lives in one place. The pair is one more way to review,
  not two more agents: it is offered only when the work is hard, and the session's lead decides when to use it.

In cell supervisor mode (W-35, `relay.policy.cell_mode: "supervisor"`), the session leads instead of doing the
work, and gets one implementer and one reviewer per level to choose from (`supervisor_definitions`).

A pinned agent, or a session without effort levels, leaves the implementer and reviewer on the session's own
model. The definitions are written into the attempt folder and passed per session, so nothing is installed in
the project: Claude Code gets `--agents <file>` (read as a file with --print, verified with 2.1.319), and
Codex gets `agents.<name>.description` / `agents.<name>.config_file` overrides pointing at one role file each
(codex-rs 0.166.0 agent-roles: a role file is any config.toml key plus `developer_instructions`).
"""
from __future__ import annotations

import json
from pathlib import Path

from .effort import LEVELS, RANK, settings_for

PKG = Path(__file__).resolve().parents[1]
KINDS = ("explorer", "implementer", "writer", "reviewer")  # what a team is made of; a session has the kinds its job needs
DEFAULT_KINDS = ("explorer", "implementer", "reviewer")  # a cell whose plan doesn't say: the writer only when asked
ROLES = ("explorer", "implementer", "writer", "reviewer", "critic", "conservative")  # the definitions behind the kinds
STANCES = {"critic": "conservative", "conservative": "critic"}  # each debate reviewer and its opponent
PROTOCOL = PKG / "skills" / "review" / "references" / "debate-protocol.md"
PREFIX = "ai-rules-"
DESCRIPTIONS = {
    "explorer": "Fast, read-only search: finds code, files and facts in the project and reports them with "
                "path:line references. Use it for searches, for reading many files, and to learn how something "
                "works before you change it.",
    "implementer": "Makes one precisely described change (edits, mechanical refactors, tests for existing "
                   "behaviour) in the files you name, then runs the check you name. Give it the exact files, "
                   "the change and the check.",
    "writer": "Writes and updates documentation for users and operators (README, how-to, reference) in the pages "
              "you name, running every command it writes down. Give it the pages, the readers and what to cover.",
    "reviewer": "Independent, read-only review of a finished change against its objective, contracts and "
                "tests; reports problems ranked by severity with fixes. Use it before you report a task done.",
    "critic": "The review skill's critic: an independent, read-only reviewer that looks for defects, missed "
              "intent and worthwhile improvements. Start it together with ai-rules-conservative, with the same "
              "brief, and keep their reports apart until the debate.",
    "conservative": "The review skill's conservative: an independent, read-only reviewer that also finds "
                    "defects but challenges weak evidence, rewrites and regression risk. Start it together with "
                    "ai-rules-critic, with the same brief, and keep their reports apart until the debate.",
}
_REVIEW_TOOLS = ["Read", "Grep", "Glob", "Bash"]
CLAUDE_TOOLS = {"explorer": ["Read", "Grep", "Glob"], "implementer": None, "writer": None, "reviewer": _REVIEW_TOOLS,
                "critic": _REVIEW_TOOLS, "conservative": _REVIEW_TOOLS}
CODEX_SANDBOX = {"explorer": "read-only", "implementer": "workspace-write", "writer": "workspace-write", "reviewer": "read-only",
                 "critic": "read-only", "conservative": "read-only"}


def levels(build: str | None) -> dict:
    """The level per role for a session whose build level is `build` (None: implementer and reviewer inherit)."""
    if build not in LEVELS:
        review = None
        return {"explorer": "min", "implementer": None, "writer": None, "reviewer": review, "critic": review,
                "conservative": review}
    i = RANK[build]
    review = build if i >= RANK["high"] else LEVELS[i + 1]
    writer = build if i <= RANK["medium"] else "medium"  # docs rarely need more
    return {"explorer": "min", "implementer": build, "writer": writer, "reviewer": review, "critic": review,
            "conservative": review}


def stance(role: str) -> str:
    """The role's paragraph from the review skill's debate protocol (`**Critic:** …`), the one place it lives."""
    label = f"**{role.capitalize()}:**"
    for line in PROTOCOL.read_text(encoding="utf-8").splitlines():
        if line.startswith(label):
            return line[len(label):].strip()
    raise ValueError(f"{PROTOCOL.name} has no '{label}' paragraph")


def prompt(role: str) -> str:
    folder = PKG / "templates" / "agents"
    if role in STANCES:
        body = (folder / "stance-reviewer.md").read_text(encoding="utf-8").strip()
        body = body.replace("{{name}}", PREFIX + role).replace("{{other}}", STANCES[role]).replace("{{stance}}", stance(role))
    else:
        body = (folder / f"{role}.md").read_text(encoding="utf-8").strip()
    return body + "\n\n" + (folder / "_shared.md").read_text(encoding="utf-8").strip() + "\n"


def kind_of(name: str | None) -> str | None:
    """The kind behind an agent's name: 'ai-rules-implementer-high' → 'implementer', 'critic' → 'reviewer'."""
    name = str(name or "")
    name = name[len(PREFIX):] if name.startswith(PREFIX) else name
    role = next((r for r in ROLES if name == r or name.startswith(r + "-")), None)
    return "reviewer" if role in STANCES else role


def team_kinds(agents) -> list[str]:
    """The kinds of a session's team from the plan cell's `agents` (W-38); the three usual kinds when the plan
    doesn't say (the writer only when a cell asks for it)."""
    if not isinstance(agents, (list, tuple)):
        return list(DEFAULT_KINDS)
    return [k for k in KINDS if k in agents]


def debate_offered(build: str | None, review: str | None) -> bool:
    """The reviewer's stronger form, two reviewers who debate, exists only for hard work: a build level of `high`
    or `max` (also after a raise on trouble), a review level the user fixed that high, or a session without
    levels, whose lead judges the work itself."""
    if build not in LEVELS and review not in LEVELS:
        return True
    return any(lv in LEVELS and RANK[lv] >= RANK["high"] for lv in (build, review))


def definitions(kind: str, role_levels: dict, profiles: dict, settings_for_level=None, kinds=None,
                debate: bool = True) -> list[dict]:
    """[{name, role, description, prompt, settings: {'model'?, 'effort'?}}] for one provider type.
    `settings_for_level(level)` lets the caller step down past models this account refused. Only the kinds in
    `kinds` are defined (all when None), and the debate pair only with `debate`."""
    pick = settings_for_level or (lambda lv: settings_for(kind, lv, profiles))
    kinds = list(KINDS) if kinds is None else kinds
    return [{"name": PREFIX + role, "role": role, "level": role_levels.get(role), "description": DESCRIPTIONS[role],
             "prompt": prompt(role), "settings": pick(role_levels.get(role)) if role_levels.get(role) else {}}
            for role in ROLES if kind_of(role) in kinds and (debate or role not in STANCES)]


def user_team(team: dict | None) -> dict:
    """The levels the user fixed per kind of agent, from the plan cell's `team` (W-36): {kind: level}."""
    team = team if isinstance(team, dict) else {}
    return {k: v["level"] for k, v in team.items() if k in KINDS and isinstance(v, dict) and v.get("level") in LEVELS}


def choices_text(fixed: dict) -> str:
    """What the session is told about the levels the user fixed; '' when there are none."""
    if not fixed:
        return ""
    lines = ["", "**Set by the user. Follow it, and don't work around it:**"]
    lines += [f"- your `{k}` agent is fixed at level `{lv}`: every `{k}` task runs at that level."
              for k, lv in sorted(fixed.items())]
    return "\n".join(lines) + "\n"


DEBATE_TEXT = ("  - **A stronger review, only when it's needed.** {when}, use two reviewers instead of one: start "
               "`ai-rules-critic` and `ai-rules-conservative` with the same brief, give each the other's report once, "
               "then decide yourself. Don't use the pair for a simple change.")


def team_text(kinds: list, debate: bool, supervisor: bool = False, fixed: dict | None = None) -> str:
    """The session brief's list of its own agents: only the kinds this session has (W-38)."""
    fixed = fixed or {}
    lines = []
    if supervisor:
        if "implementer" in kinds:
            names = (f"`ai-rules-implementer-{fixed['implementer']}`" if "implementer" in fixed else
                     "`ai-rules-implementer-min`, `-low`, `-medium`, `-high`, `-max`")
            lines.append(f"- {names}: makes one precisely described change.")
        if "reviewer" in kinds:
            names = (f"`ai-rules-reviewer-{fixed['reviewer']}`" if "reviewer" in fixed else
                     "`ai-rules-reviewer-low`, `-medium`, `-high`, `-max`")
            lines.append(f"- {names}: an independent, read-only review of a finished change. Use one before you "
                         "report done." + ("" if "reviewer" in fixed else " Review one level above the implementer's "
                                           "level, and at `high` at most unless the work is `max`."))
            if debate:
                lines.append(DEBATE_TEXT.format(when="For a task you rated `high` or `max`, or when one review left doubt"))
    else:
        if "implementer" in kinds:
            lines.append("- `ai-rules-implementer`: for one precisely described change. Give it the files, the "
                         "change and the check.")
        if "reviewer" in kinds:
            lines.append("- `ai-rules-reviewer`: an independent, read-only check of a finished change. Use it "
                         "before you report done.")
            if debate:
                lines.append(DEBATE_TEXT.format(when="For a hard or risky change (architecture, shared contracts, "
                                                     "security, data), or when one review left doubt"))
    if "writer" in kinds:
        lines.append("- `ai-rules-writer`: for documentation pages. Give it the pages, the readers and what to cover; "
                     "it runs every command it writes down.")
    if "explorer" in kinds:
        lines.insert(0, "- `ai-rules-explorer`: the cheapest. Use it for searches, reading many files, and learning "
                        "how something works.")
    return "\n".join(lines)


# Cell supervisor mode (W-35): the cell's main session leads, and picks an agent of the right level per task.
# Both clients fix a subagent's model in its definition, so there is one definition per level.
SUPERVISOR_LEVELS = {"implementer": LEVELS, "reviewer": LEVELS[1:]}  # review is never cheaper than `low`
SUPERVISOR_FIXED = {"explorer": "min", "writer": "medium", "critic": "high", "conservative": "high"}  # the pair: the review of hard tasks
LEVEL_DESCRIPTIONS = {
    "implementer": "Implementer at level {level}: makes one precisely described change in the files you name, "
                   "then runs the check you name.",
    "reviewer": "Reviewer at level {level}: independent, read-only review of a finished change; reports problems "
                "ranked by severity.",
}


def supervisor_definitions(kind: str, profiles: dict, settings_for_level=None, fixed: dict | None = None,
                           kinds=None) -> list[dict]:
    """The team of a supervising session, for the kinds it has: `ai-rules-implementer-<level>` and
    `ai-rules-reviewer-<level>` for each level, the reviewer's debate pair for hard tasks, and the explorer.
    A kind the user fixed at a level (W-36) gets only that level's agent."""
    pick = settings_for_level or (lambda lv: settings_for(kind, lv, profiles))
    fixed = fixed or {}
    kinds = list(KINDS) if kinds is None else kinds
    defs = []
    for role, levels_ in SUPERVISOR_LEVELS.items():
        if role not in kinds:
            continue
        for lv in ((fixed[role],) if role in fixed else levels_):
            name = f"{PREFIX}{role}-{lv}"
            defs.append({"name": name, "role": role, "level": lv,
                         "description": LEVEL_DESCRIPTIONS[role].format(level=lv),
                         "prompt": prompt(role).replace(f"**{PREFIX}{role}**", f"**{name}**"), "settings": pick(lv)})
    for role, lv in SUPERVISOR_FIXED.items():
        if kind_of(role) not in kinds:
            continue
        if role in STANCES and "reviewer" in fixed:  # the pair follows the reviewer's fixed level, never below high
            lv = fixed["reviewer"] if RANK[fixed["reviewer"]] >= RANK["high"] else None
            if lv is None:
                continue  # a reviewer fixed below `high` is a simple reviewer: no pair
        lv = fixed.get(role, lv)
        defs.append({"name": PREFIX + role, "role": role, "level": lv, "description": DESCRIPTIONS[role],
                     "prompt": prompt(role), "settings": pick(lv)})
    return defs


def supervisor_summary(defs: list[dict]) -> str:
    """'implementer min…max · reviewer low…max · explorer haiku/low · …' for the run log and board."""
    bits = []
    for role in SUPERVISOR_LEVELS:
        have = [d["level"] for d in defs if d["role"] == role]
        if have:
            bits.append(f"{role} {have[0]}…{have[-1]}" if len(have) > 1 else f"{role} {have[0]} (fixed by you)")
    for d in defs:
        if d["role"] == "explorer":
            s = "/".join(v for v in (d["settings"].get("model"), d["settings"].get("effort")) if v) or "inherits"
            bits.append(f"explorer {s}")
    if any(d["role"] in STANCES for d in defs):
        bits.append("debate pair for hard tasks")
    return " · ".join(bits)


def agent_used(name: str | None) -> str | None:
    """'implementer-high' for a subagent name the runner defined ('ai-rules-implementer-high'), else None."""
    name = str(name or "")
    return name[len(PREFIX):] if name.startswith(PREFIX) and len(name) > len(PREFIX) else None


def write_claude(folder: Path, defs: list[dict]) -> Path:
    """The `--agents` file for Claude Code."""
    out = {}
    for d in defs:
        entry = {"description": d["description"], "prompt": d["prompt"]}
        if CLAUDE_TOOLS[d["role"]]:
            entry["tools"] = CLAUDE_TOOLS[d["role"]]
        entry.update({k: v for k, v in d["settings"].items() if k in ("model", "effort")})
        out[d["name"]] = entry
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "claude-agents.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    return path


def _toml_str(value: str) -> str:
    return json.dumps(value)  # a JSON string with ASCII escapes is a valid TOML basic string


def write_codex(folder: Path, defs: list[dict]) -> dict:
    """One role file per subagent; returns the config overrides that register them for one session."""
    folder.mkdir(parents=True, exist_ok=True)
    overrides = {}
    for d in defs:
        lines = [f"developer_instructions = {_toml_str(d['prompt'])}",
                 f"sandbox_mode = {_toml_str(CODEX_SANDBOX[d['role']])}"]
        if d["settings"].get("model"):
            lines.append(f"model = {_toml_str(d['settings']['model'])}")
        if d["settings"].get("effort"):
            lines.append(f"model_reasoning_effort = {_toml_str(d['settings']['effort'])}")
        path = folder / f"{d['name']}.toml"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        overrides[f"agents.{d['name']}.description"] = d["description"]
        overrides[f"agents.{d['name']}.config_file"] = str(path.resolve())
    return overrides


def summary(defs: list[dict]) -> str:
    """'explorer haiku/low · implementer sonnet/low · reviewer sonnet/medium' for the run log and board; the
    reviewer's debate pair, when it is offered, is one more word, not two more agents."""
    bits = []
    for d in defs:
        if d["role"] in STANCES:
            continue
        s = "/".join(v for v in (d["settings"].get("model"), d["settings"].get("effort")) if v) or "inherits"
        bits.append(f"{d['role']} {s}")
    if any(d["role"] in STANCES for d in defs):
        bits.append("debate pair for hard work")
    return " · ".join(bits)
