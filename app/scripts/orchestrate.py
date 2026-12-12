#!/usr/bin/env python3
"""Helm runner — relay mode (M1) and army mode (M2 v1). Standard library only, Python 3.10+.

  python scripts/orchestrate.py probe
  python scripts/orchestrate.py run --project PATH [--providers codex,claude] [--check "pytest -q"] "task text"
  python scripts/orchestrate.py resume --project PATH --run RUN_ID
  python scripts/orchestrate.py status --project PATH [--run RUN_ID]
  python scripts/orchestrate.py plan --project PATH "goal"          # writes tasks/<id>-run-plan.json
  python scripts/orchestrate.py validate-plan FILE
  python scripts/orchestrate.py army --project PATH --plan FILE     # parallel cells in git worktrees
  python scripts/orchestrate.py army --project PATH --resume ARMY_ID
  python scripts/orchestrate.py accounts add claude [--name claude-2]   # sign in to another Claude account
  python scripts/orchestrate.py accounts list                           # then use: --providers claude,claude-2,codex

The runner is the supervisor: it starts one headless agent session at a time (Codex or Claude
Code), watches its structured output, and continues the task on the next allowed provider when
the current one nears or hits its usage limit or keeps failing. Every continuation is built
from saved state, so you never re-explain the task. Details: maintainer/design/relay-plan.md.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PKG))

from runner import accounts as ac  # noqa: E402
from runner import army as am  # noqa: E402
from runner import council as cn  # noqa: E402
from runner import drivers as dv  # noqa: E402
from runner.console import ConsoleUI  # noqa: E402
from runner import effort as ef  # noqa: E402
from runner import projectdir  # noqa: E402
from runner.brain import Brain  # noqa: E402
from runner.relay import Policy, Relay  # noqa: E402
from runner.state import render  # noqa: E402


def load_config() -> dict:
    path = Path(os.environ.get("HELM_LOCAL_CONFIG") or PKG / "config" / "local.json")
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8")).get("relay", {}) or {}
    return {}


def project_profile(project: Path) -> str:
    rec = projectdir.rules_dir(project) / "installed.json"
    if rec.exists():
        try:
            return json.loads(rec.read_text(encoding="utf-8")).get("profile", "standard")
        except json.JSONDecodeError:
            pass
    return "standard"


def build_drivers(names: list[str], cfg: dict, fake: str | None) -> dict:
    if fake:
        return {n: dv.FakeDriver(n, str(Path(fake).resolve())) for n in names}
    out = {}
    for n in names:
        try:
            out[n] = dv.make_driver(n, cfg)
        except ValueError as e:  # e.g. an account removed since the run started: unavailable, not a crash
            out[n] = dv.MissingDriver(n, str(e))
    return out


def shared_limits(args):
    """Limits shared across runs on this machine; fake runs (tests) must never touch the real file."""
    fake = getattr(args, "fake_scenario", None) or getattr(args, "fake_scenarios", None)
    return None if fake else ac.SharedLimits()


def run_dir(project: Path, run_id: str) -> Path | None:
    """A run's folder. Runs started before 1.3.0 lived in .agents/runs; they are copied over once."""
    new = project / ".ai-work" / "runs" / run_id
    if new.exists():
        return new
    old = project / ".agents" / "runs" / run_id
    if old.exists():
        import shutil
        new.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(old, new)
        print(f"note: copied run {run_id} from the old location {old} to {new} (the old copy is left in place)")
        return new
    return None


def make_ui():
    """The console, or the web app's bridge (runner/bridge.py) when the app started this run."""
    from runner import bridge
    return bridge.from_env() or ConsoleUI()


def consent(project: Path, providers: list[str], ui: ConsoleUI, assume_yes: bool) -> bool:
    """First run per project: confirm that project files may go to each listed provider."""
    path = project / ".ai-work" / "relay-consent.json"
    known = set(json.loads(path.read_text(encoding="utf-8")).get("providers", [])) if path.exists() else set()
    missing = [p for p in providers if p not in known]
    if not missing:
        return True
    if not assume_yes:
        ans = ui.ask(f"This run may send project files and task state to: {', '.join(missing)}. Allow for this project? (yes/no)")
        if not ans or not ans.lower().startswith("y"):
            return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"providers": sorted(known | set(missing))}, indent=2), encoding="utf-8")
    return True


def cmd_probe(args, cfg) -> int:
    for name in ("codex", "claude"):
        print(name, json.dumps(dv.make_driver(name, cfg).probe()))
    return 0


def _claude_cmd(cfg) -> list[str]:
    exe = cfg.get("executables", {}).get("claude") or "claude"
    import shutil
    return [shutil.which(exe) or exe]


def _print_status(name: str, acc: dict, st: dict) -> None:
    where = acc.get("config_dir") or (f"Claude Code's normal profile ({st['config_dir']})" if st.get("config_dir")
                                      else "Claude Code's normal profile")
    if acc["type"] == "codex":
        print(f"  {name:<14} codex   (Codex's normal sign-in; check with `codex login status`)")
        return
    state = ("signed in" if st.get("ok") else "signed in, NOT verified") if st.get("signed_in") else "NOT signed in"
    who = f" as {st['email_masked']}" if st.get("email_masked") else ""
    plan = f" · {st['subscription']}" if st.get("subscription") else ""
    print(f"  {name:<14} claude  {state}{who}{plan} · {where}" + (f" · {acc['note']}" if acc.get("note") else ""))
    for k in ("error", "warning"):
        if st.get(k):
            print(f"  {'':<14} ! {st[k]}")


def cmd_accounts(args, cfg) -> int:
    claude = _claude_cmd(cfg)
    try:
        if args.action == "list":
            accs = ac.all_accounts()
            statuses = {n: ac.claude_status(a, claude) for n, a in accs.items() if a["type"] == "claude"}
            print("Accounts (use the names in --providers, in the order you prefer):")
            for n, a in accs.items():
                _print_status(n, a, statuses.get(n, {}))
            default_dir = statuses.get("claude", {}).get("config_dir")
            for n, a in accs.items():
                if default_dir and a.get("config_dir") and ac._same_path(default_dir, a["config_dir"]):
                    print(f"! CLAUDE_CONFIG_DIR is set in this shell to {n}'s folder, so `claude` here *is* {n}. "
                          "Unset it to use your normal sign-in.")
            for n, st in statuses.items():
                if accs[n].get("config_dir") and st.get("signed_in") and not st.get("email"):
                    print(f"  (couldn't read which email {n} is signed in as; check it's a different account with "
                          f"`claude auth status --text` and CLAUDE_CONFIG_DIR set to its folder)")
            for first, second in ac.duplicates(statuses):
                print(f"! {second} is signed in to the same account as {first}. Run `accounts login {second}` "
                      "and sign in with the other account.")
            return 0
        if args.action in ("add", "login", "test", "remove") and not multi_account(cfg):
            print(f"Not available: {PARKED_ACCOUNTS}")
            return 2
        if args.action == "add":
            acc = ac.add(args.kind, args.name, args.note or "")
            print(f"Added {acc['name']} (profile folder {acc['config_dir']}). Opening Claude Code's sign-in: "
                  "sign in with the account you want as this one.")
            return _login(acc, claude, args.email)
        if args.action == "login":
            acc = ac.get(args.name)
            if acc["type"] != "claude":
                print("Codex uses its normal sign-in: run `codex login`.")
                return 1
            return _login(acc, claude, args.email)
        if args.action == "test":
            acc = ac.get(args.name)
            st = ac.claude_status(acc, claude) if acc["type"] == "claude" else {}
            _print_status(args.name, acc, st)
            return 0 if st.get("ok") else 1
        if args.action == "remove":
            acc = ac.remove(args.name)
            print(f"Removed {acc['name']} from the runner. Its Claude Code profile is still in {acc['config_dir']}. "
                  "To sign it out, run `claude auth logout` in a new terminal with CLAUDE_CONFIG_DIR set to that "
                  "folder, close that terminal, then delete the folder yourself.")
            return 0
    except ac.AccountError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 2


def _login(acc: dict, claude: list[str], email: str | None) -> int:
    import subprocess
    cmd, env = ac.claude_login_cmd(acc, claude, email)
    try:
        subprocess.run(cmd, env=env)  # interactive: Claude Code's own sign-in, in this terminal and the browser
    except OSError as e:
        print(f"error: can't start Claude Code: {e}", file=sys.stderr)
        return 1
    st = ac.claude_status(acc, claude)
    _print_status(acc["name"], acc, st)
    others = {n: ac.claude_status(a, claude) for n, a in ac.all_accounts().items()
              if a["type"] == "claude" and n != acc["name"]}
    for n, o in others.items():
        if st.get("email") and (o.get("email") or "").lower() == st["email"].lower() and o.get("signed_in"):
            print(f"! {acc['name']} is the same account as {n}. Run `accounts login {acc['name']}` and sign in "
                  "with the other account.")
            return 1
    if not st.get("ok"):
        print(f"Not ready yet. Fix the problem above, then run `accounts login {acc['name']}`.")
        return 1
    print(f"Ready. Use it with --providers, for example: --providers claude,{acc['name']},codex")
    return 0


def make_relay(args, cfg, task: str | None, run_id: str | None = None, task_id: str | None = None,
               resuming: bool = False, kinds: list | None = None) -> tuple[Relay, ConsoleUI] | None:
    project = Path(args.project).expanduser().resolve()
    if not project.is_dir():
        print(f"error: {project} is not a folder", file=sys.stderr)
        return None
    providers = _providers(args, cfg, resuming=resuming)
    if providers is None:
        return None
    profile = project_profile(project)
    policy = Policy.from_config(cfg.get("policy", {}), providers=providers,
                                urgent=getattr(args, "urgent", None) or None,
                                approve_switches=True if profile == "strict" else None)
    ui = make_ui()
    if not consent(project, providers, ui, getattr(args, "yes", False)):
        print("Not started: provider consent declined.")
        return None
    level = getattr(args, "effort", None)
    relay = Relay(project, task or "", build_drivers(providers, cfg, getattr(args, "fake_scenario", None)), policy, ui,
                  shared_limits=shared_limits(args),
                  effort={**ef.parse_level(level), "source": "user"} if level else None,  # your choice: never auto-raised
                  effort_profiles=ef.profiles(cfg),
                  run_id=run_id, task_id=task_id, check_cmd=getattr(args, "check", None), profile=profile,
                  kinds=kinds,  # the kinds of agent this session's job needs (W-38); None: every kind
                  preapproved_route=getattr(args, "preapprove_route", False))
    ui.board_path = str(relay.paths.board)
    return relay, ui


def cmd_run(args, cfg) -> int:
    made = make_relay(args, cfg, args.task)
    if not made:
        return 2
    relay, ui = made
    ui.notify(f"Run {relay.run['run_id']} · profile {relay.run['profile']} · providers {', '.join(relay.policy.providers)}")
    ui.notify("Keys while running: b = status board, s = switch provider now, q = stop (resume later).")
    status = relay.start()
    ui.notify(f"Run {relay.run['run_id']} ended: {status}. Board: {relay.paths.board}")
    if status == "blocked":
        ui.notify(f"Reason: {relay.run.get('block_reason')}")
    return 0 if status in ("done", "done-unverified") else 1


def cmd_resume(args, cfg) -> int:
    folder = run_dir(Path(args.project).expanduser().resolve(), args.run)
    run_json = folder / "run.json" if folder else None
    if not run_json or not run_json.exists():
        print(f"error: no run {args.run} in {args.project}", file=sys.stderr)
        return 2
    saved = json.loads(run_json.read_text(encoding="utf-8"))
    args.providers = ",".join(saved["providers"])
    args.check = saved.get("check_cmd")
    made = make_relay(args, cfg, saved["task"], run_id=saved["run_id"], resuming=True)
    if not made:
        return 2
    relay, ui = made
    if relay.run["status"] in ("done", "done-unverified"):
        ui.notify("That run is already finished.")
        return 0
    if relay.run["status"] != "new":
        relay.run["status"] = "resumed"
    if getattr(args, "urgent", False):
        relay.policy.urgent = relay.run["urgent"] = True
    relay.log.add("resumed")
    status = relay.start()
    ui.notify(f"Run {relay.run['run_id']} ended: {status}.")
    return 0 if status in ("done", "done-unverified") else 1


def cmd_status(args, _cfg) -> int:
    project = Path(args.project).expanduser().resolve()
    runs = project / ".ai-work" / "runs"
    if args.run:
        target = run_dir(project, args.run) or runs / args.run
    else:
        folders = [p for p in runs.iterdir() if p.is_dir()] if runs.exists() else []
        if not folders:
            print("No relay or army runs in this project.")
            return 0
        target = max(folders, key=lambda p: p.stat().st_mtime)
    board = target / "board.md"
    print(board.read_text(encoding="utf-8") if board.exists() else f"No board for {target.name}")
    return 0


# ------------------------------------------------------------ one provider (owner decision 2026-11-09, V1-25)
# Until one instance works perfectly, a run uses exactly one provider: the client that started it. Handover
# between providers (M1) and several accounts per provider (V1-16) are kept but parked as work in progress:
# `relay.single_provider: false` and `relay.multi_account: true` in config/local.json turn them back on.
PARKED_HANDOVER = ("handover between providers is parked as work in progress (V1-25): a run uses one provider. "
                   "Set relay.single_provider to false in config/local.json to try it anyway.")
PARKED_ACCOUNTS = ("several accounts per provider is parked as work in progress (V1-25). Set relay.multi_account "
                   "to true in config/local.json to try the preview.")


def single_provider(cfg) -> bool:
    return cfg.get("single_provider", True) is not False


def multi_account(cfg) -> bool:
    return cfg.get("multi_account", False) is True


def host_provider(cfg, project: Path | None = None) -> tuple[str | None, str]:
    """(provider, why): the client this was started from. Claude Code sets CLAUDECODE=1 in the commands it
    runs; Codex sets CODEX_THREAD_ID (codex-rs core/src/exec_env.rs) and CODEX_SANDBOX in sandboxed ones.
    From a plain terminal: relay.provider, then the project's only installed client."""
    if os.environ.get("CLAUDECODE"):
        return "claude", "started from Claude Code"
    if os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SANDBOX"):
        return "codex", "started from Codex"
    if cfg.get("provider") in ("claude", "codex"):
        return cfg["provider"], "relay.provider in config/local.json"
    if project is not None:
        try:
            clients = json.loads((projectdir.rules_dir(project) / "installed.json").read_text(encoding="utf-8")).get("clients", [])
        except (OSError, ValueError):
            clients = []
        if len(clients) == 1:
            return {"claude-code": "claude", "codex": "codex"}.get(clients[0]), f"the project's installed client ({clients[0]})"
    return None, ("can't tell which provider to use: run this from Claude Code or Codex, pass --providers claude "
                  "(or codex), or set relay.provider in config/local.json")


def allowed_names(cfg) -> tuple:
    """Providers and accounts a run may use: `allowed_providers` lists types (codex, claude) or account names.
    Added accounts (claude-2…) count only while several accounts are turned on."""
    allowed = set(cfg.get("allowed_providers", ["codex", "claude"]))
    return tuple(n for n, a in ac.all_accounts().items()
                 if (n in allowed or a["type"] in allowed) and (multi_account(cfg) or n in ("claude", "codex")))


def _providers(args, cfg, resuming: bool = False) -> list[str] | None:
    if single_provider(cfg):
        names = [p.strip() for p in (args.providers.split(",") if getattr(args, "providers", None) else []) if p.strip()]
        if resuming and len(names) > 1:  # a run saved with several: continue on the first that's allowed
            first = next((p for p in names if p in allowed_names(cfg)), names[0])
            print(f"note: {PARKED_HANDOVER} Continuing on {first}.", file=sys.stderr)
            names = [first]
        elif len(names) > 1:
            print(f"error: {PARKED_HANDOVER} Pass one provider, e.g. --providers {names[0]}.", file=sys.stderr)
            return None
        elif not names:
            proj = Path(args.project).expanduser().resolve() if getattr(args, "project", None) else None
            host, why = host_provider(cfg, proj)
            if not host:
                print(f"error: {why}", file=sys.stderr)
                return None
            names = [host]
    else:
        names = args.providers.split(",") if getattr(args, "providers", None) else cfg.get("providers", ["codex", "claude"])
        names = [p.strip() for p in names if p.strip()]
    allowed = allowed_names(cfg)
    problem = ac.registry_problem()
    if problem:
        print(f"warning: {problem}", file=sys.stderr)
    known = ac.all_accounts()
    if resuming:  # a saved run keeps its list; accounts removed since then just show as unavailable
        gone = [p for p in names if p not in known]
        if gone:
            print(f"note: {', '.join(gone)} no longer exist{'s' if len(gone) == 1 else ''}; the run skips "
                  f"{'it' if len(gone) == 1 else 'them'}", file=sys.stderr)
        names_to_check = [p for p in names if p in known]
    else:
        names_to_check = names
    blocked = [p for p in names_to_check if p not in allowed]
    if blocked:
        known = ", ".join(allowed)
        print(f"error: {', '.join(blocked)} isn't an allowed provider or account (allowed here: {known}; add accounts "
              "with `accounts add claude`, types in config/local.json → relay → allowed_providers)", file=sys.stderr)
        return None
    if len(set(names)) != len(names):
        print("error: a provider or account is listed twice", file=sys.stderr)
        return None
    return names


def cmd_validate_plan(args, cfg) -> int:
    try:
        plan = am.load_plan(Path(args.file))
    except am.ArmyError as e:
        print(f"INVALID: {e}")
        return 1
    errs = am.validate_plan(plan, allowed_names(cfg))
    if errs:
        print("INVALID plan:\n- " + "\n- ".join(errs))
        return 1
    print("Plan is valid.\n" + am.describe(plan))
    return 0


def _council_army(args, cfg, project: Path, providers: list[str], plan: dict | None, resume_id: str | None,
                  ui, brain, ask: str | None):
    """Run one council round as a small army. Returns (status, army), or (None, None) if it never started."""
    profile = project_profile(project)
    drivers_for, policy_for = _army_factories(args, cfg, providers, profile)
    try:
        army = am.Army(project, plan, ui, drivers_for, policy_for, army_id=resume_id, profile=profile,
                       preapproved_route=args.preapprove_route, providers=allowed_names(cfg),
                       shared_limits=shared_limits(args), brain=brain, effort_profiles=ef.profiles(cfg))
    except am.ArmyError as e:
        print(f"error: {e}", file=sys.stderr)
        return None, None
    used = sorted({p for c in army.plan["cells"] for p in (c.get("providers") or providers)})
    if ask and not args.yes:
        ans = ui.ask(ask)
        if not ans or not ans.lower().startswith("y"):
            print("Not started.")
            return None, None
    if not consent(project, used, ui, args.yes):
        print("Not started: provider consent declined.")
        return None, None
    _wire_army(army, brain, project, used, providers, ui, drivers_for, cfg)
    ui.notify(f"Planning council {army.army_id}. Keys: b = board, c = talk to a council member, "
              "n = questions for you, q = stop.")
    return army.start(), army


def run_council(args, cfg, project: Path, providers: list[str], plan_id: str, goal: str,
                resume_id: str | None, resume_round: int = 1, roles: dict | None = None,
                label: str = "Planning council") -> str | None:
    """The planning council (maintainer/design/planning-council.md): three read-only planners in parallel worktrees, and
    with `--council-rounds 2` a second round in which each replies to the others. Returns the adjudicator's
    extra brief, or None when planning can't go on yet (the reason is shown)."""
    ui = make_ui()
    brain = Brain({}, [], project / ".ai-work" / "brain", shared_limits=shared_limits(args))
    rounds = 2 if resume_round == 2 else args.council_rounds
    roles = roles or cn.ROLES

    def hint(army_id: str) -> str:
        extra = " --council-rounds 2" if rounds == 2 and resume_round == 1 else ""
        return (f"Continue with:\n  python \"{PKG / 'scripts' / 'orchestrate.py'}\" plan --project \"{project}\" "
                f"--resume-council {army_id}{extra}")

    def stopped(status: str, army) -> bool:
        if status == "blocked" and army is not None and army.rec.get("block_kind") == "auth":
            ui.notify(f"The council stopped: {army.rec.get('block_reason')}")  # W-32: nothing works until sign-in
            return True
        if status in ("not-started", "paused"):
            ui.notify(f"The council {'did not start' if status == 'not-started' else 'stopped'}. " +
                      (hint(army.army_id) if status == "paused" else
                       "Plan without --council instead, or fix the problem above."))
            return True
        return False

    if resume_round == 1:
        n = len(roles)
        ask = (f"{label}: {n} read-only planners ({', '.join(roles)}) work at once, each in its own "
               f"worktree at effort {args.council_effort}"
               + (", then each reads the others' proposals and replies" if rounds == 2 else "")
               + f", then one session merges them into the plan. That's about {n * rounds + 1} sessions instead "
               "of 1. Go? (yes/no)")
        plan = None if resume_id else cn.council_plan(goal, plan_id, providers, args.council_effort, roles)
        status, army = _council_army(args, cfg, project, providers, plan, resume_id, ui, brain,
                                     None if resume_id else ask)
        if status is None or stopped(status, army):
            return None
    found, missing = cn.proposals(project, plan_id, roles)
    if not found:
        ui.notify("No council member wrote a proposal. " + (hint(army.army_id) if resume_round == 1 else ""))
        return None
    if missing:
        ui.notify(f"Going on without {', '.join(missing)}: the merging session covers that perspective itself.")
    replied = None
    if rounds == 2:
        if len(found) < 2:
            ui.notify("Only one proposal: there's nothing to reply to, so round two is skipped.")
        else:
            ui.notify(f"Round two: {', '.join(found)} read each other's proposals and reply.")
            rplan = None if resume_round == 2 else cn.reply_plan(goal, plan_id, providers, found, args.council_effort, roles)
            status, army = _council_army(args, cfg, project, providers, rplan,
                                         resume_id if resume_round == 2 else None, ui, brain, None)
            if status is None or stopped(status, army):
                return None
            replied, silent = cn.replies(project, plan_id, found)
            if silent:
                ui.notify(f"No reply from {', '.join(silent)}: merging with the replies there are.")
    ui.notify(f"Council done: {', '.join(found)}"
              + (f" (replies: {', '.join(replied)})" if replied else "") + ". Merging into one plan.")
    return cn.section(plan_id, found, missing, replied, roles)


def _council_resume_info(project: Path, army_id: str) -> tuple[str, str, int] | None:
    """(plan_id, goal, round) of a council run, from its record."""
    path = project / ".ai-work" / "runs" / army_id / "army.json"
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))["plan"]
        owned = plan["cells"][0]["owns"][0]  # tasks/<plan_id>-council/<role>.md, or a one-shot run's council/
        parts = owned.split("/")
        if len(parts) == 4 and parts[0] == "tasks" and parts[2] == "council":
            folder_name = parts[1] + "-council"  # tasks/<oneshot-id>/council/<role>.md (W-44)
        else:
            folder_name = parts[1]
        if not owned.startswith("tasks/") or not folder_name.endswith("-council"):
            return None
        rnd = 2 if plan["cells"][0]["id"].endswith(cn.REPLY_SUFFIX) else 1
        return folder_name[:-len("-council")], plan["goal"], rnd
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None


def _planner_session(args, cfg, providers: list[str], plan_id: str, goal: str, extra: str = "",
                     plan_rel: str | None = None, plan_md: str | None = None):
    """One planner session that writes the run plan (tasks/<plan_id>-run-plan.json, or the one-shot run's
    `plan_rel`), checked by validate-plan. Returns (status, plan path relative to the project, relay, ui), or None
    if it couldn't start."""
    plan_rel = plan_rel or f"tasks/{plan_id}-run-plan.json"
    plan_md = plan_md or plan_rel[:-5] + ".md"
    check = f'"{sys.executable}" "{PKG / "scripts" / "orchestrate.py"}" validate-plan "{plan_rel}"'
    task = render("plan-brief.md", {"goal": goal, "plan_path": plan_rel, "plan_md": plan_md,
                                    "providers": json.dumps(providers), "check_cmd": check, "council": extra,
                                    "effort_rule": ef.rule((cfg.get("policy") or {}).get("cost_efficient"))})
    args.check = check
    made = make_relay(args, cfg, task, task_id=f"plan-{plan_id}", kinds=["explorer"])  # planning reads; it builds nothing
    if not made:
        return None
    relay, ui = made
    ui.notify(f"Planning run {relay.run['run_id']} · providers {', '.join(relay.policy.providers)}. Keys: b, s, q.")
    return relay.start(), plan_rel, relay, ui


def cmd_plan(args, cfg) -> int:
    """One planner session, run through the relay so it fails over like any task. With --council, three
    perspective planners run first, and that session merges their proposals."""
    providers = _providers(args, cfg)
    if providers is None:
        return 2
    from datetime import datetime
    project = Path(args.project).expanduser().resolve()
    if not project.is_dir():
        print(f"error: {project} is not a folder", file=sys.stderr)
        return 2
    goal, plan_id = args.goal, args.plan_id or datetime.now().strftime("%Y%m%d-%H%M%S")
    if args.resume_council:
        info = _council_resume_info(project, args.resume_council)
        if not info:
            print(f"error: {args.resume_council} isn't a planning council run in {project}", file=sys.stderr)
            return 2
        plan_id, goal, resume_round = info
    elif not goal:
        print("error: say what to plan (the goal), or give --resume-council ARMY_ID", file=sys.stderr)
        return 2
    council = ""
    if args.council or args.resume_council:
        council = run_council(args, cfg, project, providers, plan_id, goal, args.resume_council,
                              resume_round if args.resume_council else 1)
        if council is None:
            return 1
    made = _planner_session(args, cfg, providers, plan_id, goal, council)
    if not made:
        return 2
    status, plan_rel, relay, ui = made
    if status in ("done", "done-unverified") and (relay.project / plan_rel).exists():
        plan = am.load_plan(relay.project / plan_rel)
        ui.notify("Plan ready:\n" + am.describe(plan))
        ui.notify(f"Review it, then start it with:\n  python \"{PKG / 'scripts' / 'orchestrate.py'}\" army "
                  f"--project \"{relay.project}\" --plan \"{plan_rel}\"")
        return 0
    ui.notify(f"Planning ended: {status}. Continue with `resume --project <project> --run {relay.run['run_id']}`.")
    return 1


def _army_factories(args, cfg, default: list[str], profile: str):
    """(drivers_for(cell_id, provider), policy_for(cell_providers)) for an army run."""
    strict = profile == "strict"
    fake_dir = getattr(args, "fake_scenarios", None)

    def drivers_for(cell_id: str, provider: str):
        if fake_dir:
            return dv.FakeDriver(provider, str(Path(fake_dir).resolve() / f"{cell_id}.json"))
        try:
            return dv.make_driver(provider, cfg)
        except ValueError as e:  # removed since the plan was made: the cell sees it as unavailable
            return dv.MissingDriver(provider, str(e))

    def policy_for(cell_providers):
        if single_provider(cfg):  # also for a resumed run planned with several
            cell_providers = default
        return Policy.from_config(cfg.get("policy", {}), providers=list(cell_providers or default),
                                  approve_switches=True if strict else None)
    return drivers_for, policy_for


def _wire_army(army, brain, project: Path, used: list[str], default: list[str], ui, drivers_for, cfg) -> None:
    """After consent: remember it, give the brain the consented providers, and set up the console."""
    army.consented = set(used)
    army.record_consent = lambda p: consent(project, [p], ui, True)  # the user already said yes in the console
    # The brain only talks to providers this run already has consent for, preferring the default order.
    brain.order = [p for p in default if p in used] + [p for p in used if p not in default]
    brain.drivers = {p: drivers_for("brain", p) for p in brain.order}
    profiles = ef.profiles(cfg)
    for d in brain.drivers.values():  # summaries and plan checks are small jobs: the low level is enough
        d.attempt_settings = ef.settings_for(getattr(d, "kind", "claude"), "low", profiles)
    ui.board_path = str(army.board_path)
    ui.interrupt_stops = True


def _one_provider_plan(plan: dict, provider: str) -> tuple[dict, str | None]:
    """Single-provider mode: every cell runs on `provider`. A cell pinned to another provider is refused."""
    for c in plan.get("cells", []):
        pin = (c.get("agent") or {}).get("provider")
        if pin and pin != provider:
            return plan, f"cell '{c.get('id')}' is pinned to {pin}, but this run uses {provider} only ({PARKED_HANDOVER})"
        if c.get("providers") and list(c["providers"]) != [provider]:
            c["providers"] = [provider]
    return plan, None


def cmd_army(args, cfg) -> int:
    project = Path(args.project).expanduser().resolve()
    if not project.is_dir():
        print(f"error: {project} is not a folder", file=sys.stderr)
        return 2
    allowed = allowed_names(cfg)
    default = _providers(args, cfg)
    if default is None:
        return 2
    ui = make_ui()
    plan = None
    if not args.resume:
        if not args.plan:
            print("error: give --plan FILE (or --resume ARMY_ID)", file=sys.stderr)
            return 2
        plan_path = Path(args.plan)
        plan_path = plan_path if plan_path.is_absolute() else (project / plan_path if (project / plan_path).exists() else plan_path)
        try:
            plan = am.load_plan(plan_path)
        except am.ArmyError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        if single_provider(cfg):
            plan, problem = _one_provider_plan(plan, default[0])
            if problem:
                print(f"error: {problem}", file=sys.stderr)
                return 2
        errs = am.validate_plan(plan, allowed)
        if errs:
            print("The plan is not valid:\n- " + "\n- ".join(errs), file=sys.stderr)
            return 2
    return _army_session(args, cfg, project, plan, allowed, default, args.resume)[0]


def _army_session(args, cfg, project: Path, plan: dict | None, allowed: tuple, default: list[str],
                  resume_id: str | None, auto_answer: str | None = None, ask_go: bool = True):
    """Run (or resume) an army on a validated plan. Returns (exit code, status or None, army or None)."""
    ui = make_ui()
    profile = project_profile(project)
    drivers_for, policy_for = _army_factories(args, cfg, default, profile)
    limits = shared_limits(args)
    # The super orchestrator's brain (summaries and plan checks in the cell console) uses the run's default
    # providers in order; a fake run uses <fake dir>/brain.json.
    brain = Brain({}, [], project / ".ai-work" / "brain", shared_limits=limits)  # providers set after consent
    try:
        army = am.Army(project, plan, ui, drivers_for, policy_for, army_id=resume_id, profile=profile,
                       keep_worktrees=getattr(args, "keep_worktrees", False), preapproved_route=args.preapprove_route,
                       providers=allowed, shared_limits=limits, brain=brain, effort_profiles=ef.profiles(cfg))
    except am.ArmyError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2, None, None
    army.auto_answer = auto_answer
    used = sorted({p for c in army.plan["cells"]
                   for p in ([c["agent"]["provider"]] if c.get("agent") else (c.get("providers") or default))})
    if single_provider(cfg):
        used = list(default)  # every cell runs on the run's one provider (V1-25)
    known = ac.all_accounts()
    blocked = [p for p in used if p not in allowed and (p in known or not resume_id)]
    if blocked:
        print(f"error: the plan uses {', '.join(blocked)}, not in allowed_providers {list(allowed)}", file=sys.stderr)
        return 2, None, None
    print(am.describe(army.plan))
    if ask_go and not args.yes:
        ans = ui.ask(f"Start army run {army.army_id}: up to {army.plan.get('max_parallel', 3)} agent sessions at once, "
                     "each in its own worktree; merged files land in your project folder (not committed). "
                     "Go? (yes/no)")
        if not ans or not ans.lower().startswith("y"):
            print("Not started.")
            return 1, None, army
    if not consent(project, used, ui, args.yes):
        print("Not started: provider consent declined.")
        return 1, None, army
    _wire_army(army, brain, project, used, default, ui, drivers_for, cfg)
    ui.notify(f"Army run {army.army_id} · profile {profile}. Keys: b = board, c = talk to a cell, n = questions for you, q = stop all cells.")
    status = army.start()
    ui.notify(f"Army run {army.army_id} ended: {status}. Board: {army.board_path}")
    return (0 if status in ("done", "done-unverified") else 1), status, army


def _commit_all(project: Path, message: str) -> None:
    """A one-shot new app's setup commits (army mode builds from the last commit). Falls back to a local
    identity when git has none configured, as the first commit does (runner/oneshot.py)."""
    import subprocess as sp
    sp.run(["git", "add", "-A"], cwd=project, capture_output=True)
    r = sp.run(["git", "commit", "-q", "-m", message], cwd=project, capture_output=True, text=True)
    if r.returncode != 0 and "nothing to commit" not in (r.stdout + r.stderr):
        sp.run(["git", "-c", "user.name=Helm one-shot", "-c", "user.email=oneshot@localhost", "commit", "-q",
                "-m", message], cwd=project, capture_output=True)


def cmd_app(args, cfg) -> int:
    """The local web app (maintainer/design/web-app.md): http://127.0.0.1:<port>, this PC only, with a session key."""
    from runner.webapp import server
    server.serve(port=args.port, open_browser=not args.no_browser)
    return 0


def cmd_oneshot(args, cfg) -> int:
    """One-shot mode (maintainer/design/one-shot-mode.md): a whole app or task from one line. Think (a thinking team of
    cells), decide (spec + plan), checkpoint (per autonomy mode), build (army), finish (check, review, fix,
    report). Progress is saved after each phase; --resume continues."""
    import copy
    import subprocess as sp
    from runner import oneshot as osm
    try:
        autonomy = osm.autonomy_of(args.autonomy, cfg)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.resume:
        if not args.project:
            print("error: give --project with --resume", file=sys.stderr)
            return 2
        project = Path(args.project).expanduser().resolve()
        state = osm.load(project, args.resume)
        if not state:
            print(f"error: {args.resume} isn't a one-shot run in {project}", file=sys.stderr)
            return 2
        if args.autonomy:
            state["autonomy"] = autonomy  # you may change the mode when you resume
        if osm.finished(state) and osm.open_requests(project, state):
            state["phase"] = "finish"  # follow-up work the user added after the end: one more finishing pass (W-29)
        elif state.get("phase") == "done" and args.release:
            state.update(phase="release", release=None)  # asked for a release after the end (W-44)
    else:
        if bool(args.new) == bool(args.project) or not args.line:
            print("error: give the one-line request, and either --new FOLDER (a new app) or --project P (a task in an "
                  "existing project)", file=sys.stderr)
            return 2
        project = Path(args.new or args.project).expanduser().resolve()
        state = {"id": args.id or osm.new_id(), "line": args.line, "autonomy": autonomy, "phase": "think",
                 "target": "new" if args.new else "existing", "notes": [], "layout": osm.LAYOUT}
    args.project = str(project)
    providers = _providers(args, cfg)
    if providers is None:
        return 2
    ui = make_ui()
    files = osm.files(project, state)
    rerun = (f"python \"{PKG / 'scripts' / 'orchestrate.py'}\" oneshot --project \"{project}\" --resume {state['id']}")

    if not args.resume:
        if state["target"] == "new":
            try:
                state["notes"] += osm.create_new_app(project, args.line)
            except ValueError as e:
                print(f"error: {e}", file=sys.stderr)
                return 2
            if not args.no_install:
                client = "claude-code" if ac.get(providers[0])["type"] == "claude" else "codex"
                r = sp.run([sys.executable, str(PKG / "scripts" / "install.py"), "--project", str(project),
                            "--client", client], capture_output=True, text=True)
                if r.returncode != 0:
                    print(f"error: installing Helm into the new app failed:\n{r.stdout[-800:]}{r.stderr[-800:]}",
                          file=sys.stderr)
                    return 2
                _commit_all(project, "Install Helm")
            state["target_text"] = "It's a new app in an empty folder (only README.md and the Helm files exist): build it from scratch."
        else:
            try:
                am.require_repo(project)
            except am.ArmyError as e:
                print(f"error: {e}", file=sys.stderr)
                return 2
            state["target_text"] = (f"It's a task in the existing project at {project}: read the project first, and "
                                    "fit the work into its structure, style and tests.")
        osm.save(project, state)
        if not args.yes:
            ans = ui.ask(f"One-shot run {state['id']} ({state['autonomy']}): a thinking team of {len(osm.ROLES)} sessions, "
                         "one planning session, the plan's cells, and one finishing session, all on "
                         f"{providers[0]}. Go? (yes/no)")
            if not ans or not ans.lower().startswith("y"):
                print(f"Not started. Start it later with:\n  {rerun}")
                return 1
    if not consent(project, providers, ui, args.yes):
        print("Not started: provider consent declined.")
        return 1
    inner = copy.copy(args)
    inner.yes = True  # asked once above (and consent is recorded): no more prompts per step
    inner.council_rounds, inner.council_effort = 1, args.think_effort
    ui.notify(f"One-shot {state['id']} · {state['autonomy']} · {providers[0]} · phase {state['phase']}")

    def stop(why: str) -> int:
        osm.save(project, state)
        ui.notify(f"{why}\nContinue with:\n  {rerun}")
        return 1

    if state["phase"] == "think":
        text = run_council(inner, cfg, project, providers, files["plan_id"], state["line"], None,
                           roles=osm.ROLES, label="One-shot thinking team")
        if text is None:
            return stop("The thinking team didn't finish (the reason is just above).")
        state.update(think_text=text, phase="decide")
        osm.save(project, state)

    plan = None
    while state["phase"] in ("decide", "checkpoint"):
        if state["phase"] == "decide":
            decisions = {"checkpoint": "the few choices the user may want to change; they approve the spec once, before the build.",
                         "autonomous": "none: decide everything yourself, and list it under Assumptions.",
                         "big-decisions": "the choices that are consequential or hard to undo; cells will ask the user about "
                                          "them during the build."}[state["autonomy"]]
            asked = osm.open_requests(project, state, "requests_planned")
            from runner import skillref  # the process lives in the skills (W-44); this brief adds the run's terms
            extra = state["think_text"] + "\n" + render("oneshot-plan.md", {
                "line": state["line"], "target": state["target_text"], "spec_path": files["spec"], "decisions": decisions,
                "design_path": files["design"], "plan_md": files["plan_md"], "plan_path": files["plan"],
                "skills": skillref.line(project, ["refine", "design", "plan"])})
            extra += osm.requests_text(asked, "**The user added these requests during the run.** Each one is part of "
                                              "the request: put it in the spec and the plan.")
            made = _planner_session(inner, cfg, providers, files["plan_id"], state["line"], extra,
                                    plan_rel=files["plan"], plan_md=files["plan_md"])
            if not made:
                return stop("The planning session couldn't start.")
            status, plan_rel, relay, _ = made
            state["plan_run"] = relay.run["run_id"]
            if status not in ("done", "done-unverified") or not (project / plan_rel).exists():
                return stop(f"Planning ended: {status}.")
            if not (project / files["spec"]).exists():
                state["notes"].append(f"the planner wrote no spec at {files['spec']}")
            state["requests_planned"] = list(state.get("requests_planned") or []) + [r["id"] for r in asked]
            state["phase"] = "checkpoint"
            osm.save(project, state)

        plan = am.load_plan(project / files["plan"])
        if state["phase"] == "checkpoint":
            if state["autonomy"] == "checkpoint" and not args.approve:
                ui.notify(f"Spec: {project / files['spec']}\nPlan:\n{am.describe(plan)}")
                ans = ui.ask("Build it? yes = build now · replan = plan again, with the requests you added since · "
                             "anything else = stop here. To change it by hand, edit the spec or the plan file, then "
                             f"run: {rerun} --approve")
                if ans and ans.strip().lower().startswith("replan"):
                    state["phase"] = "decide"
                    osm.save(project, state)
                    ui.notify("Planning again, with your requests.")
                    continue
                if not ans or not ans.lower().startswith("y"):
                    return stop("Waiting for your approval of the spec and plan.")
            state["phase"] = "build"
            osm.save(project, state)

    if plan is None:
        plan = am.load_plan(project / files["plan"])
    if state["phase"] == "build":
        if single_provider(cfg):
            plan, problem = _one_provider_plan(plan, providers[0])
            if problem:
                return stop(f"Can't build: {problem}")
        auto = osm.AUTO_ANSWER if state["autonomy"] in ("checkpoint", "autonomous") else None
        os.environ["HELM_SKIP_FILE"] = str(osm.skipped_path(project, state["id"]))  # cells the user skipped
        code, status, army = _army_session(inner, cfg, project, None if state.get("build_army") else plan,
                                           allowed_names(cfg), providers, state.get("build_army"), auto_answer=auto,
                                           ask_go=False)
        if army is not None:
            state["build_army"] = army.army_id
        if status in (None, "paused", "not-started"):
            return stop(f"The build stopped ({status or 'did not start'}).")
        if status == "blocked" and army is not None and army.rec.get("block_kind") == "auth":
            return stop(f"The build stopped: {army.rec.get('block_reason')}")  # a finish would fail the same way
        state.update(build_status=status, phase="finish")  # partial or blocked: the finishing session fixes it
        osm.save(project, state)

    if state["phase"] == "finish":
        inner.check = plan.get("check") or None
        unbuilt = osm.unbuilt_cells(project, state, plan)  # a partial or blocked build: the finish builds the rest
        state["finish_took"] = [c["id"] for c in unbuilt]
        rec = osm.build_record(project, state) or {}
        note = osm.build_note(files["plan"], state.get("build_status"), rec.get("block_reason"), unbuilt,
                              osm.skipped_cells(project, state))
        from runner import skillref
        task = render("oneshot-finish.md", {"oneshot_id": state["id"], "line": state["line"], "spec_path": files["spec"],
                                            "plan_path": files["plan"], "report_path": files["report"],
                                            "plan_md": files["plan_md"], "review_path": files["review"],
                                            "skills": skillref.line(project, ["review", "document"]),
                                            "check": inner.check or "the tests the spec names", "build_note": note})
        late = osm.open_requests(project, state, "requests_finish")
        late = [r for r in late if r["id"] not in (state.get("requests_planned") or [])]
        task += osm.requests_text(late, "**The user added these requests after the plan was made.** Do them too "
                                        "(they are part of the request), or say in the report why not:")
        state["requests_finish"] = list(state.get("requests_finish") or []) + [r["id"] for r in late]
        made = make_relay(inner, cfg, task, task_id=f"{state['id']}-finish")
        if not made:
            return stop("The finishing session couldn't start.")
        relay, rui = made
        status = relay.start()
        state["finish_run"] = relay.run["run_id"]
        if status not in ("done", "done-unverified") or not (project / files["report"]).exists():
            return stop(f"Finishing ended: {status}" + ("" if (project / files["report"]).exists() else ", with no report") + ".")
        state["phase"] = "release"
        osm.save(project, state)

    if state["phase"] == "release":  # the last question (W-44): ship it, write deploy instructions, both, or no
        choice = args.release or state.get("release")
        if not choice:
            choice = osm.release_choice(ui.ask(osm.RELEASE_QUESTION.format(report=files["report"])))
        state["release"] = choice
        osm.save(project, state)
        if choice != "none":
            from runner import skillref
            wanted = {"ship": "a prepared release", "deploy": "deploy instructions",
                      "both": "a prepared release and deploy instructions"}[choice]
            task = render("oneshot-release.md", {
                "oneshot_id": state["id"], "wanted": wanted, "report_path": files["report"],
                "release_path": files["release"],
                "skills": skillref.line(project, ["ship", "deploy"] if choice == "both" else [choice])})
            made = make_relay(inner, cfg, task, task_id=f"{state['id']}-release")
            if not made:
                return stop("The release session couldn't start.")
            relay, _ = made
            status = relay.start()
            state["release_run"] = relay.run["run_id"]
            if status not in ("done", "done-unverified"):
                return stop(f"The release step ended: {status}.")
        else:
            state["notes"].append(f"no release step; ask for one later with: {rerun} --release ship|deploy|both")
        state["phase"] = "done"
        osm.save(project, state)

    ui.notify(f"One-shot {state['id']} done ({state['autonomy']}).\n  Report: {project / files['report']}\n"
              f"  Spec and assumptions: {project / files['spec']}\n  Project: {project}"
              + (f"\n  Release notes: {project / files['release']}" if state.get("release") in ("ship", "both") else "")
              + ("".join(f"\n  Note: {n}" for n in state.get("notes", []))))
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # never crash on agent text the console encoding can't show
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    cfg = load_config()
    ap = argparse.ArgumentParser(description="Helm runner (relay and army modes)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probe", help="check which provider CLIs are installed")
    r = sub.add_parser("run", help="start a relay run")
    r.add_argument("--project", required=True)
    r.add_argument("--providers", help="order, preferred first, e.g. codex,claude")
    r.add_argument("--check", help="command that proves the task is done, e.g. \"pytest -q\"")
    r.add_argument("--urgent", action="store_true", help="switch instead of waiting for short resets")
    r.add_argument("--preapprove-route", action="store_true", help="strict profile: pre-approve switching between the listed providers")
    r.add_argument("--yes", action="store_true", help="consent to sending project files to the listed providers")
    r.add_argument("--effort", choices=ef.LEVELS, help="capacity for this task (see maintainer/design/effort-tiers.md); "
                                                      "default: each CLI's own settings")
    r.add_argument("--fake-scenario", help=argparse.SUPPRESS)
    r.add_argument("task")
    s = sub.add_parser("resume", help="continue a paused, blocked or waiting run")
    s.add_argument("--project", required=True)
    s.add_argument("--run", required=True)
    s.add_argument("--yes", action="store_true")
    s.add_argument("--urgent", action="store_true", help="switch instead of waiting for short resets")
    s.add_argument("--fake-scenario", help=argparse.SUPPRESS)
    st = sub.add_parser("status", help="show a run's status board")
    st.add_argument("--project", required=True)
    st.add_argument("--run")
    pl = sub.add_parser("plan", help="army mode: run a planner session that writes a run plan")
    pl.add_argument("--project", required=True)
    pl.add_argument("--providers", help="providers for the planner and default for cells, e.g. codex,claude")
    pl.add_argument("--council", action="store_true",
                    help="first let three planners (decomposer, contracts, skeptic) look at the goal separately; "
                         "about 4 sessions instead of 1 (needs a git repo)")
    pl.add_argument("--council-rounds", type=int, choices=(1, 2), default=1,
                    help="2: after the proposals, each member reads the others and replies (about 3 more sessions)")
    pl.add_argument("--council-effort", choices=ef.LEVELS, default="medium",
                    help="effort level of each council planner (default medium)")
    pl.add_argument("--resume-council", metavar="ARMY_ID", help="continue a stopped planning council, then merge")
    pl.add_argument("--effort", choices=ef.LEVELS, help="effort level of the planner session that writes the plan")
    pl.add_argument("--yes", action="store_true")
    pl.add_argument("--preapprove-route", action="store_true")
    pl.add_argument("--fake-scenario", help=argparse.SUPPRESS)
    pl.add_argument("--fake-scenarios", help=argparse.SUPPRESS)
    pl.add_argument("--plan-id", help=argparse.SUPPRESS)  # tests: a known plan file name
    pl.add_argument("goal", nargs="?")
    vp = sub.add_parser("validate-plan", help="check a run plan file")
    vp.add_argument("file")
    w = sub.add_parser("app", help="open the local web app (this PC only)")
    w.add_argument("--port", type=int, default=0, help="port on 127.0.0.1 (default: any free port)")
    w.add_argument("--no-browser", action="store_true", help="don't open the browser; just print the link")
    o = sub.add_parser("oneshot", help="one-shot mode: a whole app or task from one line (see maintainer/design/one-shot-mode.md)")
    o.add_argument("--new", metavar="FOLDER", help="build a new app in this new, empty folder")
    o.add_argument("--project", help="do the task in this existing project (a git repository)")
    o.add_argument("--autonomy", choices=("checkpoint", "autonomous", "big-decisions"),
                   help="checkpoint (default): approve the spec and plan once · autonomous: never ask · "
                        "big-decisions: no checkpoint, cells ask about big choices (relay.oneshot.autonomy)")
    o.add_argument("--approve", action="store_true", help="checkpoint mode: approve the spec and plan without asking")
    o.add_argument("--resume", metavar="ONESHOT_ID", help="continue a one-shot run (with --project)")
    o.add_argument("--providers", help="the one provider to use (default: the client this was started from)")
    o.add_argument("--think-effort", choices=ef.LEVELS, default="medium", help="effort of the thinking team")
    o.add_argument("--effort", choices=ef.LEVELS, help="effort of the planning and finishing sessions")
    o.add_argument("--no-install", action="store_true", help="--new: don't install Helm into the new app")
    o.add_argument("--yes", action="store_true", help="don't ask to start, and consent to the provider")
    o.add_argument("--release", choices=("none", "ship", "deploy", "both"),
                   help="answer the last question ahead: prepare a release (nothing committed), write deploy "
                        "instructions (nothing deployed), both, or none; after the end, with --resume, run it then")
    o.add_argument("--preapprove-route", action="store_true", help=argparse.SUPPRESS)
    o.add_argument("--fake-scenario", help=argparse.SUPPRESS)
    o.add_argument("--fake-scenarios", help=argparse.SUPPRESS)
    o.add_argument("--id", help=argparse.SUPPRESS)  # tests: a known run id, so fake agents know the file names
    o.add_argument("line", nargs="?", help="the one-line request")
    a = sub.add_parser("army", help="army mode: run a plan as parallel cells in git worktrees")
    a.add_argument("--project", required=True)
    a.add_argument("--plan", help="run plan JSON (from `plan`)")
    a.add_argument("--resume", metavar="ARMY_ID", help="continue a paused or partial army run")
    a.add_argument("--providers", help="default providers for cells that don't name any")
    a.add_argument("--keep-worktrees", action="store_true", help="keep merged cells' worktrees for inspection")
    a.add_argument("--preapprove-route", action="store_true", help="strict profile: pre-approve provider switches")
    a.add_argument("--yes", action="store_true", help="skip the start prompt and consent to the listed providers")
    a.add_argument("--fake-scenarios", help=argparse.SUPPRESS)
    acs = sub.add_parser("accounts", help="add, list, test or remove Claude accounts for automatic switching")
    acsub = acs.add_subparsers(dest="action", required=True)
    acsub.add_parser("list", help="show every account and whether it's signed in")
    a1 = acsub.add_parser("add", help="add another Claude account and sign in to it")
    a1.add_argument("kind", choices=["claude", "codex"])
    a1.add_argument("--name", help="short name, e.g. claude-2 (suggested if left out)")
    a1.add_argument("--note", help="your note, e.g. 'work seat'")
    a1.add_argument("--email", help="pre-fill the sign-in email")
    a2 = acsub.add_parser("login", help="sign an account in again")
    a2.add_argument("name")
    a2.add_argument("--email")
    a3 = acsub.add_parser("test", help="check one account's sign-in")
    a3.add_argument("name")
    a4 = acsub.add_parser("remove", help="stop using an added account")
    a4.add_argument("name")
    args = ap.parse_args(argv)
    if getattr(args, "project", None) or getattr(args, "new", None):  # the user's reply style (W-23)
        from runner import style
        style.adopt(Path(args.project or args.new).expanduser())
    try:
        return {"probe": cmd_probe, "run": cmd_run, "resume": cmd_resume, "status": cmd_status, "plan": cmd_plan,
                "validate-plan": cmd_validate_plan, "army": cmd_army, "accounts": cmd_accounts,
                "oneshot": cmd_oneshot, "app": cmd_app}[args.cmd](args, cfg)
    except KeyboardInterrupt:
        print("\nInterrupted. The agent session was stopped and the run saved; continue with "
              "`orchestrate.py resume --project <project> --run <run-id>` (see `status`).", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
