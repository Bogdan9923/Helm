---
name: implement
description: Builds a planned change or a clear request end to end (code, designs, 3D models or assets), one small step at a time, integrated and verified with tests and a final build or syntax check, with the project docs updated to match. Use when the user wants the work done, not designed or diagnosed.
metadata:
  version: "2.0.0"
---

# Implement

Deliver the working result, not a scaffold. Sizes, stops, files and words: `.ai-rules/guides/workflow.md`.

## 1. The brief and the real starting point

- **Brief:** `plan.md` plus later user instructions. A review finding or a diagnosed bug is the brief when the workflow guide routes it here. For a small task, the request. A large task with no usable brief: go to `plan`; don't invent the design.
- **Start from what is there:** the project's agent instructions and `.ai-work/project/rules.md`, the affected project docs pages, `git status`, and the files you'll touch. A Ready plan may be stale: adapt to small differences, and raise contradictions that change behaviour.

## 2. Define done first

Map each acceptance criterion to the evidence that will prove it. Find the project's real test, build and lint commands in its config, docs and CI. For other artifacts, decide the check now: reopen, render or import. Install nothing global.

## 3. Build step by step

- Take the plan's steps in order. For each: build it, run its check, fix what you broke, save the state file, then go on. Commit per step if your profile allows it.
- **A bug fix starts with a test that fails because of the bug.** Other changes get tests for the new behaviour and its important failure paths.
- Decide routine things yourself, by project conventions. Build every part and its wiring: configuration, references, formats. No unrelated cleanup, speculative abstractions, or dependencies the task doesn't need.
- Put the change behind a flag when the plan's rollout note says so.
- A real design flaw: describe it, propose the smallest fix, and settle it with the user if it's consequential. Never drop a requirement or swap in an easier deliverable.
- Designs, models and assets: keep editable sources, units, scale, naming, materials and references intact. An unreferenced asset isn't integrated.
- Delegate only independent parts with clear file ownership (`.ai-rules/guides/delegation.md`).

## 4. Verify the final state

Follow `.ai-rules/guides/verification.md`. Every code change ends with a passing build, compile or syntax check over all changed files, plus the required tests, run against the final saved state. Read your final diff: no unintended edits, debug output, placeholders or secrets.

## 5. Docs and report

Update the project docs to the saved result (`.ai-rules/guides/project-docs.md`). Report the outcome first, then what changed (with paths), deviations from the plan, each check with its kind and result, and what is left, with the exact next step.
