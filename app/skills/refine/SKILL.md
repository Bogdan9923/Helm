---
name: refine
description: Turns a rough idea into a spec through a short product conversation covering who it is for, what they experience, scope, non-goals and acceptance criteria a non-engineer can judge. Use when the user wants to settle what to build before deciding how. Not for technical design (use plan).
metadata:
  version: "2.0.0"
---

# Refine

Settle **what** should happen and **why**, at product level. Output: `tasks/<task>/spec.md`, from [the template](assets/spec.md). Sizes, stops, files and words: `.ai-rules/guides/workflow.md`.

## Stay at product level

Talk about people, situations, what they see and do, what is in and out, and how success is recognised. Keep frameworks, APIs, schemas, estimates and test commands out of the conversation and the spec. If the user brings a technical idea, ask what outcome it serves and record the outcome.

## Steps

1. **Reflect back** in 2 to 4 sentences: the problem, who benefits, the change wanted, the biggest unknown. Read the product context first, if it exists: `.ai-work/project/context.md` and the project docs' overview and flows. If the request mixes unrelated tasks, agree which one this is.
2. **Ask what changes the outcome,** most important first, 1 to 3 questions a turn, with concrete options. Use [the question lenses](references/product-question-lenses.md) to find gaps, and raise only those that matter here. Challenge an oversized scope or a weak assumption, say the product consequence, and let the user choose. Your suggestion isn't a decision until the user agrees.
3. **Write as you go:** update the spec after each answer.
4. **Clarify pass.** Before Ready, read the spec as someone who must build from it, and hunt for ambiguity: a criterion two people would judge differently, a missing unhappy path, an undefined word, a number without a unit. Resolve each one or record it as an open point.
5. **Ready when** the scope is coherent, the non-goals are written, every acceptance criterion (`AC-01`…) is observable by a non-engineer, no decision is still needed, and nothing technical slipped in. The spec says only what was agreed.

## Medium tasks

No separate file. The same content goes in 5 to 10 lines at the top of the plan, and `plan` writes them. Use this skill there only if the user wants the conversation.

## Never

Invent approval, deadlines, numbers, roles or business rules. Silence isn't agreement.
