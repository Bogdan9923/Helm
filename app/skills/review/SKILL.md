---
name: review
description: Checks finished work against its spec and plan. Walks every acceptance criterion on the real result, then has the change reviewed as deeply as the work is hard, by one independent reviewer, or by two who debate (a critic and a conservative) for hard, risky or contested work. Produces severity-ranked findings, each with its next route. Report only; it never applies fixes. Use after implementation of code, designs, models or assets.
metadata:
  version: "2.0.0"
---

# Review

Decide whether the work meets its intent, and whether each proposed change is worth making. **Report only:** fix nothing. Sizes, stops, files and words: `.ai-rules/guides/workflow.md`.

**Size the review first.** A small or medium change: you are the one reviewer. Walk the criteria, run the tests, and give the outcome and findings in a few lines. No subagent and no file unless the user asks; say it wasn't an independent review. A large change: all the steps below, saved to `tasks/<task>/review.md` from [the template](assets/review.md). A request to review doesn't make a small change large.

## 1. Scope

- Read the spec, the plan and later user decisions; note what's missing.
- What changed: the diff against the base, including uncommitted work. Keep apart defects the change introduced, pre-existing issues, and unclear origin.
- Project docs that don't match the delivered behaviour are a finding.

## 2. Acceptance

Walk every acceptance criterion on the real result: run it, open it, call it. Record per criterion the check, what you saw, and **met**, **not met** or **not checked** (with why). Run the existing tests and the build.

## 3. Independent review, as deep as the work is hard

- **Large change: one independent reviewer** (`ai-rules-reviewer` where the session provides it). Give it the scope, the intent documents, the artifacts, the test evidence, `.ai-rules/guides/risks.md` and a read-only mandate. Don't give it your opinion.
- **Two reviewers who debate,** when the work is hard, risky (architecture, shared contracts, security, data) or contested, when the first review left doubt, or when the user asks: follow [the debate protocol](references/debate-protocol.md).
- If no independent reviewer can run, say so and mark the review **Partial**. Never play a reviewer yourself and call it independent.

## 4. Referee

Merge duplicates into stable IDs (`F-01`…). Verify important or contested claims yourself: confidence or a majority isn't evidence. Rate each finding with [the severity table](references/severity.md), by impact, not file type. Disclose every confirmed bug, minor ones too. You may reject an unsupported claim or an oversized remedy, never a demonstrated bug. Ideas outside the agreed scope are proposals for the user.

## 5. Route every finding

One of: **fix** (bounded, changes no contract), **plan** (changes a contract, data or several parts), **debug** (cause unknown), **user decision**, or **rejected** (with the reason).

Outcome: **Changes needed**, **User decision needed**, **No changes identified in reviewed scope** or **Inconclusive**. A partial review never gets a clean verdict. In chat: the outcome, findings by importance, decisions for the user, limits and the path.
