"""The terminal cell console (M3, v1): open a cell and talk to it, relayed by the super orchestrator.

Press `c` during an army run. Other cells keep working; their output is held until you leave the console.
Press `n` for the "needs you" inbox: every cell's open question, one after another, with an answer suggested
when the plan already states one (Enter accepts it).
In a cell you can type a message, or:
  /urgent <text>   stop the cell's current turn and start a fresh one with your message
  /switch          move this cell to its next ready provider now (like s in relay mode)
  /effort <level>  set this cell's effort: min … max, or plan=<level> build=<level>; /effort auto undoes it
  /team            the cell's own agents (explorer, implementer, writer, reviewer: only those its job needs)
  /team <agent> level <level|auto>   fix an agent's strength, or leave it to the cell again
  /team <agent> stop | start         take an agent out of the cell's team, or add it
  /team <agent> tell <text>          instructions for an agent; they go to the cell's lead session
  /agent <provider> [model] [effort]   pin a specific agent (no failover); /agent auto undoes it
  /pause /resume   pause this cell only (others keep running) and continue it later
  /stop            end this cell's work for this run (kept in its worktree; `army --resume` can continue it)
  /answer <text>    answer the cell's open question (shown at the top of the cell)
  /raw             show the cell's last reply in its own words
  /refresh /back   redraw, or go back to the cell list

Before a message is delivered, the brain checks it against the frozen plan. A message that would change
the plan is held, and you choose: keep the plan, change the plan, or send it to the cell that owns the files.
Owner decisions 2026-11-05: maintainer/design/cell-console-refinement.md.
"""
from __future__ import annotations

import copy

from .army import DONE, _is_glob, _owns_problem, owned, validate_plan

LIVE = ("running", "pending", "waiting-user", "paused", "skipped", "blocked")
HELP = ("message, or /urgent <text>  /answer <text>  /switch  /effort <level|auto>  /agent <provider> [model] [effort]  "
        "/team [<agent> level|stop|start|tell …]  /pause  /resume  /stop  /raw  /refresh  /back")


def _say(army, text: str) -> None:
    army.ui.notify(text)  # straight to the screen: army.notify is held while the console is open


class _Quiet:
    """Hold other cells' output while the user reads or types, and show it afterwards."""

    def __init__(self, army):
        self.army = army

    def __enter__(self):
        with self.army._print_lock:
            self.army._asking = True

    def __exit__(self, *exc):
        with self.army._print_lock:
            self.army._asking = False
            held, self.army._held = self.army._held, []
        for line in held:
            self.army.ui.notify(line)
        return False


def open_inbox(army) -> None:
    """The "needs you" inbox: every open question, oldest first, answered one after another."""
    with _Quiet(army):
        items = army.open_questions()
        if not items:
            _say(army, "Nothing needs you right now.")
            return
        _say(army, f"\n== Needs you: {len(items)} open question(s) ==")
        for n, q in enumerate(items, 1):
            if q["done"].is_set():
                continue  # answered meanwhile, e.g. the cell stopped
            cid = q["cell"]
            _say(army, f"\n{n}/{len(items)}  [{cid}] asked {(q.get('asked') or '')[11:16] or '?'}: {q['q']}")
            s = q.get("suggestion")
            if s:
                _say(army, f"   Suggested from the plan: {s['answer']}\n   The plan says: \"{s['quote']}\"")
            elif q.get("suggesting"):
                _say(army, "   (still checking whether the plan answers it)")
            hint = "Enter = use the suggestion" if s else "Enter = skip"
            ans = army.ui.prompt(f"Your answer ({hint}; /skip, /open = open the cell, /back = leave the inbox): ")
            if ans is None:
                return
            ans = ans.strip()
            if ans == "/back":
                return
            if ans == "/open":
                cell_view(army, cid)
                continue
            if ans == "/skip" or (not ans and not s):
                continue
            _answer(army, cid, ans or s["answer"], suggested=not ans)
        left = army.open_questions()
        _say(army, f"{len(left)} question(s) still open; press n to come back." if left else "Inbox empty.")


def open_console(army) -> None:
    with army._print_lock:
        army._asking = True
    try:
        while True:
            ids = list(army.rec["cells"])
            needs = [q["cell"] for q in army.open_questions()]
            _say(army, "\n== Cells ==" + (f"  ({len(needs)} need you: {', '.join(needs)})" if needs else ""))
            for n, cid in enumerate(ids, 1):
                c = army.rec["cells"][cid]
                waiting = sum(1 for e in army.threads[cid].items()
                              if e["author"] == "user" and e.get("state") in ("queued", "delivered", "held"))
                extra = f" · {waiting} message(s) waiting" if waiting else ""
                if cid in needs:
                    extra += " · NEEDS YOU: open it and /answer, or n for the inbox"
                _say(army, f"  {n}. {cid:<18} {c['status']:<16} {c.get('provider') or '—'} "
                           f"#{c.get('attempts', 0)}{extra}")
            choice = army.ui.prompt("Open cell (number or name; n = needs-you inbox; Enter = back to the run): ")
            if not choice or not choice.strip():
                return
            choice = choice.strip()
            if choice.lower() == "n":
                open_inbox(army)
                continue
            cid = ids[int(choice) - 1] if choice.isdigit() and 0 < int(choice) <= len(ids) else choice
            if cid not in army.rec["cells"]:
                _say(army, f"No cell '{choice}'.")
                continue
            cell_view(army, cid)
    finally:
        with army._print_lock:
            army._asking = False
            held, army._held = army._held, []
        for line in held:
            army.ui.notify(line)


def _cell(army, cid: str) -> dict:
    return next(c for c in army.plan["cells"] if c["id"] == cid)


def show(army, cid: str) -> None:
    rec, cell = army.rec["cells"][cid], _cell(army, cid)
    relay = army.relays.get(cid)
    _say(army, f"\n== Cell {cid} · {rec['status']} · wave {rec['wave']} ==")
    _say(army, f"Objective: {cell['objective']}")
    _say(army, f"Owns: {', '.join(cell['owns'])}")
    from .effort import decide, describe as describe_effort
    d = decide(army.plan, cell)
    _say(army, f"Capacity: {describe_effort(d, cell.get('agent'))} ({'; '.join(d['reasons'])})")
    if relay is not None:
        r = relay.run
        _say(army, f"Provider: {r.get('current') or '—'} · attempt {r.get('attempt', 0)} · "
                   f"history: {', '.join(h['provider'] + ' ' + h['outcome'] for h in r.get('history', [])[-4:]) or 'none'}")
        for name in r.get("providers", []):
            ps, u = r.get("provider_state", {}).get(name, {}), r.get("usage", {}).get(name)
            usage = ", ".join(f"{k} {v}" for k, v in u.items()) if u else "unknown"
            pct = f"{ps['pct']:.0f}% of {ps.get('window') or 'window'}" if ps.get("pct") is not None else "unknown"
            _say(army, f"  {name}: usage {usage} · limit {pct}" + (f" · {ps['note']}" if ps.get("note") else ""))
        lc = r.get("last_check")
        _say(army, "Cell check: " + (f"`{lc['cmd']}` → {'passed' if lc['ok'] else 'failed'}" if lc else "not run yet"))
        changes = [e for e in relay.log.read() if e.get("kind") == "snapshot"]
        if changes:
            ch = changes[-1].get("changes") or {}
            _say(army, f"Files changed so far: {sum(len(v) for v in ch.values())} "
                       f"({len(ch.get('added', []))} added, {len(ch.get('modified', []))} changed, "
                       f"{len(ch.get('deleted', []))} deleted)")
    if rec.get("detail"):
        _say(army, f"Notes: {rec['detail']}")
    q = army.pending_questions.get(cid)
    if q and not q["done"].is_set():
        s = q.get("suggestion")
        _say(army, f"** Waiting for your answer: {q['q']}\n   Answer with /answer <text>."
                   + (f"\n   Suggested from the plan: {s['answer']} (the plan says: \"{s['quote']}\")" if s else ""))
    items = army.threads[cid].items()
    _say(army, "-- Thread (relayed by the super orchestrator) --" if items else "-- No messages yet --")
    for e in items[-12:]:
        _say(army, "  " + _line(e))


def _line(e: dict) -> str:
    who = {"user": "you", "cell": "cell", "orchestrator": "super orchestrator"}.get(e["author"], e["author"])
    if e["kind"] == "message":
        state = e.get("state", "")
        extra = f" — {e['note']}" if e.get("note") else ""
        return f"[{e['at'][11:16]}] you ({state}{', urgent' if e.get('urgent') else ''}): {e['text']}{extra}"
    if e["kind"] == "reply":
        how = (f"summarised by the super orchestrator via {e['summary_by']}" if e.get("summarised")
               else e.get("note") or "short reply, shown as written")
        return f"[{e['at'][11:16]}] cell via {e.get('provider') or '?'} ({how}): {e['text']}"
    return f"[{e['at'][11:16]}] {who} ({e['kind']}): {e['text']}"


def cell_view(army, cid: str) -> None:
    show(army, cid)
    while True:
        line = army.ui.prompt(f"[{cid}] {HELP}\n> ")
        if line is None:
            return
        line = line.strip()
        if line in ("", "/back"):
            return
        if line == "/refresh":
            show(army, cid)
        else:
            run_line(army, cid, line)


def run_line(army, cid: str, line: str) -> None:
    """One line typed for a cell: a command or a message. The terminal console and the web app's hub
    (runner/bridge.py) both go through here."""
    line = line.strip()
    if line == "/raw":
        replies = [e for e in army.threads[cid].items() if e["kind"] == "reply"]
        _say(army, replies[-1].get("raw") or replies[-1]["text"] if replies else "No reply yet.")
    elif line.startswith("/effort"):
        set_effort(army, cid, line[len("/effort"):].strip())
    elif line == "/team" or line.startswith("/team "):
        team(army, cid, line[len("/team"):].strip())
    elif line.startswith("/agent"):
        set_agent(army, cid, line[len("/agent"):].split())
    elif line.startswith("/answer"):
        _answer(army, cid, line[len("/answer"):].strip())
    elif line == "/stop" and cid in army.user_paused:
        army.user_paused.discard(cid)
        army._set(cid, status="stopped")
        army.threads[cid].add("orchestrator", "note", "Stopped by you while paused. Its work so far is kept.")
        _say(army, f"{cid} is stopped for this run.")
    elif line in ("/pause", "/stop", "/switch"):
        _flag(army, cid, line[1:])
    elif line == "/resume":
        if army.stop_event.is_set():
            _say(army, "The run is stopping; resume it later with `army --resume`.")
        elif cid in army.user_paused:
            army.resume_requests.put(cid)
            _say(army, f"{cid} will continue from where it stopped.")
        else:
            _say(army, f"{cid} isn't paused by you.")
    elif line.startswith("/urgent"):
        text = line[len("/urgent"):].strip()
        if text:
            send(army, cid, text, urgent=True)
        else:
            _say(army, "Write the message after /urgent.")
    elif line.startswith("/"):
        _say(army, f"Unknown command. {HELP}")
    else:
        send(army, cid, line, urgent=False)


def _running(army, cid: str) -> bool:
    return army.rec["cells"][cid]["status"] == "running" and cid in army.relays


def _flag(army, cid: str, what: str) -> None:
    if not _running(army, cid):
        _say(army, f"{cid} isn't running right now ({army.rec['cells'][cid]['status']}).")
        return
    army.flags[cid].add(what)
    if what == "switch":
        _say(army, f"{cid} moves to its next ready provider now; the other cells keep running.")
        return
    _say(army, f"{'Pausing' if what == 'pause' else 'Stopping'} {cid} now; the other cells keep running.")


def _finished(army, cid: str) -> bool:
    """No more turns in this run: merged, done, or stopped by the user. Such a cell answers from its record."""
    rec = army.rec["cells"][cid]
    return (rec["status"] in ("integrated", "stopped")
            or (rec.get("relay_status") in DONE and rec["status"] not in LIVE))


def _record(army, cid: str, change: dict, note: str) -> None:
    """Every user change goes into the plan (the single source of truth the cell re-reads before each
    session), the plan-change log, the board and the cell's thread."""
    army.rec.setdefault("plan_changes", []).append({"cell": cid, **change, "by": "user"})
    army.save()
    army._set(cid, effort=army.cell_config(cid)["describe"])
    army.threads[cid].add("orchestrator", "note", note)


def set_effort(army, cid: str, spec: str) -> None:
    """`/effort high` or `/effort plan=medium build=low`: the user's level overrides the planner and the floors.
    It also ends a pinned agent, so the cell gets its levels and failover back."""
    from .effort import LEVELS, describe as describe_effort, parse_level
    if spec == "auto":  # back to the planner's level (and, with cell supervisor mode, the supervisor's own)
        cell = _cell(army, cid)
        with army._lock:
            had = cell.pop("effort_override", None)
        if had is None:
            _say(army, f"{cid} has no level set by you.")
            return
        _record(army, cid, {"effort_override": None}, "Effort left to the plan again by you.")
        _say(army, f"{cid}: {army.cell_config(cid)['describe']} from its next session.")
        return
    value: object = spec
    if "=" in spec:
        value = dict(part.split("=", 1) for part in spec.split() if "=" in part)
    level = parse_level(value)
    if level is None:
        _say(army, f"Use /effort {' | '.join(LEVELS)} | auto, or /effort plan=<level> build=<level>.")
        return
    cell = _cell(army, cid)
    with army._lock:
        cell["effort_override"] = level
        cell.pop("agent", None)
    _record(army, cid, {"effort_override": level}, f"Effort set by you: {describe_effort(level)}.")
    _say(army, f"{cid}: {describe_effort(level)} from its next session.")
    _note_unconsented(army, cid)


def _tell_lead(army, cid: str, text: str, urgent: bool) -> None:
    """A message the runner wrote from the user's choice: it needs no plan check."""
    if _finished(army, cid):
        return
    mid = army.threads[cid].add("user", "message", text, state="checking", urgent=urgent)
    _deliver(army, cid, mid, urgent)


def team(army, cid: str, spec: str) -> None:
    """The cell's agents (W-36, W-38). A cell has the kinds of agent its job needs: the plan cell's `agents`
    (every kind when the plan doesn't say). Stop and start change that list, a fixed level goes into the cell's
    `team`; both shape the agent definitions of the next sessions and reach the cell's lead session as text."""
    from .effort import LEVELS
    from .subagents import KINDS, kind_of, team_kinds, user_team
    cell = _cell(army, cid)
    words = spec.split(None, 2)
    have = team_kinds(cell.get("agents"))
    relay = army.relays.get(cid)
    if not words:
        fixed = user_team(cell.get("team"))
        _say(army, f"Lead session: {army.cell_config(cid)['describe']}")
        for k in have:
            _say(army, f"  {k}: " + (f"fixed at {fixed[k]} by you" if k in fixed else "auto"))
        missing = [k for k in KINDS if k not in have]
        if missing:
            _say(army, f"  not in this cell: {', '.join(missing)} (add one with /team <agent> start)")
        for a in (relay.run.get("agents") or [])[-8:] if relay else []:
            _say(army, f"  · {a['name']} ({a['status']}): {a['task']}" + (f" — {a['activity']}" if a.get("activity") else ""))
        return
    kind = kind_of(words[0])
    action = words[1] if len(words) > 1 else ""
    rest = words[2].strip() if len(words) > 2 else ""
    if kind is None or action not in ("level", "stop", "start", "tell"):
        _say(army, f"Use /team <{' | '.join(KINDS)}> level <{' | '.join(LEVELS)} | auto>, stop, start, or tell <text>.")
        return
    if action in ("level", "tell") and kind not in have:
        _say(army, f"{cid} has no {kind} agent. Add it first with /team {kind} start.")
        return
    if action == "tell":
        if not rest:
            _say(army, "Write the instructions after tell.")
            return
        send(army, cid, f"For your {kind} agent: {rest}", urgent=False)  # the usual plan check applies
        return
    working = [a for a in (relay.run.get("agents") or []) if a["role"] == kind and a["status"] == "working"] if relay else []
    if action == "level":
        if rest != "auto" and rest not in LEVELS:
            _say(army, f"Use /team {kind} level {' | '.join(LEVELS)} | auto.")
            return
        with army._lock:
            team_ = dict(cell.get("team") or {})
            if rest == "auto":
                team_.pop(kind, None)
            else:
                team_[kind] = {"level": rest}
            if team_:
                cell["team"] = team_
            else:
                cell.pop("team", None)
        note = (f"{kind}: its level is the cell's choice again (auto)." if rest == "auto"
                else f"{kind}: fixed at {rest} by you.")
        _record(army, cid, {"team": {kind: None if rest == "auto" else {"level": rest}}}, note)
        _say(army, f"{cid}: {note} It applies from the lead's next session"
                   + (" (an agent working now finishes at its old level)." if working else "."))
        return
    if (action == "stop") == (kind not in have):
        _say(army, f"{cid} has no {kind} agent." if action == "stop" else f"{cid} already has a {kind} agent.")
        return
    now = [k for k in KINDS if (k in have and not (action == "stop" and k == kind)) or (action == "start" and k == kind)]
    with army._lock:
        cell["agents"] = now
        if action == "stop" and kind in (cell.get("team") or {}):  # its fixed level goes with it
            cell["team"] = {k: v for k, v in cell["team"].items() if k != kind}
            if not cell["team"]:
                cell.pop("team")
    _record(army, cid, {"agents": now}, f"{kind}: {'taken out of this cell' if action == 'stop' else 'added to this cell'} by you.")
    if action == "stop":
        if _running(army, cid) and working:  # a working agent can only be ended with its lead's turn
            _tell_lead(army, cid, f"The user took the {kind} agent out of this cell. Don't start one, and don't give "
                                  "its job to another agent. Go on with work that doesn't need it.", urgent=True)
        else:
            _say(army, f"{cid}: no {kind} agent from its next session.")
    else:
        _tell_lead(army, cid, f"The user added a {kind} agent to this cell: you may use it from your next turn.",
                   urgent=False)


def _note_unconsented(army, cid: str) -> None:
    cell = _cell(army, cid)
    wanted = list(cell.get("providers") or army.default_providers())
    left_out = [p for p in wanted if army.consented is not None and p not in army.consented]
    if left_out:
        _say(army, f"Failover leaves out {', '.join(left_out)}: this project hasn't agreed to send files there. "
                   f"Pin one with /agent <provider> to be asked.")


def set_agent(army, cid: str, words: list[str]) -> None:
    """`/agent claude opus max` pins this cell to one agent (no failover); `/agent auto` goes back to levels."""
    from .effort import describe as describe_effort, parse_agent
    cell = _cell(army, cid)
    if words == ["auto"]:
        with army._lock:
            had = cell.pop("agent", None)
        if not had:
            _say(army, f"{cid} isn't pinned to an agent.")
            return
        _record(army, cid, {"agent": None}, "Agent pin removed by you: effort levels and failover again.")
        _say(army, f"{cid} uses effort levels and failover again from its next session.")
        _note_unconsented(army, cid)
        return
    agent, problem = parse_agent(words)
    if problem:
        _say(army, f"{problem}. Use /agent <provider> [model] [effort], e.g. /agent claude opus high, or /agent auto.")
        return
    provider = agent["provider"]
    if provider not in army.allowed_providers:
        _say(army, f"'{provider}' isn't an allowed provider or account here ({', '.join(army.allowed_providers)}).")
        return
    if army.consented is not None and provider not in army.consented:
        ans = (army.ui.prompt(f"This sends project files and task state to {provider}, which this project hasn't "
                              "agreed to yet. Allow it? (yes/no) ") or "").strip().lower()
        if not ans.startswith("y"):
            _say(army, "Not pinned.")
            return
        army.consented.add(provider)
        if army.record_consent:
            army.record_consent(provider)
    with army._lock:
        cell["agent"] = agent
    _record(army, cid, {"agent": agent}, f"Pinned by you to {describe_effort({}, agent)}.")
    _say(army, f"{cid} is pinned to {describe_effort({}, agent)} from its next session (no failover).")


def _answer(army, cid: str, text: str, suggested: bool = False) -> None:
    q = army.pending_questions.get(cid)
    if not q or q["done"].is_set():
        _say(army, f"{cid} has no open question.")
        return
    if not text:
        _say(army, "Write your answer after /answer.")
        return
    thread = army.threads[cid]
    qid = q.get("qid") or thread.add("cell", "question", q["q"])  # the inbox already recorded it
    extra = {"accepted_suggestion": True, "provider": (q.get("suggestion") or {}).get("provider")} if suggested else {}
    thread.add("user", "answer", text, answers=qid, **extra)
    q["answer"] = text
    army.pending_questions.pop(cid, None)
    q["done"].set()
    _say(army, f"Answered; {cid} continues.")


def answer_from_record(army, cid: str, mid: str | None, text: str, say: bool = True) -> None:
    """A finished cell can't take a turn any more: the super orchestrator answers from its saved record."""
    thread = army.threads[cid]
    if mid is None:
        mid = thread.add("user", "message", text, state="checking")
    thread.update(mid, state="delivered", from_record=True, note="the cell had finished: answered from its record")
    state = army.dir / "cells" / cid / "state.md"
    try:
        record = state.read_text(encoding="utf-8", errors="replace") if state.exists() else "(no state file was saved)"
    except OSError:
        record = "(the state file couldn't be read)"
    answer = army.brain.answer_from_record(cid, record, text) if army.brain else {
        "text": "No AI is configured to answer from the record; read the cell's state file.", "provider": None}
    thread.add("orchestrator", "reply-from-record", answer["text"], answers=[mid], provider=answer.get("provider"))
    thread.update(mid, state="answered")
    if say:
        _say(army, f"From {cid}'s record: {answer['text']}")


def send(army, cid: str, text: str, urgent: bool) -> None:
    thread = army.threads[cid]
    if _finished(army, cid):
        answer_from_record(army, cid, None, text)
        return
    mid = thread.add("user", "message", text, state="checking", urgent=urgent)
    _say(army, "Checking it against the plan…")
    check = army.brain.check(army.plan, cid, text) if army.brain else {"checked": False, "reason": "no AI configured"}
    if check.get("checked") and not check.get("conflict"):
        _deliver(army, cid, mid, urgent)
        return
    if not check.get("checked"):
        thread.update(mid, state="held", note=f"couldn't check it against the plan: {check.get('reason')}")
        ans = (army.ui.prompt(f"I couldn't check this against the plan ({check.get('reason')}). "
                              "Send it anyway (s) or withdraw it (w)? ") or "w").strip().lower()
        if ans.startswith("s"):
            _deliver(army, cid, mid, urgent)
        else:
            thread.update(mid, state="withdrawn")
            _say(army, "Withdrawn.")
        return
    _hold(army, cid, mid, text, urgent, check)


def _deliver(army, cid: str, mid: str, urgent: bool, note_for_cell: str | None = None) -> None:
    if _finished(army, cid):  # it finished while the message was being checked or forwarded
        answer_from_record(army, cid, mid, next(e["text"] for e in army.threads[cid].items() if e["id"] == mid))
        return
    fields = {"state": "queued"}
    if note_for_cell:
        fields["note_for_cell"] = note_for_cell
    army.threads[cid].update(mid, **fields)
    if urgent and _running(army, cid):
        army.flags[cid].add("restart")
        _say(army, f"Sent urgently: {cid}'s current turn stops and a fresh one starts with your message.")
    elif _running(army, cid):
        _say(army, f"Queued: {cid} gets it when its current turn ends.")
    else:
        _say(army, f"Queued: {cid} gets it when it next runs ({army.rec['cells'][cid]['status']}).")


def _hold(army, cid: str, mid: str, text: str, urgent: bool, check: dict) -> None:
    thread = army.threads[cid]
    other = check.get("other_cell")
    thread.update(mid, state="held", note=f"would change the plan: {check.get('reason')}")
    thread.add("orchestrator", "hold", f"Held: {check.get('reason')}" + (f" (files: {', '.join(check['paths'])})"
                                                                        if check.get("paths") else ""))
    _say(army, f"Held: this would change the plan. {check.get('reason')}")
    if check.get("paths"):
        _say(army, f"Files involved: {', '.join(check['paths'])}" + (f" (owned by {other})" if other else ""))
    while True:
        _say(army, "  1. Keep the plan (withdraw the message)")
        _say(army, f"  2. Change the plan: let {cid} also change {', '.join(check.get('paths') or []) or 'those files'}, "
                   "then send it")
        if other:
            _say(army, f"  3. Send it to {other} instead")
        ans = (army.ui.prompt("Choose 1, 2" + (" or 3" if other else "") + ": ") or "1").strip()
        if ans != "2":
            break
        problem = _extend_owns(army, cid, check.get("paths") or [])
        if problem:
            _say(army, f"Can't change the plan that way: {problem}. Choose again.")
            continue
        paths = ", ".join(check["paths"])
        thread.add("orchestrator", "plan-change", f"Plan changed by you: {cid} may now also change {paths}.")
        _deliver(army, cid, mid, urgent, note_for_cell=f"the user changed the plan: you may now also change {paths}")
        return
    if ans == "3" and other:
        thread.update(mid, state="withdrawn", note=f"sent to {other} instead")
        fid = army.threads[other].add("user", "message", text, state="checking", urgent=urgent,
                                      note=f"forwarded from {cid}'s thread")
        _say(army, f"Sent to {other}.")
        _deliver(army, other, fid, urgent)
        return
    thread.update(mid, state="withdrawn", note="kept the plan")
    _say(army, "Withdrawn; the plan stays as it is.")


def _extend_owns(army, cid: str, paths: list[str]) -> str | None:
    """Add single files (never globs or folders) to a cell's owns, only if the whole plan still validates:
    the same disjointness rule (case-insensitive) the plan was approved with."""
    if not paths:
        return "the check named no files"
    for p in paths:
        bad = _owns_problem(p)
        if bad:
            return f"'{p}' {bad}"
        target = army.project / p
        last = p.rstrip("/").rsplit("/", 1)[-1]
        if _is_glob(p) or target.is_dir() or (not target.is_file() and "." not in last.lstrip(".")):
            return (f"'{p}' isn't a single file; only named files (an existing file, or a new one with its "
                    "extension, such as src/c.py) can be added this way")
    trial = copy.deepcopy(army.plan)
    cell = next(c for c in trial["cells"] if c["id"] == cid)
    cell["owns"] = list(cell["owns"]) + [p for p in paths if p not in cell["owns"]]
    errs = validate_plan(trial, tuple(sorted({x for c in trial["cells"] for x in c.get("providers", [])}
                                             | {"codex", "claude"})))
    if errs:
        return errs[0]
    ok = (army.ui.prompt(f"Add {', '.join(paths)} to {cid}'s files? (yes/no) ") or "").strip().lower()
    if not ok.startswith("y"):
        return "not confirmed"
    live = _cell(army, cid)
    with army._lock:
        live["owns"] = cell["owns"]
        army.rec.setdefault("plan_changes", []).append({"cell": cid, "added_owns": paths, "by": "user"})
        army.save()
        relay = army.relays.get(cid)
        if relay is not None:  # later sessions (and switches) see the new owns too, not just this message
            relay.run["task"] = army._cell_task(live)
    return None
