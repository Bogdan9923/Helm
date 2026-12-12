"""Effort tiers per cell (maintainer/design/effort-tiers.md): the right capacity for the job.

The rule (owner, 2026-11-12, V1-31): pick the level most likely to succeed first time, because failed cheap
sessions cost more than one good one; raise a cell in trouble one level at a time, until it's done; never lower.
With `relay.policy.cost_efficient`, the planner picks the least capacity that will do instead.

A cell has a level for its plan step (first session) and its build step (later sessions): min, low, medium,
high or max. The planner proposes a level per cell; the runner applies floors that only raise it; the user's
choice (plan JSON `effort_override` or `agent`, or `/effort` and `/agent` in the cell console) wins over
both. A level becomes concrete per provider through effort profiles (config relay.effort_profiles).
"""
from __future__ import annotations

import re

LEVELS = ("min", "low", "medium", "high", "max")
RANK = {lv: i for i, lv in enumerate(LEVELS)}
# Placed by performance per cost (owner request 2026-11-05; prices and vendor benchmarks checked that day,
# sources in maintainer/design/effort-tiers.md). Per million tokens, input/output:
#   Claude: Haiku 5.5 $0.10/$0.50 · Sonnet 5.5 $2/$10 · Opus 5.5 $4/$20 · Fable 5.1 $10/$50
#   Codex (0.166.0 catalog): GPT-6 Luna $0.1/$0.5 · GPT-6.1 Terra $1/$5 · GPT-6.1 Sol $2/$10 · GPT-6 Astra $10/$50
# Sonnet scores close to Opus on coding at half the price, and GPT-6.1 Sol at high effort matches Astra at a
# fifth of the price, so those carry the middle levels. Claude's `max` is Opus 5.5 at its highest effort, not
# Fable 5.1: on the coding benchmarks found, Fable is level with Opus (SWE-bench Pro subset 92.3% vs 92.8%) at
# 2.5x the price, needs usage credits on some plans, and has extra safeguards (owner's call, 2026-11-05).
DEFAULT_PROFILES = {
    "claude": {"min": {"model": "haiku", "effort": "low"},
               "low": {"model": "sonnet", "effort": "low"},
               "medium": {"model": "sonnet", "effort": "medium"},
               "high": {"model": "opus", "effort": "high"},
               "max": {"model": "opus", "effort": "max"}},
    "codex": {"min": {"model": "gpt-6-luna", "effort": "low"},
              "low": {"model": "gpt-6.1-terra", "effort": "medium"},
              "medium": {"model": "gpt-6.1-sol", "effort": "medium"},
              "high": {"model": "gpt-6.1-sol", "effort": "high"},
              "max": {"model": "gpt-6-astra", "effort": "xhigh"}},
}
# Values each CLI accepts (Claude Code 2.1.318 `--effort`; codex-rs 0.166.0 ReasoningEffort).
CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")
# Codex 0.166.0's gpt-6 models support low…max (and `ultra`, which also turns on multi-agent mode, so it isn't
# offered here); `none`, `minimal` and `persistent` exist in the enum but no current model accepts them.
CODEX_EFFORTS = ("low", "medium", "high", "xhigh", "max")


# The planner brief's effort rule (templates/orchestration/plan-brief.md, {{effort_rule}}), per mode.
RULE = {
    False: "give each cell the level at which it will most likely succeed on its first try. A failed attempt costs "
           "more than a stronger first one: several cheap sessions and their fixes cost more than one good session. "
           "Don't go above what the work needs either. A cell that runs into trouble is raised one level at a "
           "time by the runner and keeps that level until it's done; levels are never lowered.",
    True: "the user asked for cost efficiency: give each cell the *least* capacity that does its work well. A cell "
          "whose check keeps failing is raised one level by the runner, up to `high`.",
}


def rule(cost_efficient: bool) -> str:
    return RULE[bool(cost_efficient)]


def kind_of(provider: str) -> str:
    try:
        from .accounts import get
        return get(provider)["type"]
    except Exception:
        return "codex" if provider.startswith("codex") else "claude"


def valid_efforts(kind: str) -> tuple:
    return CODEX_EFFORTS if kind == "codex" else CLAUDE_EFFORTS
MIN_WORDS = re.compile(r"\b(typos?|spelling|wording|format\w*|whitespace|comments?|rename|renaming|bump)\b", re.I)
LOW_WORDS = re.compile(r"\b(refactor\w*|move|moving|docs?|documentation|readme|lint\w*|config\w*|cleanup|clean up|"
                       r"tests? for existing)\b", re.I)
HIGH_WORDS = re.compile(r"\b(architect\w*|design|schema|migrat\w*|security|secur\w*|auth\w*|concurren\w*|thread\w*|"
                        r"async|performance|protocol|interface|contract|data model|framework|rewrite)\b", re.I)


def _max(a: str, b: str) -> str:
    return a if RANK[a] >= RANK[b] else b


def parse_level(value) -> dict | None:
    """'medium' or {'plan': 'medium', 'build': 'low'} -> {'plan': .., 'build': ..}; None if invalid."""
    if isinstance(value, str) and value in LEVELS:
        return {"plan": value, "build": value}
    if isinstance(value, dict) and set(value) <= {"plan", "build"} and value:
        build = value.get("build") or value.get("plan")
        plan = value.get("plan") or build
        if plan in LEVELS and build in LEVELS:
            return {"plan": plan, "build": build}
    return None


def validate_cell(cell: dict, providers: tuple) -> list[str]:
    errs, where = [], f"cell '{cell.get('id')}'"
    for key in ("effort", "effort_override"):
        if cell.get(key) is not None and parse_level(cell[key]) is None:
            errs.append(f"{where}: {key} must be one of {', '.join(LEVELS)}, or {{\"plan\": .., \"build\": ..}}")
    agent = cell.get("agent")
    if agent is not None:
        if not isinstance(agent, dict) or agent.get("provider") not in providers:
            errs.append(f"{where}: agent must be {{\"provider\": one of {', '.join(providers)}, \"model\"?, \"effort\"?}}")
        elif not all(isinstance(agent.get(k), str) for k in ("model", "effort") if agent.get(k) is not None):
            errs.append(f"{where}: agent model and effort must be strings")
        elif agent.get("effort") and agent["effort"] not in valid_efforts(kind_of(agent["provider"])):
            errs.append(f"{where}: agent effort '{agent['effort']}' isn't one {agent['provider']} accepts "
                        f"({', '.join(valid_efforts(kind_of(agent['provider'])))})")
    return errs


def heuristic(cell: dict) -> tuple[str, str]:
    """The runner's own estimate when the planner gave no level. It never picks `max`: that's for the planner or
    the user to choose on purpose."""
    text = f"{cell.get('objective', '')} {cell.get('contracts', '')}"
    if HIGH_WORDS.search(text):
        level, why = "high", f"the objective mentions '{HIGH_WORDS.search(text).group(0)}'"
    elif MIN_WORDS.search(text):
        level, why = "min", f"the objective mentions '{MIN_WORDS.search(text).group(0)}'"
    elif LOW_WORDS.search(text):
        level, why = "low", f"the objective mentions '{LOW_WORDS.search(text).group(0)}'"
    else:
        level, why = "medium", "a feature-sized objective"
    if len(cell.get("owns", [])) > 8:
        level, why = _max(level, "medium"), why + "; it owns many files"
    elif len(cell.get("owns", [])) > 3:
        level, why = _max(level, "low"), why + "; it owns several files"
    return level, why


def decide(plan: dict, cell: dict) -> dict:
    """The cell's levels and why: {'plan', 'build', 'source', 'reasons': [...]}."""
    if cell.get("agent"):
        return {"plan": None, "build": None, "source": "agent", "reasons": ["pinned to a specific agent by the user"]}
    override = parse_level(cell.get("effort_override"))
    if override:
        return {**override, "source": "user", "reasons": ["set by the user"]}
    proposed = parse_level(cell.get("effort"))
    reasons = []
    if proposed:
        levels = dict(proposed)
        reasons.append(f"planner: {cell.get('effort_reason') or 'no reason given'}")
        source = "planner"
    else:
        lv, why = heuristic(cell)
        levels = {"plan": lv, "build": lv}
        reasons.append(f"runner estimate: {why}")
        source = "runner"
    dependents = [c["id"] for c in plan.get("cells", []) if cell["id"] in c.get("depends_on", [])]
    if len(dependents) >= 2:
        for step in ("plan", "build"):
            if RANK[levels[step]] < RANK["medium"]:
                levels[step] = "medium"
        reasons.append(f"floor: {len(dependents)} cells depend on it ({', '.join(dependents)})")
    if dependents and (cell.get("contracts") or "").strip() and RANK[levels["plan"]] < RANK["medium"]:
        levels["plan"] = "medium"
        reasons.append("floor: it provides contracts other cells use, so its plan step is at least medium")
    if RANK[levels["plan"]] < RANK[levels["build"]]:
        levels["plan"] = levels["build"]  # planning never gets less than building
    return {**levels, "source": source, "reasons": reasons}


def profiles(cfg: dict | None) -> dict:
    out = {k: {lv: dict(v) for lv, v in d.items()} for k, d in DEFAULT_PROFILES.items()}
    for kind, levels in ((cfg or {}).get("effort_profiles") or {}).items():
        if kind in out and isinstance(levels, dict):
            for lv, settings in levels.items():
                if lv in LEVELS and isinstance(settings, dict):
                    clean = {k: v for k, v in settings.items() if k in ("model", "effort") and isinstance(v, str)}
                    if clean.get("effort") and clean["effort"] not in valid_efforts(kind):
                        clean.pop("effort")  # the CLI would ignore or reject it; keep the model only
                    out[kind][lv] = clean
    return out


def settings_for(kind: str, level: str | None, profile_map: dict) -> dict:
    """Concrete {'model'?, 'effort'?} for a provider type at a level (empty: the CLI's own defaults)."""
    if not level:
        return {}
    return dict((profile_map.get(kind) or {}).get(level) or {})


def parse_agent(words: list[str]) -> tuple[dict | None, str | None]:
    """`claude opus max`, `claude effort=high`, `codex model=gpt-5.5 effort=xhigh` -> (agent, problem)."""
    if not words:
        return None, "name a provider"
    agent = {"provider": words[0]}
    kind = kind_of(words[0])
    for w in words[1:]:
        if "=" in w:
            k, v = w.split("=", 1)
            if k not in ("model", "effort") or not v:
                return None, f"unknown setting '{w}' (use model=… or effort=…)"
            agent[k] = v
        elif w in valid_efforts(kind) and "effort" not in agent:
            agent["effort"] = w  # a bare effort word is the effort, not a model
        elif "model" not in agent:
            agent["model"] = w
        else:
            return None, f"'{w}' isn't an effort {words[0]} accepts ({', '.join(valid_efforts(kind))})"
    if agent.get("effort") and agent["effort"] not in valid_efforts(kind):
        return None, f"effort '{agent['effort']}' isn't one {words[0]} accepts ({', '.join(valid_efforts(kind))})"
    return agent, None


def describe(decision: dict, agent: dict | None = None, supervisor: str | None = None) -> str:
    if agent:
        bits = [agent.get("provider", "?")] + [agent[k] for k in ("model", "effort") if agent.get(k)]
        return "agent " + " ".join(bits)
    if supervisor:  # cell supervisor mode (W-35): the session leads at a fixed level; the plan's level is a first guess
        return f"supervisor {supervisor}, agents from {decision['build']}"
    if decision["plan"] == decision["build"]:
        return f"effort {decision['build']}"
    return f"effort plan {decision['plan']}, build {decision['build']}"
