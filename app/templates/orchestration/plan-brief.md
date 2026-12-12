**Plan an army run; don't implement anything.** Write the run plan to `{{plan_path}}`, plus a short readable summary in `{{plan_md}}`. Change no other project files apart from your state file.

**Goal:** {{goal}}

{{council}}
Read enough of the project to split the goal into **2–6 cells** that can be built in parallel without talking to each other. Work through three perspectives in turn:
1. **Decomposer:** find independent parts with clear file boundaries.
2. **Contract designer:** define the interfaces between parts (names, signatures, data shapes), so each cell builds against the same contract.
3. **Skeptic:** look for hidden coupling, shared files, steps that must come first, and checks that share a port, database, device or fixed path; fix the split, add `depends_on`, or mark the cell `exclusive`.

The plan is JSON with exactly this shape:

```json
{"version": 1, "goal": "…", "conventions": "style and patterns every cell follows, then Glossary: term = meaning; …",
 "check": "command that proves the combined result works, run in the project",
 "max_parallel": 3,
 "cells": [{"id": "short-id", "title": "Tests and assets", "summary": "one plain sentence for the user",
            "objective": "what this cell delivers, testable",
            "owns": ["src/feature/**", "tests/test_feature.py"],
            "reads": ["src/shared.py"], "contracts": "interfaces this cell keeps or provides",
            "providers": {{providers}}, "check": "command that proves this cell's part works",
            "effort": {"plan": "medium", "build": "low"}, "effort_reason": "why this level fits the work",
            "agents": ["explorer", "implementer", "reviewer"], "skill": "implement", "depends_on": [], "exclusive": false}]}
```

Rules:
- `title` (at most 40 characters) and `summary` (one sentence, at most 200) are what the user sees: plain words about what the cell does for them, such as "Tests and assets" and "Writes the page's tests, its images and the README." No paths, globs or ids.
- `agents` are the helpers this cell's session may start, chosen for its job. Cells differ: `explorer` (searching and reading a lot), `implementer` (making described changes), `writer` (documentation pages; a docs cell is `["writer"]`), `reviewer` (an independent check; for hard work it becomes two reviewers who debate). A cell that only reviews has no implementer, and a small cell needs none (`[]`).
- `skill` is the workflow skill the cell works with: `implement` (the default) or `document` for a cell that writes user or operator docs (with `"agents": ["writer"]`).
- End `conventions` with a short glossary: one name for each concept that more than one cell touches (types, endpoints, fields, events), so parallel cells never name the same thing differently.
- `owns` globs of different cells must never overlap. Each owned file belongs to exactly one cell. Put shared files in one cell, and make the others depend on it.
- Paths are relative and use `/`. `**` matches across folders, `*` and `?` within one name, and a plain folder path such as `src/api` owns everything inside it. Never own anything in `.git/`, `.agents/`, `.codex/`, `.claude/` or `.ai-work/`, or the whole project.
- Only use `depends_on` when a cell truly needs another cell's files; dependent cells run in a later wave and see the merged result.
- Allowed providers: {{providers}}.
- A cell `check` must pass inside that cell alone, so it can't depend on files other cells own.
- Cells run at the same time. Each gets its own temp folder (`TMPDIR`, `TMP`, `TEMP`) and the variables `AI_RULES_CELL` and `AI_RULES_RUN`. Set `"exclusive": true` when a cell's check needs something nothing else may use meanwhile, such as a fixed port, a real database or a device: it then runs alone.
- **Effort:** {{effort_rule}} Use one level for the cell, or separate levels for its first session (`plan`) and later sessions (`build`), and say why in `effort_reason`:
  - **min:** trivial and mechanical, such as typos, wording, formatting, comments or simple renames.
  - **low:** a clear target, such as refactors covered by tests, moving code, docs, config, tests for existing behaviour, or a one-file fix with a known cause.
  - **medium:** a feature inside existing patterns, several related files, or a bug whose cause must be found.
  - **high:** architecture and shared contracts, data models and migrations, security, concurrency, or performance-critical code.
  - **max:** the hardest problems, such as novel algorithms, deep debugging across systems, large redesigns, or work a `high` session already failed at. It's the most expensive; choose it only when the work is this hard.
  - A plan step above the build step (for example `{"plan": "medium", "build": "low"}`) lets a stronger session write the steps and a cheaper one carry them out.

The runner validates the plan with `{{check_cmd}}`; in PowerShell, put `& ` in front. Fix every error it reports.
