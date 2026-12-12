# Subagents and handoffs

## When to delegate

Use subagents when the task has parts that are genuinely independent (separate files, separate questions) and running them in parallel saves time or adds an independent view. Don't delegate when the parts share state, depend on each other's decisions, or are small enough that briefing would take longer than doing them. Two skills always use subagents when the platform supports them:

- **review**: exactly two independent reviewers.
- **init-project**: research subagents after the owner interview.

If the platform has no subagents, do the work yourself in sequence and say so. Never pretend separate agents ran.

## The main agent stays in charge

The agent talking to the user (the orchestrator) owns the overall goal, the user's decisions, final integration and verification. Subagents return results to it. Only the orchestrator asks the user questions and delivers the final answer.

Give every subagent a brief that contains:

- the overall goal and its specific part
- the exact files or folders it may read and the ones it may change (never more than the orchestrator itself may touch)
- the relevant rules: the core hard rules, the active profile's limits, and the exact scope of any exception the user granted
- what to return: the six handoff fields in `writing.md` (what it did, verified state, artifacts, what's unverified, open questions, next steps)
- what *not* to do. For example: don't edit shared indexes, don't commit, don't spawn further agents unless allowed.

Check what comes back. "Done" from a subagent isn't verification. Read the changes and rerun the relevant checks before you integrate them.

## Handing work between skills

Sizes, stops and what follows each stage are in `workflow.md`. Pass documents by path, not pasted into chat, and record each transition in the task-state file when one exists.
