"""The settings page: every setting the runner reads from config/local.json, with what it means."""
from __future__ import annotations

import json
from pathlib import Path

from . import store

PKG = Path(__file__).resolve().parents[2]
LEVELS = ["min", "low", "medium", "high", "max"]
# (key path in config/local.json, label, kind, choices or None, help)
FIELDS = [
    ("relay.provider", "Provider", "choice", ["claude", "codex"],
     "Which AI runs the work: Claude (Claude Code) or Codex. A run uses this one provider from start to end."),
    ("relay.oneshot.autonomy", "One-shot autonomy", "choice", ["checkpoint", "autonomous", "big-decisions"],
     "checkpoint: approve the spec and plan once · autonomous: never ask · big-decisions: cells ask about big choices."),
    ("profile", "Default profile for new projects", "choice", ["beginner", "standard", "strict"],
     "How careful agents are: beginner explains and asks little, strict asks before anything risky."),
    ("client", "Default client for new projects", "choice", ["claude-code", "codex", "both"],
     "Which tool's instruction files a new project gets: Claude Code, Codex, or both."),
    ("relay.policy.max_attempts", "Sessions per task, at most", "int", None,
     "A task (or cell) stops after this many agent sessions."),
    ("relay.policy.cost_efficient", "Cost-efficient effort", "bool", None,
     "Off (default): each cell gets the level most likely to succeed first time, and goes up one level each time it "
     "runs into trouble, until it's done. On: cells get the least capacity that will do, and are raised more slowly."),
    ("relay.policy.escalate_after_failed_checks", "Raise effort after this many troubles", "int", None,
     "A trouble is a failed check or a session that changed nothing. Empty = 1 (2 when cost-efficient)."),
    ("relay.policy.escalate_cap", "Highest automatic effort", "choice", LEVELS,
     "The automatic raise never goes above this level. Unset = max (high when cost-efficient)."),
    ("relay.policy.cell_mode", "How a cell works", "choice", ["worker", "supervisor"],
     "worker: the cell's session does the work itself. supervisor (in preview): for cells planned medium or higher, the session "
     "leads at a fixed high level and gives each task to an agent whose level it picks, one level up on trouble."),
    ("relay.policy.subagents", "Let sessions use helper agents", "bool", None,
     "A session can hand parts of its work to helper agents (explorer, implementer, writer, reviewer, critic and "
     "conservative), each matched to the session's level."),
    ("relay.codex_driver", "Codex driver", "choice", ["exec", "app-server"],
     "How Helm talks to Codex. app-server (in preview) also shows how much of your Codex usage is left."),
    ("relay.effort_profiles", "Effort profiles", "json", None,
     "Which model and effort each level (min to max) uses, per provider, as JSON: {\"claude\": {\"low\": {\"model\": \"sonnet\", \"effort\": \"low\"}}}. Empty: the built-in choices."),
    ("relay.single_provider", "One provider per run (parked handover when off)", "bool", None,
     "Work in progress: turning this off brings back handover between providers."),
    ("relay.multi_account", "Several accounts per provider", "bool", None,
     "Work in progress (parked): several Claude accounts that switch automatically."),
]
# Shown under "Advanced" on the settings page (W-52).
ADVANCED = {"relay.policy.escalate_after_failed_checks", "relay.policy.escalate_cap", "relay.policy.cell_mode",
            "relay.policy.subagents", "relay.codex_driver", "relay.effort_profiles"}
# Parked work in progress: hidden from the page unless AI_RULES_DEV=1; the runner still reads them from the file.
IN_DEVELOPMENT = {"relay.single_provider", "relay.multi_account"}
DEFAULTS = {"relay.provider": "claude", "relay.oneshot.autonomy": "checkpoint", "profile": "standard",
            "client": "claude-code", "relay.policy.max_attempts": 30, "relay.policy.escalate_after_failed_checks": 1,
            "relay.policy.escalate_cap": "max", "relay.policy.cost_efficient": False, "relay.policy.cell_mode": "worker",
            "relay.policy.subagents": True, "relay.codex_driver": "exec",
            "relay.effort_profiles": {}, "relay.single_provider": True, "relay.multi_account": False}


def config_path() -> Path:
    """config/local.json, or AI_RULES_LOCAL_CONFIG (tests never touch the owner's file)."""
    import os
    raw = os.environ.get("AI_RULES_LOCAL_CONFIG")
    return Path(raw) if raw else PKG / "config" / "local.json"


def _get(data: dict, dotted: str):
    cur = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _set(data: dict, dotted: str, value) -> None:
    parts = dotted.split(".")
    cur = data
    for part in parts[:-1]:
        if not isinstance(cur.get(part), dict):
            cur[part] = {}
        cur = cur[part]
    cur[parts[-1]] = value


def dev_mode() -> bool:
    import os
    return os.environ.get("AI_RULES_DEV") == "1"


def read() -> list[dict]:
    data = store.read_json(config_path(), {})
    out = []
    for key, label, kind, choices, help_text in FIELDS:
        if key in IN_DEVELOPMENT and not dev_mode():
            continue
        value = _get(data, key)
        out.append({"key": key, "label": label, "kind": kind, "choices": choices, "help": help_text,
                    "group": "advanced" if key in ADVANCED | IN_DEVELOPMENT else "main",
                    "value": DEFAULTS.get(key) if value is None else value, "is_default": value is None})
    return out


def write(values: dict) -> list[str]:
    """Validate and save the given settings; returns problems (nothing is saved when there are any)."""
    kinds = {k: (kind, choices) for k, _, kind, choices, _ in FIELDS}
    labels = {k: label for k, label, *_ in FIELDS}  # problems name the setting as the page shows it
    problems, clean = [], {}
    for key, value in values.items():
        if key not in kinds:
            problems.append(f"unknown setting {key}")
            continue
        kind, choices = kinds[key]
        if kind == "choice" and value not in choices:
            problems.append(f"{labels[key]}: choose one of {', '.join(choices)}")
        elif kind == "int" and (not isinstance(value, int) or isinstance(value, bool) or value < 1):
            problems.append(f"{labels[key]}: a whole number, 1 or more")
        elif kind == "bool" and not isinstance(value, bool):
            problems.append(f"{labels[key]}: on or off")
        elif kind == "json":
            if isinstance(value, str):
                try:
                    value = json.loads(value or "{}")
                except ValueError as e:
                    problems.append(f"{labels[key]}: not valid JSON ({e})")
                    continue
            if not isinstance(value, dict):
                problems.append(f"{labels[key]}: must be a JSON object")
        clean[key] = value
    if problems:
        return problems
    with store.locked():
        data = store.read_json(config_path(), {})
        for key, value in clean.items():
            _set(data, key, value)
        store.write_json(config_path(), data)
    return []
