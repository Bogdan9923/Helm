# Workflow: sizes, stops, files, words and routes

Every workflow skill follows this page and doesn't repeat it.

## Size the task first

| Size | When | What you produce |
| --- | --- | --- |
| **Small** | One clear change, low risk | No skill and no task file. Do it and check it. |
| **Medium** | A few files, a known pattern | One short `plan.md` that opens with a 5 to 10 line spec. You review it yourself; findings in your reply. |
| **Large** | A new feature, several parts | Each stage's own document. Review as deep as the work is hard. |

Data, sign-in or permissions, money, public contracts and migrations raise the size by one. Say the size in your first reply, and change it when the evidence changes.

## Where a person approves

| Profile | Stop for approval |
| --- | --- |
| beginner | After the spec and after the plan, each with a short explanation |
| standard | Once, when the spec and the plan are both Ready |
| strict | After every stage |

In every profile, `ship` and `deploy` stop before anything leaves this machine (a push, a deploy). Between stops, go on to the next stage yourself. A workflow the user agreed, and the hard rules, come first. A standalone request ("just plan it") ends at that skill's document.

## Task files

One folder per task, `tasks/<task>/`: `spec.md`, `design.md`, `plan.md`, `review.md`, `debug.md`, `release.md`, `retro.md`, and `state.md` (`.ai-rules/guides/task-state.md`). Use the skill's template. Create the file once the task has a name, save before you wait for an answer, and keep updating that one file. In chat, give the path and two or three lines, never the document. A session the runner started uses the paths in its brief.

## One vocabulary

- **Document status:** Draft, Blocked: *on what*, Ready, Done.
- **Open point** (`Q-01`…), one of:
  - **decision needed:** blocks Ready. Ask again, with a recommendation. If the user says "you decide", record your choice and reason.
  - **deferred:** with why, and when to revisit.
  - **assumption:** accepted by the user, or not yet. One that isn't accepted can't define a requirement.
- **Claim:** confirmed (you saw the evidence), likely, or suspected. When you investigate before deciding, also say what you didn't check, then give the options and your recommendation.
- **IDs:** `AC-` acceptance criteria, `S-` plan steps, `F-` review findings, `B-` bugs, `R-` risks. Carry them between documents and never renumber.

A settled decision that outlives the task also goes into the project docs, if the project has them (`.ai-rules/guides/project-docs.md`).

## What comes next

Stages, in order: `refine`, `design`, `plan`, `implement`, `review`, `document`, `ship`, `deploy`, `retro`. Skip a stage the task doesn't need. Check that a stage's inputs exist and are current before you start it.

| When | Next |
| --- | --- |
| What to build is unclear | `refine` |
| The spec is Ready and something people see or use changes | `design` |
| The spec is Ready and nothing user-facing changes, the design is Ready, or the task is Medium | `plan` |
| The plan is Ready, and approved where your profile stops | `implement` |
| A Large change is built, or the user asks | `review` |
| A finding is bounded and changes no contract | `implement`, with the finding as its brief |
| A finding changes a contract, data or several parts | `plan` |
| A finding or a failure has an unknown cause | `debug` |
| A bug's cause is confirmed and its fix is bounded | fix it in `debug` |
| A bug's fix crosses parts or changes a contract | `plan` |
| Reviewed work changes what users or operators do | `document` |
| Reviewed work is ready to go out | `ship` |
| A release must reach an environment | `deploy`: instructions; a run only on approval for that environment |
| A task, release or incident is over and the user wants lessons | `retro` |
