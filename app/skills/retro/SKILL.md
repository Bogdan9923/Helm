---
name: retro
description: Looks back after a task, a release or an incident, using evidence only (review findings, bug causes, rework, failed checks and effort raises), and turns it into at most five lessons, each a proposed project rule or a follow-up item. Blameless, and writes rules only after the user agrees. Use when work has finished or something went wrong and the user wants the next time to go better.
metadata:
  version: "1.0.0"
---

# Retro

Learn from what happened, so the next task goes better. Output: `tasks/<task>/retro.md`, from [the template](assets/retro.md). Sizes, stops, files and words: `.ai-rules/guides/workflow.md`.

## 1. Gather the evidence

Read what the work left behind, not what anyone remembers:

- the spec, plan, review and debug documents in `tasks/<task>/`, and `state.md`;
- review findings (`F-`) and their routes; bugs (`B-`) and their confirmed causes;
- rework: steps redone, reverted commits (`git log`), criteria changed after Ready;
- failed checks, sessions that changed nothing, and effort raises in the run records, when a runner was used;
- for an incident: the timeline from logs and the deploy runbook's runs.

Write a short timeline of what happened. Mark anything you couldn't find as missing; don't fill it in.

## 2. Find the causes

- For each problem, ask what made it likely: a missing check, a vague criterion, a step too large, a doc that was wrong, a rule nobody had. Stop at the cause you can change.
- **Blameless:** describe what the process allowed, not who slipped. Agents and people both get the same treatment.
- Note what worked and should stay, in one or two lines.

## 3. At most five lessons

Each lesson is one of:

- **A proposed project rule,** in the form *when → do → how to check*, aimed at `.ai-work/project/rules.md`. Check that no existing rule already covers it; change that one instead.
- **A follow-up item** for the project's task list: what, why, and how to know it's done.

Choose the lessons with the most evidence and the widest effect. A problem seen once, with a cheap fix already in place, needs no lesson. Drop the rest; five that get used beat twenty that don't.

## 4. Agree, then write

Show the lessons and ask which to keep. Write a rule into `.ai-work/project/rules.md`, or an item into the task list, **only after the user agrees** to that one. Record each answer in `retro.md`.

## Finish

Status Done when every lesson is kept or dropped. In chat: the two or three lessons that matter most, what was written where, and the path.
