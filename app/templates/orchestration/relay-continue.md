# Continue task — relay run {{run_id}}, attempt {{attempt}} ({{provider}})

You're continuing work that an earlier session started; it may have been a different AI provider. Everything you need is below and in the files. **Don't restart the task, and don't ask the user anything these sources answer.**

## The task

{{task}}

## First, check where things stand

1. Read `{{state_path}}` (also included below). {{stale_note}}
2. Look at the changed files listed below.
3. Re-run the last check (`{{check_cmd}}`) or the command in "Next action" if your environment allows it; if it's blocked, use the runner's check output under "Last check" instead. If the files disagree with the state file, trust the files and say so in your report.
4. Continue from the next action.

## Rules (unchanged from the start of this run)

- Profile: **{{profile}}**. Follow the project's agent instructions. Stay inside this project folder. Don't commit or push.
- Keep `{{state_path}}` current at every checkpoint (progress with what's unverified, decisions, open questions, lessons, next action as `file:line` plus the exact command).
- Need a user decision? End with `STATUS: needs-input`, then `QUESTION: <one question with your recommendation>`. Done (verified where your environment allows; the runner re-runs the check itself)? End with `STATUS: done`. Otherwise end with `STATUS: continuing`. Before the STATUS line, report in the six handoff fields ACTION / STATE / ARTIFACTS / UNVERIFIED / OPEN / NEXT.
- Remaining budget: {{budget}}.

## Next action (from the saved state)

{{next_action}}

## Lessons so far (don't repeat these)

{{lessons}}

## User answers so far

{{answers}}

## Saved state (full)

{{state}}

## Files changed since the run started

{{changes}}

## Recent activity (recorded by the runner)

{{activity}}

## Last message from the previous session

{{last_message}}

## Last check

{{last_check}}

## Provider history

{{history}}
