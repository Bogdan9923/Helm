---
name: design
description: Designs what a person meets when a change reaches them, for screens, flows, wording and states, or for a command-line tool's commands and messages, or a service's API as its clients see it. Reuses the project's existing components and conventions and builds a mock-up only when it settles a question. Use after the spec and before the plan when something user-facing changes. Not for internal structure (use plan).
metadata:
  version: "1.0.0"
---

# Design

Decide what people see, do and read. Output: `tasks/<task>/design.md`, from [the template](assets/design.md). Sizes, stops, files and words: `.ai-rules/guides/workflow.md`. **Skip it** when nothing user-facing changes, and say so.

## 1. Start from what exists

- Read the spec and its criteria (`AC-…`). A design without a Ready spec, or a Medium task's short spec, starts with `refine`.
- Inventory what the project already has: components, styles and tokens, layouts, wording and tone, command names and flags, error formats, API conventions. Reuse them. A new pattern needs a reason the old one can't serve.
- Identify the surface: screens, a command-line tool, or an API. The steps below apply to each.

## 2. Design the flows

- **Flows:** for each criterion, the path a person takes, from where they start to the result. Note entry points and how they leave or undo.
- **States:** every screen or command has its empty, loading, error and success state, and the edges the spec names (no permission, nothing found, too much data, offline). An API has its responses and error bodies.
- **Wording:** the real text, in the project's tone: labels, buttons, messages, errors and help. An error says what happened and what to do next.
- **Basics:** keyboard use and visible focus, contrast, readable text size, labels for controls, and a layout that holds on small screens. For a tool: `--help`, exit codes, and output that scripts can read.
- Tie each flow and state to the criteria it serves. A criterion no design element covers is a gap; raise it.

## 3. Settle questions

- Build a mock-up only when a question can't be settled in words: two layouts to compare, a flow nobody can picture. Use the project's own components where you can, in `.ai-work/scratch/<task-id>/`. Show it, and record what it decided.
- Put choices the user must make in Open points with a recommendation. Don't pick a visual style the project doesn't already have without asking.

## Finish

Status Ready when every criterion has its flow and states and no decision blocks. In chat: the path, the two or three choices that matter, and the next stage, usually `plan`. The plan builds from this design; changes to it come back here.
