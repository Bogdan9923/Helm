---
name: debug
description: Diagnoses a bug, error, failing test or broken artifact from whatever evidence the user gives (description, code, logs, compiler output, screenshots). Finds root causes, traces related and masked failures, and tests candidate fixes in isolated copies. Fixes in place when the cause is confirmed and the fix is small; otherwise saves the diagnosis and recommends the route. Use when something is broken and the cause isn't certain.
metadata:
  version: "2.0.0"
---

# Debug

Find out *why* it fails, and what else is broken. Output: `tasks/<task>/debug.md`, from [the template](assets/debug.md). **While diagnosing, change nothing in the real project.** Sizes, stops, files and words: `.ai-rules/guides/workflow.md`.

## 1. Pin down the problem

- Read the actual evidence: logs, test output, code, images (with an image tool). A screenshot shows a symptom, not its cause. Say when evidence is missing or unreadable.
- Establish expected and observed result, trigger, place and environment. Keep what the user observed apart from what they suspect.
- Check the evidence against the current code (`git status`, `git log`). If unclear intended behaviour changes the diagnosis, ask, and keep investigating.

## 2. Find the cause

- Work outward from the failure: data, control flow, state, config, the build or asset pipeline. The line that throws is often only where an upstream fault shows. The fault may be in the test, the input, the tooling or the environment.
- **Reproduce** with the smallest check that keeps the trigger.
- Compare hypotheses by observations that tell them apart; record each with its check and result. Try to disprove your favourite. A symptom that vanishes after a broad change isn't a root cause.
- Intermittent failures: record ordering and shared state. One green run doesn't disprove a race.
- **Experiments run in a copy under `.ai-work/scratch/<task-id>/`,** never against shared databases or services. Record what you changed.
- Then check current documentation and issue reports for the libraries involved, without pasting private code or logs into searches.

## 3. Follow the chain

Give each problem an ID (`B-01`…) in a causal map: **root cause** (there may be several), **downstream symptom** (attached to its cause, not a separate bug), **masked or related defect** (its own ID), **fix-induced risk** (hypothetical until shown). Fix minimally in the copy to see what fails next. Stop when the explanation covers the original symptoms, or you are blocked. Never claim a root cause while a gap remains.

## 4. Fix or route

For the whole inventory: the smallest coherent correction, why it works, what it touches, the order, possible regressions and how to verify.

- **Fix now,** in the real project, when every cause is *confirmed*, the fix is bounded, no contract, data or state ownership changes, and your profile lets you edit. Write the test that fails because of the bug, fix, run the checks (`.ai-rules/guides/verification.md`), and record it.
- **Otherwise** save the diagnosis, recommend the workflow guide's route with the reason, and ask the user. With an incomplete diagnosis, ask for the missing evidence.
