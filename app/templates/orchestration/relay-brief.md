# Task — relay run {{run_id}}, attempt {{attempt}} ({{provider}})

{{task}}

## How this run works

- You're one session in a relay. Another session (possibly another provider) may continue after you, using only what you save to files. The user isn't watching this session.
- Follow the project's agent instructions and profile. Stay inside this project folder. Don't commit or push; the runner and the user handle version control.
- Keep `{{state_path}}` current at every checkpoint (after each meaningful step). Fill its sections:
  - Goal and scope
  - Progress: done (with evidence), remaining, unverified, unknown outcome
  - Decisions
  - Open questions
  - Lessons: failed attempts and why
  - Next action: `file:line` plus the exact command to run next
- If you need a decision only the user can make, write it under Open questions. Then end your reply with `STATUS: needs-input` and, on the next line, `QUESTION: <one question with your recommended answer>`.
- When the whole task is done (and verified, where your environment lets you run the checks), end with `STATUS: done`. If you stop before that, end with `STATUS: continuing`.
- Your final report is a handoff: write the six fields ACTION / STATE / ARTIFACTS / UNVERIFIED / OPEN / NEXT (`.ai-rules/guides/writing.md`), then the STATUS line. Only what a tool result showed goes in STATE.
- {{check_line}}
