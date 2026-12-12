---
name: plan
description: Designs how to build a change that is more than one small edit. Turns a spec, a request, review findings or a diagnosed bug into small ordered steps, with the parts involved, their contracts, a check per acceptance criterion, a risk check and a rollout note. Use before coding multi-part or risky changes. It writes no code.
metadata:
  version: "2.0.0"
---

# Plan

Bridge *what* to *how*: responsibilities, contracts and sequence, not code. Sizes, stops, files and words: `.ai-rules/guides/workflow.md`.

**Size the output first.** A small change: no file; give the steps and their checks in a few lines of your reply. A medium change: one `tasks/<task>/plan.md` of about 300 words at most: the short spec, steps with checks, real risks; leave out sections with nothing to say. A large change: the full [template](assets/plan.md). A request to plan doesn't make a small change large.

## 1. Ground it

- **Intent:** the spec, if there is one. Without one, write the short spec at the top yourself; ask only about gaps that change the design. From a review or a diagnosis, carry the finding and bug IDs forward; a *suspected* cause is a step to investigate, not a premise.
- **The project:** read the project docs' index and affected pages, then the code, interfaces, config and tests you will touch, and any uncommitted changes. Every existing path, symbol and command you name is one you saw. Mark new ones *proposed*. Check current docs for libraries that matter.
- Change nothing. Run only commands that answer a planning question without side effects.

## 2. Decide what matters

Recommend an approach, with alternatives, when a choice affects scope, users, compatibility, data, security, cost, dependencies or hard-to-reverse architecture. Raise a significant departure from the existing architecture before adopting it.

## 3. Design

For each affected part: what it owns, its inputs and outputs, how it connects. Settle the contracts that would otherwise produce incompatible work: data meaning and ownership, state, validation, permissions, errors, ordering, external calls. No speculation or unrelated cleanup.

## 4. Steps: small batches

Each step (`S-01`…) can be built, checked and shipped alone, leaving the product working. A step names what it depends on, what it touches, the behaviour it establishes and its check. Mark parallel steps; test the riskiest assumption first.

## 5. Checks, risks, rollout

- **A check per criterion:** setup, action, expected result and level (unit, integration, end to end, by hand). Name the test locations and commands you found (`.ai-rules/guides/verification.md`).
- **Risks:** go through `.ai-rules/guides/risks.md` and record only real ones.
- **Rollout note,** when the change reaches users or stored data: behind a flag or not, migration order, how to turn it off or back.

## 6. Ready

Check consistency first: every criterion maps to a step and a check; every step serves a criterion or a recorded risk; no decision is still needed; no placeholders. Then reread as an implementer who never saw this chat: they must be able to start without asking.
