# Task state and resuming

For work that spans sessions or phases, or may be interrupted. Trivial single-pass tasks need no record.

## The record

Keep one file per task: `tasks/<task>/state.md`, using `.ai-rules/templates/task-state.md` (a session the runner started uses the path in its brief). It's an internal checkpoint. Each skill still produces its own document in the same folder, such as `plan.md`. The state file links to those documents and doesn't duplicate them.

Update it at natural checkpoints: a phase is done, you're waiting for the user, something blocks you, or you're about to stop. Record:

- the goal and the agreed scope
- current phase and status: `active`, `waiting-user`, `blocked` or `complete`
- links to the phase documents and the relevant decision IDs
- what's done, with evidence; what's left; what's unverified (assumptions and unchecked claims); anything whose outcome is unknown
- open questions, and which work each one blocks
- the exact next action

Never put secrets or full transcripts in it.

## Effort and progress

For substantial work, use the optional effort section to carry core's process choice across handoffs: approach, reason, and a trigger for reassessment. Reassess when scope, risk or evidence changes. Record user limits and known remaining resources; preserve them across workers and handoffs. If a limit prevents finishing, save the state and explain the next decision.

Give brief progress updates when the result, approach or blocker changes: what's evidenced, what's still unverified, and the next action. Confirm worker outcomes before marking their work complete. Report usage only from measurements, naming their source and scope; use "unknown" when unavailable and label partial observations. Leave percentages and cost estimates out unless supported. Reuse the state file; don't add a second progress log.

## Resuming

1. Read the state file and the linked phase documents.
2. Check the actual current files before trusting the record. The user or another agent may have changed things.
3. For any step whose outcome is unknown, such as an interrupted write, command or migration, inspect the result before retrying, so nothing happens twice.
4. A past approval only carries over if the record shows it was given for this exact scope and nothing has changed since. Otherwise ask again.
5. Continue from the next action. Don't start over.

## With several agents

The main (user-facing) agent is the only one that writes the state file. It hands each worker an explicit set of files to edit, and two workers never edit the same file at once. Workers report back instead of writing state. They stop if their assignment is unclear or has been taken back. These are coordination rules, not file locks. See `delegation.md`.
