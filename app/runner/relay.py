"""Relay mode: run one task across providers, switching on limits and outages, from saved state.

Rules implemented here (maintainer/design/relay-plan.md): switch only for agreed triggers; never on bad results
or unknown errors; an auth failure sets that provider or account aside with the exact sign-in command
and continues elsewhere (blocking only when nothing is left); confirm the old session stopped before a new one
starts (also across crashes, Ctrl+C and resume); discard late events; build every continuation
from durable state; keep budgets.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import drivers as dv
from .state import (EventLog, RunPaths, atomic_write, build_packet, changes, ensure_task_state, manifest, redact,
                    render)

STATUS_RE = re.compile(r"STATUS:\s*(done|needs-input|continuing)", re.I)
QUESTION_RE = re.compile(r"QUESTION:\s*(.+)", re.I)


@dataclass
class Policy:
    providers: list[str] = field(default_factory=lambda: ["codex", "claude"])
    switch_pct: float = 90.0
    wait_minutes: float = 15.0
    outage_retries: int = 2
    outage_backoff_s: list[float] = field(default_factory=lambda: [30.0, 120.0])
    outage_cooldown_min: float = 15.0
    unknown_reset_cooldown_min: float = 60.0
    min_dwell_min: float = 10.0
    max_switches_per_hour: int = 4
    max_attempts: int = 30
    max_no_progress: int = 3
    turn_timeout_min: float = 60.0
    outage_stall_s: float = 300.0  # only outage signals for this long → stop and treat as an outage
    urgent: bool = False
    approve_switches: bool = False  # strict profile: ask before the first switch unless pre-approved
    provider_caps: dict = field(default_factory=dict)  # {"claude": {"cost_usd": 5}, "codex": {"input_tokens": 2e6}}
    allowed_commands: list = field(default_factory=list)  # extra commands headless Claude may run, e.g. "npm test"
    # Effort tiers (V1-31): a cell in trouble (a failed check, or a session that changed nothing) goes up one build
    # level per trouble and stays there until it's done. `cost_efficient` brings back the thrifty rule: the least
    # capacity, two troubles per raise, never above `high`.
    escalate_after_failed_checks: int = 1
    escalate_cap: str = "max"
    cost_efficient: bool = False
    # Cell supervisor mode (W-35, opt-in): "supervisor" makes an army cell's session lead at
    # cell_supervisor_level and pick an agent of the right level for each task; "worker" is the session doing
    # the work itself.
    cell_mode: str = "worker"
    cell_supervisor_level: str = "high"
    subagents: bool = True  # give each session the ai-rules explorer, implementer and reviewer (runner/subagents.py)

    @classmethod
    def from_config(cls, cfg: dict, **overrides) -> "Policy":
        known = {k: v for k, v in (cfg or {}).items() if k in cls.__dataclass_fields__}
        known.update({k: v for k, v in overrides.items() if v is not None})
        if known.get("cost_efficient"):  # your own figures still win over the mode's
            known.setdefault("escalate_after_failed_checks", 2)
            known.setdefault("escalate_cap", "high")
        return cls(**known)


class Clock:
    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(max(0.0, seconds))


class UI:
    """Console interface. Tests use a scripted subclass."""

    def notify(self, text: str) -> None:
        print(text, flush=True)

    def ask(self, question: str) -> str | None:
        return None

    def poll_command(self) -> str | None:
        """Return 'switch', 'stop' or None. Checked between events."""
        return None

    def prompt(self, text: str) -> str | None:
        """Read one line from the user (the cell console); None when nobody can type."""
        return None


@dataclass
class Outcome:
    kind: str  # finished | limit | outage | auth | error | timeout | stopped | switch | blocked
    status: str | None = None  # done | needs-input | continuing
    question: str | None = None
    resets_at: float | None = None
    window: str | None = None
    detail: str = ""
    changed: bool = False
    switch_pending: str | None = None
    switch_window: str | None = None


def _fmt(ts) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M") if ts else "unknown"
    except (OverflowError, OSError, ValueError, TypeError):
        return "unknown"


class RunLocked(RuntimeError):
    pass


def legacy_lock_check(project: Path) -> None:
    """A runner older than 1.3.0 locks .agents/runs/.lock; refuse to run beside a live one."""
    old = Path(project) / ".agents" / "runs" / ".lock"
    try:
        pid = int(old.read_text().split()[0]) if old.exists() else None
    except (ValueError, IndexError, OSError):
        pid = None
    if pid and dv.pid_alive(pid):
        raise RunLocked(f"an older relay run (pid {pid}) is active in this project")


class Relay:
    def __init__(self, project: Path, task: str, drivers: dict, policy: Policy, ui: UI, clock: Clock | None = None,
                 run_id: str | None = None, task_id: str | None = None, check_cmd: str | None = None,
                 profile: str = "standard", preapproved_route: bool = False, shared_limits=None, inbox=None,
                 effort: dict | None = None, effort_profiles: dict | None = None, agent: dict | None = None,
                 config_source=None, driver_factory=None, env: dict | None = None,
                 supervisor: str | bool | None = None, team: dict | None = None, agents_from: str | None = None,
                 kinds: list | None = None):
        self.project = Path(project).resolve()
        # Extra environment for this run's agent sessions and its check. Army cells get their own temp folder
        # and their ids (TODO W-15), so parallel cells' tests can't collide on temp files, ports or databases.
        self.env = dict(env or {})
        self.inbox = inbox  # threads.CellInbox: the user's relayed messages to this cell (army mode, M3)
        self.effort_profiles = effort_profiles  # effort.profiles(cfg): what each level means per provider type
        # Army mode: the plan is the single source of truth for a cell's effort, pinned agent and providers.
        # The relay re-reads it before every session, so console changes never touch a running relay directly.
        self.config_source = config_source  # () -> {'effort', 'agent', 'providers'}
        self.driver_factory = driver_factory  # (provider) -> Driver, for providers added by a change
        self.shared = shared_limits  # accounts.SharedLimits: limits seen by other runs on this machine
        self.drivers = drivers
        self.policy = policy
        self.ui = ui
        self.clock = clock or Clock()
        run_id = run_id or datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        task_id = task_id or f"relay-{run_id}"
        self.paths = RunPaths(self.project, run_id, task_id)
        self.log = EventLog(self.paths.events)
        if self.paths.run_json.exists():
            self.run = json.loads(self.paths.run_json.read_text(encoding="utf-8"))
            self.policy.urgent = self.policy.urgent or self.run.get("urgent", False)
        else:
            self.run = {"run_id": run_id, "task_id": task_id, "task": task, "profile": profile,
                        "check_cmd": check_cmd, "providers": policy.providers, "status": "new", "attempt": 0,
                        "current": None, "history": [], "answers": [], "switches": [], "last_check": None,
                        "provider_state": {}, "usage": {}, "no_progress": 0, "errors_in_row": 0,
                        "pending_question": None, "preapproved_route": preapproved_route, "approved_switch": False,
                        "dwell_start": None, "urgent": policy.urgent, "active_pid": None}
        if effort is not None or config_source is not None:  # effort tiers (maintainer/design/effort-tiers.md): the caller wins
            self.run["effort"] = effort
        if agent is not None or config_source is not None or "agent" not in self.run:
            self.run["agent"] = agent  # a pinned {'provider', 'model'?, 'effort'?} from the user
        if supervisor is not None or config_source is not None or "supervisor" not in self.run:
            # Cell supervisor mode (W-35); the army decides per cell: the lead's level (True: the policy's), or None.
            self.run["supervisor"] = supervisor or None
            self.run["agents_from"] = agents_from  # the plan's level for the cell: the supervisor's first guess
        if team is not None or config_source is not None or "team" not in self.run:
            self.run["team"] = dict(team or {})  # levels the user fixed per kind of agent: {kind: {'level'}} (W-36)
            # The kinds of agent this session's job needs (W-38); None: every kind.
            self.run["kinds"] = list(kinds) if kinds is not None else None
        self._agents_saved = 0.0
        self._lock_path = self.project / ".ai-work" / "runs" / ".lock"
        self._have_lock = False

    # ------------------------------------------------------------ persistence, lock and board

    def save(self) -> None:
        self.paths.run.mkdir(parents=True, exist_ok=True)
        ignore = self.paths.run.parent / ".gitignore"
        if not ignore.exists():
            ignore.write_text("# ai-rules relay run records (local only)\n*\n", encoding="utf-8")
        atomic_write(self.paths.run_json, json.dumps(self.run, indent=2, default=str, allow_nan=False))
        atomic_write(self.paths.board, self.board())

    def _acquire_lock(self) -> None:
        legacy_lock_check(self.project)
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self._lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w") as f:
                    f.write(f"{os.getpid()} {self.run['run_id']}")
                self._have_lock = True
                return
            except FileExistsError:
                try:
                    pid = int(self._lock_path.read_text().split()[0])
                except (ValueError, IndexError, OSError):
                    pid = None
                if pid and dv.pid_alive(pid):
                    raise RunLocked(f"another relay run (pid {pid}) is active in this project")
                self._lock_path.unlink(missing_ok=True)  # stale lock from a crashed runner
        raise RunLocked("could not take the project lock")

    def _release_lock(self) -> None:
        if self._have_lock:
            self._lock_path.unlink(missing_ok=True)
            self._have_lock = False

    def board(self) -> str:
        r = self.run
        lines = [f"# Relay run {r['run_id']}", "", f"**Task:** {(r['task'].splitlines() or [''])[0][:120]}",
                 f"**Status:** {r['status']} · attempt {r['attempt']} · provider {r['current'] or '—'}",
                 f"**Profile:** {r['profile']} · **check:** `{r['check_cmd'] or 'none configured'}`", ""]
        if r.get("block_reason") and r["status"] == "blocked":
            lines += [f"**Blocked:** {r['block_reason']}", ""]
        if r["history"]:
            h = r["history"][-1]
            lines += [f"**Last attempt:** {h['provider']} → {h['outcome']}", ""]
        lines += ["| Provider | Usage (measured) | Window | Limited until | Notes |", "| --- | --- | --- | --- | --- |"]
        for name in r["providers"]:
            ps = r["provider_state"].get(name, {})
            u = r["usage"].get(name)
            usage = ", ".join(f"{k} {v}" for k, v in u.items()) if u else "unknown"
            pct = f"{ps['pct']:.0f}% {ps.get('window') or ''}".strip() if ps.get("pct") is not None else "unknown"
            if ps.get("unavailable"):
                until = "unavailable"
            else:
                until = _fmt(ps.get("cooldown_until")) if ps.get("cooldown_until", 0) > self.clock.now() else "—"
            lines.append(f"| {name} | {usage} | {pct} | {until} | {ps.get('note', '')} |")
        if r.get("pending_question"):
            lines += ["", f"**Waiting for you:** {r['pending_question']}"]
        if r.get("last_check"):
            c = r["last_check"]
            lines += ["", f"**Last check:** `{c['cmd']}` → {'passed' if c['ok'] else 'failed'}"]
        return "\n".join(lines) + "\n"

    def pstate(self, name: str) -> dict:
        return self.run["provider_state"].setdefault(name, {"cooldown_until": 0, "outages": 0, "note": "",
                                                            "resets": {}})

    def ready(self, name: str, now: float | None = None) -> bool:
        ps = self.pstate(name)
        return not ps.get("unavailable") and ps["cooldown_until"] <= (now if now is not None else self.clock.now())

    # ------------------------------------------------------------ main loop

    def start(self) -> str:
        try:
            self._acquire_lock()
        except RunLocked as e:
            self.ui.notify(f"■ Not started: {e}.")
            return "locked"
        try:
            return self._start()
        finally:
            self._release_lock()

    def _start(self) -> str:
        pid = self.run.get("active_pid")
        if pid and dv.pid_alive(pid):
            return self._block(f"the agent process from attempt {self.run['attempt']} (pid {pid}) is still running; "
                               "stop it before resuming")
        self.run["active_pid"] = None
        if self.run["status"] == "new":
            self.paths.run.mkdir(parents=True, exist_ok=True)
            atomic_write(self.paths.baseline, json.dumps(manifest(self.project)))
            ensure_task_state(self.paths, self.run["task"])
            self.log.add("run_started", task=self.run["task"], providers=self.policy.providers)
        else:  # resuming: give the run a fresh error/progress allowance
            self.run["errors_in_row"] = 0
            self.run["no_progress"] = 0
        for name in list(self.policy.providers):
            probe = (self.drivers[name].probe(cwd=str(self.project)) if name in self.drivers
                     else {"available": False, "reason": "no driver"})
            ps = self.pstate(name)
            if not probe.get("available"):
                ps["unavailable"], ps["note"] = True, f"unavailable: {probe.get('reason')}"
                self.log.add("provider_unavailable", provider=name, reason=probe.get("reason"))
            else:
                ps["unavailable"], ps["version"] = False, probe.get("version")
                if ps.get("note", "").startswith("unavailable"):
                    ps["note"] = ""
        if self.run.get("pending_question"):
            if not self._ask(self.run["pending_question"]):
                return self._finish("waiting-user")
        self.run["status"] = "running"
        self.save()
        return self.loop()

    def _apply_config(self) -> None:
        """Take the cell's current effort, pin and providers from the plan (army mode)."""
        if not self.config_source:
            return
        try:
            cfg = self.config_source()
        except Exception as e:  # never let a console change break the run
            self.log.add("config_error", detail=repr(e)[:300])
            return
        self.run["effort"], self.run["agent"] = cfg.get("effort"), cfg.get("agent")
        self.run["supervisor"], self.run["agents_from"] = cfg.get("supervisor") or None, cfg.get("agents_from")
        self.run["team"] = dict(cfg.get("team") or {})
        self.run["kinds"] = list(cfg["kinds"]) if cfg.get("kinds") is not None else None
        wanted = list(cfg.get("providers") or self.policy.providers)
        for p in wanted:
            if p not in self.drivers and self.driver_factory:
                self.drivers[p] = self.driver_factory(p)
                probe = self.drivers[p].probe(cwd=str(self.project))
                ps = self.pstate(p)
                ps["unavailable"] = not probe.get("available")
                if ps["unavailable"]:
                    ps["note"] = f"unavailable: {probe.get('reason')}"
        wanted = [p for p in wanted if p in self.drivers]
        if wanted and wanted != self.policy.providers:
            self.policy.providers = wanted
            self.run["providers"] = list(dict.fromkeys(list(self.run["providers"]) + wanted))
            self.log.add("providers_changed", providers=wanted)

    def loop(self) -> str:
        while True:
            self._apply_config()
            if self.run["attempt"] >= self.policy.max_attempts:
                return self._block(f"attempt budget used ({self.policy.max_attempts})")
            name = self.choose()
            if name == "__blocked__":
                return self.run["status"]
            if name is None:
                waits = [self.pstate(p)["cooldown_until"] for p in self.policy.providers
                         if not self.pstate(p).get("unavailable")]
                if not waits:
                    return self._block("no provider is available (all unavailable or blocked)")
                soonest = min(waits)
                self.ui.notify(f"All providers are limited. Waiting until {_fmt(soonest)} "
                               "(press s to try now, q to stop).")
                self.log.add("waiting", until=soonest)
                self.run["status"] = "waiting-capacity"
                self.save()
                cmd = self._wait(soonest - self.clock.now())
                if cmd == "stop":
                    return self._finish("paused")
                if cmd == "switch":  # the user asks to try anyway
                    for p in self.policy.providers:
                        self.pstate(p)["cooldown_until"] = 0
                    for p in self.policy.providers:  # also past limits other runs noted
                        self._clear_shared(p)
                    self.log.add("user_retry_now")
                self.run["status"] = "running"
                continue
            out = self.run_attempt(name)
            result = self.handle(name, out)
            if result is not None:
                return result

    def _sync_shared(self) -> None:
        if not self.shared:
            return
        for p in self.policy.providers:
            try:
                until = self.shared.until(p)
            except OSError:
                continue
            ps = self.pstate(p)
            left = until - self.clock.now()
            if left <= 0 or until <= ps["cooldown_until"]:
                continue
            if left <= self.policy.wait_minutes * 60 and not self.policy.urgent:
                continue  # a short reset: this run waits for it itself when it hits the limit, as the rules say
            ps["cooldown_until"], ps["note"] = until, f"limited (seen by another run); back at {_fmt(until)}"

    def _share(self, name: str, until: float, why: str) -> None:
        if self.shared:
            try:
                self.shared.note(name, until, why)
            except (OSError, TimeoutError) as e:
                self.log.add("shared_limits_error", provider=name, detail=str(e)[:200])

    def _clear_shared(self, name: str, noted_before: float | None = None) -> None:
        if self.shared:
            try:
                self.shared.clear(name, noted_before if noted_before is not None else time.time())
            except (OSError, TimeoutError) as e:
                self.log.add("shared_limits_error", provider=name, detail=str(e)[:200])

    def choose(self) -> str | None:
        self._sync_shared()
        now = self.clock.now()
        ready = [p for p in self.policy.providers if self.ready(p, now)]
        if not ready:
            return None
        cur = self.run["current"]
        preferred = ready[0]
        forced = self.run.pop("force_next", None)
        if forced in ready and forced != cur:
            target, reason = forced, "you asked to switch"
        elif cur in ready:
            dwell = now - (self.run.get("dwell_start") or now)
            if preferred != cur and dwell >= self.policy.min_dwell_min * 60:
                target, reason = preferred, f"returning to preferred provider {preferred}"
            else:
                return cur
        else:
            why = self.pstate(cur).get("note") if cur else ""
            target, reason = preferred, (f"{cur} unavailable ({why})" if cur else "starting")
        if cur and target != cur:
            if not self._approve_switch(cur, target, reason):
                return "__blocked__"
            self.run["switches"].append(now)
            self.run["errors_in_row"] = 0
            self.log.add("switch", frm=cur, to=target, reason=reason)
            self.ui.notify(f"-> Switching {cur} -> {target}: {reason}")
        if target != cur:
            self.run["dwell_start"] = now
        self.run["current"] = target
        return target

    def _approve_switch(self, cur: str, target: str, reason: str) -> bool:
        now = self.clock.now()
        recent = [t for t in self.run["switches"] if now - t < 3600]
        if len(recent) >= self.policy.max_switches_per_hour:
            ans = self.ui.ask(f"{len(recent)} provider switches in the last hour. Keep switching? (yes/no)")
            if not ans or not ans.strip().lower().startswith("y"):
                self._block("too many provider switches; waiting for your decision")
                return False
            self.run["switches"] = []
        if self.policy.approve_switches and not self.run["preapproved_route"] and not self.run["approved_switch"]:
            ans = self.ui.ask(f"Strict profile: approve switching this task from {cur} to {target} "
                              f"({reason})? Project files and the task state will be sent to {target}. (yes/no)")
            if not ans or not ans.strip().lower().startswith("y"):
                self._block(f"switch {cur} -> {target} needs your approval")
                return False
            self.run["approved_switch"] = True
        return True

    # ------------------------------------------------------------ one attempt

    def _prompt(self, name: str, attempt: int, ch: dict, events: list[dict]) -> tuple[str, int]:
        state_rel = self.paths.state.relative_to(self.project).as_posix()
        check = self.run["check_cmd"]
        values = {"run_id": self.run["run_id"], "attempt": attempt, "provider": name, "task": self.run["task"],
                  "state_path": state_rel, "profile": self.run["profile"],
                  "check_cmd": check or "the project's tests",
                  "budget": f"{self.policy.max_attempts - attempt} attempts left in this run",
                  "check_line": (f"When you say done, the runner itself runs `{check}` outside your sandbox, and "
                                 "sends you its output if it fails. Run it yourself first if you can. If your environment "
                                 "blocks it (for example 'Access is denied' or a denied command), don't retry or ask the user: "
                                 "finish the work, note this in the state file and end with `STATUS: done`."
                                 if check else "Run the project's relevant checks before saying done. If your environment "
                                 "blocks them, say which ones in your report and still end with `STATUS: done`.")}
        if attempt == 1 and not self.run["history"]:
            return render("relay-brief.md", values), 0
        text, secrets, stale = build_packet(self.paths, self.run, events, ch, values)
        if stale:
            self.log.add("state_stale", attempt=attempt)
        return text, secrets

    def _tier(self, name: str, attempt: int) -> tuple[str, dict]:
        """('plan' | 'build', concrete settings) for this session. The plan step is the first session of a
        cell whose plan level differs from its build level; a pinned agent overrides levels."""
        agent = self.run.get("agent")
        if agent and agent.get("provider") == name:
            return "build", {k: agent[k] for k in ("model", "effort") if agent.get(k)}
        effort = self.run.get("effort")
        if not effort or not self.effort_profiles:
            return "build", {}
        if self._supervising():  # the supervisor plans and leads itself: one fixed level, raised only on trouble
            return "build", self._settings_at(name, self._raised(self._supervisor_level()))
        # The plan step is only ever the cell's first finished session: never in the middle of building.
        planned = any(h["outcome"].startswith("finished") for h in self.run["history"])
        step = "plan" if effort.get("plan") != effort.get("build") and not planned else "build"
        from .effort import LEVELS, settings_for
        kind = getattr(self.drivers[name], "kind", "claude")
        level = self._raised(effort.get(step)) if step == "build" else effort.get(step)
        return step, self._settings_at(name, level)

    def _supervisor_level(self) -> str | None:
        """The lead session's level in cell supervisor mode: the policy's, or the one the user fixed (W-36)."""
        from .effort import LEVELS
        level = self.run.get("supervisor")
        level = self.policy.cell_supervisor_level if level is True else level
        return level if level in LEVELS else None

    def _supervising(self) -> bool:
        """True when this session leads the cell instead of doing its work (cell supervisor mode, W-35)."""
        return bool(self._supervisor_level() and self.run.get("effort") and self.effort_profiles
                    and not self.run.get("agent"))

    def _settings_at(self, name: str, level: str | None) -> dict:
        """Concrete settings for a level on this provider, stepping down past models its account refused."""
        from .effort import LEVELS, settings_for
        kind = getattr(self.drivers[name], "kind", "claude")
        refused = set((self.run.get("unavailable_models") or {}).get(name, []))
        settings = settings_for(kind, level, self.effort_profiles)
        i = LEVELS.index(level) if level in LEVELS else 0
        while settings.get("model") in refused:  # refused on this account: step down until a model works
            i -= 1
            if i < 0:
                settings.pop("model", None)  # nothing lower: the CLI's own default model
                break
            settings = settings_for(kind, LEVELS[i], self.effort_profiles)
        return settings

    def _subagents(self, name: str, folder: Path) -> tuple[dict, str | None, str]:
        """This session's team (runner/subagents.py): (driver settings, summary, the brief's text about it).
        A session has only the kinds of agent its job needs, and none at all gives ({}, None, '')."""
        from . import subagents as sa
        driver = self.drivers[name]
        kind = getattr(driver, "kind", "claude")
        agent, effort = self.run.get("agent"), self.run.get("effort")
        kinds = sa.team_kinds(self.run.get("kinds"))
        if not kinds:
            self.run["team_levels"] = {}
            return {}, None, ""
        fixed = {k: lv for k, lv in sa.user_team(self.run.get("team")).items() if k in kinds}  # the user's levels (W-36)
        if not self.effort_profiles:
            fixed = {}  # levels mean nothing without profiles
        pick = lambda lv: self._settings_at(name, lv)  # noqa: E731
        supervising = self._supervising()
        if supervising:  # one implementer and one reviewer per level, for the supervisor to choose from
            defs = sa.supervisor_definitions(kind, self.effort_profiles, pick, fixed, kinds)
            team = sa.supervisor_summary(defs)
        else:
            build = None
            if agent and agent.get("provider") == name:  # pinned: every subagent runs on the pinned settings
                role_levels = {r: None for r in sa.ROLES}
            elif effort and self.effort_profiles:
                build = self._raised(effort.get("build"))
                role_levels = sa.levels(build)
            elif self.effort_profiles:
                role_levels = sa.levels(None)
            else:
                role_levels = {r: None for r in sa.ROLES}
            role_levels.update(fixed)
            if "reviewer" in fixed:  # the debate pair is the reviewer's stronger form: it follows the reviewer
                role_levels.update(critic=fixed["reviewer"], conservative=fixed["reviewer"])
            # two reviewers who debate only for hard work; a reviewer the user fixed lower stays a simple one
            offered = sa.debate_offered(None if "reviewer" in fixed else build, fixed.get("reviewer"))
            defs = sa.definitions(kind, role_levels, self.effort_profiles or {}, pick, kinds, offered)
            team = sa.summary(defs)
        # name without the prefix → level, for the record of the agents this session starts
        self.run["team_levels"] = {d["name"][len(sa.PREFIX):]: d.get("level") for d in defs}
        debate = any(d["role"] in sa.STANCES for d in defs)
        text = render("subagents-supervisor.md" if supervising else "subagents.md", {
            "agents": sa.team_text(kinds, debate, supervising, fixed), "user_choices": sa.choices_text(fixed),
            "level": self.run.get("agents_from") or (effort or {}).get("build") or ""})
        if kind == "codex":
            return {"codex_overrides": sa.write_codex(folder, defs)}, team, text
        return {"claude_agents_file": str(sa.write_claude(folder, defs))}, team, text

    def _track_agent(self, attempt: int, data: dict) -> None:
        """Keep the record of the subagents this run's sessions start (W-36): the hub shows them per cell. The
        client reports them (drivers.AGENT); a client that doesn't leaves the record empty."""
        from .subagents import agent_used, kind_of
        agents = self.run.setdefault("agents", [])
        aid, phase = data.get("id"), data.get("phase")
        cur = next((a for a in agents if a["id"] == aid and a["attempt"] == attempt), None)
        now = self.clock.now()
        if phase == "started" and cur is None:
            short = agent_used(data.get("name")) or str(data.get("name") or "agent")
            role = kind_of(short) or short  # the kind: a critic or a conservative is the reviewer, as a pair
            agents.append({"id": aid, "attempt": attempt, "name": short, "role": role,
                           "level": (self.run.get("team_levels") or {}).get(short),
                           "task": redact(str(data.get("task") or ""))[0][:200], "status": "working",
                           "activity": "", "tokens": None, "tool_uses": None, "started": now, "ended": None,
                           "summary": ""})
            del agents[:-60]  # the record is for people: the latest are enough
            if agent_used(data.get("name")):
                counts = self.run.setdefault("agents_used", {})
                counts[short] = int(counts.get(short) or 0) + 1
            self.save()
        elif cur is not None and phase == "progress":
            cur["activity"] = redact(str(data.get("activity") or ""))[0][:200]
            for k in ("tokens", "tool_uses"):
                if data.get(k) is not None:
                    cur[k] = data[k]
            if time.monotonic() - self._agents_saved > 3.0:  # live for the hub, without writing on every step
                self._agents_saved = time.monotonic()
                self.save()
        elif cur is not None and phase == "finished":
            cur["status"] = "finished" if data.get("status") in (None, "completed") else str(data.get("status"))
            cur["ended"], cur["activity"] = now, ""
            cur["summary"] = redact(str(data.get("summary") or ""))[0][:400]
            for k in ("tokens", "tool_uses"):
                if data.get(k) is not None:
                    cur[k] = data[k]
            self.save()

    def _close_agents(self, attempt: int) -> None:
        """A turn ended: an agent of it that never reported an end was cut off with it."""
        cut = [a for a in self.run.get("agents") or [] if a["attempt"] == attempt and a["status"] == "working"]
        for a in cut:
            a["status"], a["ended"], a["activity"] = "stopped", self.clock.now(), ""
        if cut:
            self.save()

    def _raised(self, level: str | None) -> str | None:
        """The build level after automatic raises (one per trouble), capped at policy.escalate_cap."""
        from .effort import LEVELS
        steps = int(self.run.get("escalation") or 0)
        effort = self.run.get("effort") or {}
        if not steps or level not in LEVELS or self.run.get("agent") or effort.get("source") == "user":
            return level  # a level the user chose later, or a pinned agent, is never raised
        i = LEVELS.index(level)
        cap = LEVELS.index(self.policy.escalate_cap) if self.policy.escalate_cap in LEVELS else i
        return LEVELS[min(i + steps, max(i, cap))]

    def raised_build(self) -> str | None:
        """The raised build level, or None when no automatic raise applies right now."""
        base = self._supervisor_level() if self._supervising() else (self.run.get("effort") or {}).get("build")
        after = self._raised(base)
        return after if after != base else None

    def _maybe_escalate(self, trouble: str = "the check failed") -> None:
        """A cell in trouble gets one more build level, and keeps it until the task is done (V1-31): a failed
        attempt costs more than a stronger one. Trouble is a failed check or a session that changed nothing.
        A level the user chose, or a pinned agent, is left alone."""
        effort = self.run.get("effort")
        if not effort or self.run.get("agent") or effort.get("source") == "user" or not self.effort_profiles:
            return
        self.run["failed_checks"] = int(self.run.get("failed_checks") or 0) + 1  # troubles since the last raise
        if self.run["failed_checks"] < max(1, self.policy.escalate_after_failed_checks):
            return
        base = self._supervisor_level() if self._supervising() else effort.get("build")
        before = self._raised(base)
        self.run["escalation"] = int(self.run.get("escalation") or 0) + 1
        after = self._raised(base)
        if after == before:
            self.run["escalation"] -= 1  # already at the cap
            return
        self.run["failed_checks"] = 0
        self.log.add("effort_raised", before=before, after=after, trouble=trouble)
        self.ui.notify(f"Trouble at effort {before} ({trouble}): raising this task to {after} until it's done.")

    def run_attempt(self, name: str) -> Outcome:
        self.run["attempt"] += 1
        attempt = self.run["attempt"]
        self._attempt_started = time.time()  # wall clock, like the shared limits file
        adir = self.paths.attempt_dir(attempt)
        baseline = json.loads(self.paths.baseline.read_text(encoding="utf-8"))
        before = manifest(self.project)
        prompt, secrets = self._prompt(name, attempt, changes(baseline, before), self.log.read())
        if secrets:
            self.ui.notify(f"! Redacted {secrets} secret-looking value(s) from the handoff to {name}. Check the state file.")
            self.log.add("secrets_redacted", attempt=attempt, count=secrets)
        messages = self.inbox.pending() if self.inbox else []
        if messages:
            listing = "\n".join(f"- ({m['at']}) {m['text']}" + (f"\n  (super orchestrator: {m['note_for_cell']})"
                                                               if m.get("note_for_cell") else "") for m in messages)
            from .style import rules as style_rules
            prompt += render("user-messages.md", {"messages": listing, "reply_style": style_rules()})
        driver = self.drivers[name]
        check = self.run["check_cmd"]
        # The run's check, plus any commands the user listed (config relay.allowed_commands), may run headless.
        driver.allowed_commands = ([check] if check else []) + list(self.policy.allowed_commands or [])
        step, settings = self._tier(name, attempt)
        driver.attempt_settings = settings
        if self.env:
            driver.env.update(self.env)
        self._current_step = step
        driver.subagents, team, team_text = {}, None, ""
        if self.policy.subagents:
            try:
                driver.subagents, team, team_text = self._subagents(name, adir / "agents")
            except OSError as e:  # never lose a session over its helpers
                self.log.add("subagents_failed", attempt=attempt, detail=str(e)[:300])
        if team:
            prompt += team_text
            self.log.add("subagents", attempt=attempt, provider=name, team=team,
                         **({"mode": "supervisor"} if self._supervising() else {}))
        if step == "plan":
            prompt += render("plan-step.md", {"state_path": self.paths.state.relative_to(self.project).as_posix()})
        (adir / "prompt.md").write_text(prompt, encoding="utf-8")
        self.log.add("attempt_started", attempt=attempt, provider=name, messages=len(messages), step=step,
                     settings=settings)
        tier = " ".join(v for v in (settings.get("model"), settings.get("effort")) if v)
        self.ui.notify(f"[{name} #{attempt}] started" + (f" ({step} step: {tier})" if tier else ""))
        session = driver.start(prompt, str(self.project), attempt, str(adir / "stream.jsonl"))
        if messages:
            self.inbox.delivered([m["id"] for m in messages], attempt, name)
        self.run["active_pid"] = getattr(session, "pid", None)
        self.save()
        try:
            out = self._watch(name, attempt, session)
        except BaseException:
            if self.inbox:
                self.inbox.release(attempt, "interrupted")
            # Crash or Ctrl+C: never leave a writer running behind us.
            confirmed, detail = session.stop()
            self.log.add("stopped", attempt=attempt, confirmed=confirmed, detail=f"after interruption: {detail}")
            if confirmed:
                self.run["active_pid"] = None
                session.close()
            self.run["history"].append({"attempt": attempt, "provider": name, "outcome": "interrupted"})
            self.run["status"] = "paused" if confirmed else "blocked"
            self.save()
            raise
        try:
            return self._settle(name, attempt, session, before, baseline, out)
        finally:
            if self.inbox:
                self.inbox.release(attempt, "ended without a reply")  # no-op when the reply was already posted

    def _watch(self, name: str, attempt: int, session) -> dict:
        out = Outcome("error")
        finished, failure, last_text = None, None, ""
        deadline = self.clock.now() + self.policy.turn_timeout_min * 60
        last_progress = time.monotonic()
        ended = None
        while True:
            if self.clock.now() > deadline:
                failure = {"kind": "timeout", "detail": f"no finish within {self.policy.turn_timeout_min:g} min"}
                break
            if failure and failure["kind"] == "outage" and time.monotonic() - last_progress > self.policy.outage_stall_s:
                failure["detail"] = f"{failure['detail']} (no progress for {self.policy.outage_stall_s:.0f}s)"
                break
            cmd = self.ui.poll_command()
            if cmd == "restart" and finished is not None:
                cmd = None  # the turn already finished: keep its result; the message goes with the next turn
            if cmd in ("switch", "stop", "restart"):
                failure = {"kind": cmd if cmd != "stop" else "stopped",
                           "detail": "an urgent message from the user" if cmd == "restart" else f"user asked to {cmd}"}
                break
            if self._cap_reached(name):
                failure = {"kind": "cap", "detail": f"{name} reached its budget cap"}
                break
            ev = session.next_event(timeout=0.5)
            if ev == "timeout":
                # The agent process has exited (or reported its result) but a leftover child, such as a
                # dev server, still holds the output pipe: don't wait for end-of-stream forever.
                if session.exit_code() is not None or finished is not None:
                    ended = ended or time.monotonic()
                    if time.monotonic() - ended > 3.0:
                        self.log.add("stream_not_closed", attempt=attempt)
                        break
                continue
            if ev is None:
                break
            if ev.attempt != attempt:
                self.log.add("ignored_late_event", from_attempt=ev.attempt, current=attempt, type=ev.type)
                continue
            data = {**ev.data, "text": redact(ev.data.get("text", ""))[0]} if ev.type == dv.MESSAGE else ev.data
            self.log.add("agent", attempt=attempt, provider=name, type=ev.type, data=data)
            if ev.type == dv.AGENT:  # a subagent of this session started, moved or finished (W-36's record)
                self._track_agent(attempt, ev.data)
            if ev.type not in (dv.OUTAGE, dv.ERROR, dv.NOTE):
                last_progress = time.monotonic()
            self._on_event(name, ev, out)
            if ev.type == dv.MESSAGE:
                last_text = ev.data.get("text", "")
                first = last_text.strip().splitlines()[0][:160] if last_text.strip() else ""
                self.ui.notify(f"[{name} #{attempt}] {first}")
            elif ev.type == dv.MODEL_UNAVAILABLE:
                failure = {"kind": "model", "detail": ev.data.get("detail", "")}
            elif ev.type == dv.LIMIT_REACHED and not (failure and failure["kind"] == "model"):
                prev = failure if failure and failure["kind"] == "limit" else {}
                failure = {"kind": "limit", "resets_at": ev.data.get("resets_at") or prev.get("resets_at"),
                           "window": ev.data.get("window") or prev.get("window"),
                           "detail": ev.data.get("detail") or prev.get("detail", "")}
            elif ev.type == dv.AUTH:
                failure = {"kind": "auth", "detail": ev.data.get("detail", "")}
            elif ev.type == dv.OUTAGE and failure is None:
                failure = {"kind": "outage", "detail": ev.data.get("detail", "")}
            elif ev.type == dv.ERROR and not out.detail:
                out.detail = ev.data.get("detail", "")
            elif ev.type == dv.FINISHED:
                finished = ev.data
                if ev.data.get("text"):
                    last_text = ev.data["text"]
        self._close_agents(attempt)
        return {"out": out, "finished": finished, "failure": failure, "last_text": last_text}

    def _settle(self, name: str, attempt: int, session, before: dict, baseline: dict, w: dict) -> Outcome:
        out, finished, failure, last_text = w["out"], w["finished"], w["failure"], w["last_text"]
        confirmed, detail = session.stop()
        self.log.add("stopped", attempt=attempt, confirmed=confirmed, detail=detail)
        while True:  # drain anything that arrived after the stop: it can't change this run
            late = session.next_event(timeout=0.05)
            if late in (None, "timeout"):
                break
            self.log.add("ignored_late_event", from_attempt=late.attempt, current=attempt, type=late.type)
        if not confirmed:
            self._block(f"could not confirm that {name} stopped ({detail}); not starting another writer")
            return Outcome("blocked", detail=detail)
        session.close()
        self.run["active_pid"] = None
        after = manifest(self.project)
        state_rel = self.paths.state.relative_to(self.project).as_posix()
        moved = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
        out.changed = bool(moved - {state_rel})  # rewriting only the state file isn't progress on the task
        self.log.add("snapshot", attempt=attempt, changed=out.changed, state_only=bool(moved) and not out.changed,
                     changes=changes(baseline, after))
        code = session.exit_code()
        ok_finish = bool(finished and finished.get("ok"))
        if failure and failure["kind"] in ("auth", "switch", "stopped", "timeout", "cap", "restart", "model"):
            out.kind = failure["kind"]
        elif failure and failure["kind"] == "limit" and not ok_finish:
            out.kind = "limit"
        elif ok_finish or (finished is None and code == 0 and last_text):
            out.kind = "finished"
            if failure and failure["kind"] == "limit":  # finished, but the provider is now limited
                out.switch_pending, out.switch_window = "limit reached at the end of the turn", failure.get("window")
                out.resets_at = failure.get("resets_at")
        elif failure and failure["kind"] == "outage":
            out.kind = "outage"
        else:
            out.kind = "error"
            out.detail = out.detail or (finished or {}).get("subtype") or f"exit code {code}"
        if failure and out.kind != "finished":
            out.resets_at = failure.get("resets_at")
            out.window = failure.get("window")
            out.detail = failure.get("detail") or out.detail
        m = STATUS_RE.findall(last_text or "")
        out.status = m[-1].lower() if m else None
        q = QUESTION_RE.findall(last_text or "")
        out.question = q[-1].strip() if q else None
        if out.status == "needs-input" and not out.question:
            excerpt = redact((last_text or "").strip()[-600:])[0]
            out.question = f"The agent needs your input but didn't phrase a question. Its last words:\n{excerpt}"
        self.run["history"].append({"attempt": attempt, "provider": name,
                                    "outcome": out.kind + (f" ({out.status})" if out.status else ""),
                                    "step": getattr(self, "_current_step", None) if self.run.get("effort") else None,
                                    "settings": getattr(self.drivers[name], "attempt_settings", {}) or None})
        self.save()
        if self.inbox:
            try:
                self.inbox.after_attempt(attempt, name, out.kind, last_text or "")
            except Exception as e:  # the conversation must never break the run
                self.log.add("inbox_error", attempt=attempt, detail=repr(e)[:300])
        return out

    def _on_event(self, name: str, ev: dv.Event, out: Outcome) -> None:
        ps = self.pstate(name)
        window = ev.data.get("window")
        if ev.type in (dv.USAGE, dv.LIMIT_WARNING, dv.LIMIT_REACHED):
            if ev.data.get("pct") is not None:
                ps["pct"], ps["window"] = ev.data["pct"], window
            if ev.data.get("resets_at"):
                ps.setdefault("resets", {})[window or "unknown"] = ev.data["resets_at"]
        if ev.type == dv.USAGE:
            u = self.run["usage"].setdefault(name, {})
            usage = ev.data.get("usage") or {}
            for k in ("input_tokens", "output_tokens"):
                if isinstance(usage.get(k), (int, float)):
                    u[k] = u.get(k, 0) + usage[k]
            if isinstance(ev.data.get("cost_usd"), (int, float)):
                u["cost_usd"] = round(u.get("cost_usd", 0) + ev.data["cost_usd"], 4)
        pct = ev.data.get("pct")
        if ev.type in (dv.LIMIT_WARNING, dv.USAGE) and pct is not None and pct >= self.policy.switch_pct:
            out.switch_pending = f"usage at {pct:.0f}% of the {window or 'current'} window"
            out.switch_window = window

    def _cap_reached(self, name: str) -> bool:
        cap = (self.policy.provider_caps or {}).get(name) or {}
        used = self.run["usage"].get(name) or {}
        return any(isinstance(used.get(k), (int, float)) and used[k] >= v for k, v in cap.items())

    def _reset_for(self, name: str, window: str | None) -> float | None:
        resets = self.pstate(name).get("resets") or {}
        ts = resets.get(window or "unknown") or (max(resets.values()) if resets and not window else None)
        return ts if ts and ts > self.clock.now() else None

    # ------------------------------------------------------------ outcomes

    def handle(self, name: str, out: Outcome) -> str | None:
        now = self.clock.now()
        ps = self.pstate(name)
        if out.kind == "blocked":
            return self.run["status"]
        if out.kind != "outage":
            ps["outages"] = 0
        if out.kind == "auth":
            from .accounts import login_hint
            hint = login_hint(name)
            ps["unavailable"], ps["note"] = True, f"sign-in problem: {hint}, then resume"
            self.log.add("account_unavailable", provider=name, detail=out.detail)
            others = [p for p in self.policy.providers if p != name and not self.pstate(p).get("unavailable")]
            if not others:
                return self._block(f"{name}: authentication or account problem ({out.detail}). To fix it, {hint}, "
                                   "then resume.", kind="auth")
            self.ui.notify(f"! {name}: sign-in problem ({out.detail}). Set aside for this run; to fix it, {hint}. "
                           "Continuing on the other providers.")
            return None
        if out.kind == "stopped":
            return self._finish("paused")
        if out.kind == "model":  # this model is refused on this account: not a limit, so no cooldown and nothing shared
            model = (getattr(self.drivers[name], "attempt_settings", {}) or {}).get("model")
            if self.run.get("agent") or not model:
                return self._block(f"{name} refused the model {model or '(its default)'} ({out.detail}). Choose "
                                   "another with /agent or relay.effort_profiles, then resume.")
            refused = self.run.setdefault("unavailable_models", {}).setdefault(name, [])
            if model not in refused:
                refused.append(model)
            self.ui.notify(f"{name} can't use {model} on this account ({out.detail}). Using the next lower level "
                           "for this run.")
            self.log.add("model_unavailable", provider=name, model=model, detail=out.detail)
            return None
        if out.kind == "restart":  # urgent user message: a fresh session on the same provider, at once
            self.ui.notify(f"Restarting on {name} with your urgent message.")
            return None
        if out.kind == "switch":
            self._sync_shared()
            others = [p for p in self.policy.providers if p != name and self.ready(p, now)]
            if others:
                self.run["force_next"] = others[0]
            else:
                self.ui.notify(f"No other provider is ready; continuing on {name}.")
            return None
        if out.kind == "cap":
            ps["unavailable"], ps["note"] = True, "budget cap for this run reached"
            self.ui.notify(f"{name} reached its budget cap for this run. Continuing elsewhere.")
            return None
        if out.kind == "limit":
            reset = out.resets_at or self._reset_for(name, out.window)
            if reset and reset - now <= self.policy.wait_minutes * 60 and not self.policy.urgent:
                self.ui.notify(f"{name} hit its limit; it resets at {_fmt(reset)}, within "
                               f"{self.policy.wait_minutes:.0f} min. Waiting instead of switching.")
                self.log.add("waiting", provider=name, until=reset + 60)
                self._share(name, reset + 60, "limit reached (short reset)")
                cmd = self._wait(reset + 60 - now)
                if cmd == "stop":
                    return self._finish("paused")
                if cmd == "switch":
                    ps["cooldown_until"] = reset + 60
                return None
            until = (reset + 60) if reset else now + self.policy.unknown_reset_cooldown_min * 60
            ps["cooldown_until"], ps["note"] = until, f"limit reached; back at {_fmt(until)}"
            self._share(name, until, "limit reached")
            self.ui.notify(f"{name} hit its usage limit (resets {_fmt(reset)}). Continuing elsewhere.")
            return None
        if out.kind == "outage":
            ps["outages"] += 1
            if ps["outages"] <= self.policy.outage_retries:
                wait = self.policy.outage_backoff_s[min(ps["outages"], len(self.policy.outage_backoff_s)) - 1]
                self.ui.notify(f"{name} outage ({out.detail}). Retry {ps['outages']}/{self.policy.outage_retries} in {wait:.0f}s.")
                if self._wait(wait) == "stop":
                    return self._finish("paused")
                return None
            ps["outages"] = 0
            ps["cooldown_until"] = now + self.policy.outage_cooldown_min * 60
            ps["note"] = f"repeated outage; retry after {_fmt(ps['cooldown_until'])}"
            self.ui.notify(f"{name} keeps failing ({out.detail}). Switching provider.")
            return None
        if out.kind in ("error", "timeout"):
            self.run["errors_in_row"] += 1
            if self.run["errors_in_row"] >= 2:
                return self._block(f"{name} failed twice in a row ({out.detail}). Not switching for unknown errors.")
            self.ui.notify(f"{name} failed ({out.detail}). Retrying once on the same provider.")
            return None
        # finished
        self.run["errors_in_row"] = 0
        if not out.switch_pending:
            self._clear_shared(name, self._attempt_started)  # it worked: older limit notes are out of date
        if out.switch_pending:
            alternatives = [p for p in self.policy.providers if p != name and self.ready(p, now)]
            if alternatives:
                reset = out.resets_at or self._reset_for(name, out.switch_window)
                until = (reset + 60) if reset else now + self.policy.unknown_reset_cooldown_min * 60
                ps["cooldown_until"], ps["note"] = until, f"{out.switch_pending}; resting until {_fmt(until)}"
                self._share(name, until, out.switch_pending)
                self.log.add("proactive_switch", provider=name, reason=out.switch_pending)
            else:
                ps["note"] = f"{out.switch_pending}; no other provider ready, continuing here"
                self.log.add("proactive_switch_skipped", provider=name, reason="no alternative ready")
        if out.status == "needs-input" and out.question:
            if not self._ask(out.question):
                return self._finish("waiting-user")
            return None
        if out.status == "done":
            ok = self.verify()
            if ok is not False:
                self.run["no_progress"] = 0
                if self.inbox and self.inbox.pending():  # a message arrived during the last turn: answer it first
                    self.ui.notify("Done, but a message from the user is waiting; one more turn to answer it.")
                    return None
                note = "verified" if ok else "done (claimed; no check configured)"
                self.ui.notify(f"OK: task {note}.")
                return self._finish("done" if ok else "done-unverified")
            self.ui.notify("The agent said done, but the check failed. Continuing.")
            self._maybe_escalate()
            return None
        if not out.changed and getattr(self, "_current_step", None) != "plan":  # planning only writes the state file
            self.run["no_progress"] += 1
            if self.run["no_progress"] >= self.policy.max_no_progress:
                return self._block(f"no file changes in {self.run['no_progress']} attempts in a row")
            self._maybe_escalate("a session changed nothing")
        else:
            self.run["no_progress"] = 0
        return None

    def _wait(self, seconds: float) -> str | None:
        """Wait, but keep the console keys working. Returns 'stop', 'switch' or None (waited it out)."""
        if type(self.clock) is not Clock:  # tests use a fake clock
            self.clock.sleep(seconds)
            return None
        end = time.monotonic() + max(0.0, seconds)
        told = False
        while time.monotonic() < end:
            cmd = self.ui.poll_command()
            if cmd in ("stop", "switch"):
                return cmd
            if cmd == "restart" and not told:  # nothing to restart while waiting: say so, it goes with the next turn
                self.ui.notify("Your urgent message is queued: no provider can take a turn right now. It goes "
                               "with the next turn.")
                told = True
            time.sleep(0.5)
        return None

    def _ask(self, question: str) -> bool:
        self.run["pending_question"] = question
        self.run["status"] = "waiting-user"
        self.save()
        answer = self.ui.ask(question)
        if not answer:
            return False
        self.run["answers"].append({"q": question, "a": answer})
        self.run["pending_question"] = None
        self.run["status"] = "running"
        self.log.add("user_answer", question=question)
        self.save()
        return True

    def verify(self) -> bool | None:
        cmd = self.run["check_cmd"]
        if not cmd:
            return None
        try:
            r = subprocess.run(cmd, shell=True, cwd=self.project, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=1800,
                               env={**os.environ, **self.env} if self.env else None)
            ok, code, tail = r.returncode == 0, r.returncode, (r.stdout + r.stderr)[-1500:]
        except subprocess.TimeoutExpired:
            ok, code, tail = False, None, "timed out"
        self.run["last_check"] = {"cmd": cmd, "ok": ok, "code": code, "tail": redact(tail)[0]}
        self.log.add("check", cmd=cmd, ok=ok, code=code)
        self.save()
        return ok

    def _block(self, reason: str, kind: str | None = None) -> str:
        self.ui.notify(f"BLOCKED: {reason}")
        self.log.add("blocked", reason=reason)
        self.run["block_reason"] = reason
        if kind:
            self.run["block_kind"] = kind  # "auth": every provider has a sign-in problem (the army stops, W-32)
        else:
            self.run.pop("block_kind", None)
        return self._finish("blocked")

    def _finish(self, status: str) -> str:
        self.run["status"] = status
        self.log.add("run_status", status=status)
        self.save()
        return status
