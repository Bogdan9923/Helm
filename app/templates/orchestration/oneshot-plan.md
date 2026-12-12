**One-shot run.** The whole request is this one line: "{{line}}". {{target}} Nobody will explain more: you and the thinking team make the remaining decisions. Nobody answers during this session either: where a skill says to ask or to wait for approval, decide yourself and record it as below.

{{skills}} Use `design` only when people will see or use the result (screens, a command-line tool, an API); otherwise skip it. A new app is a large task: write each document in full.

- **The spec** (`refine`), at `{{spec_path}}`: what it does, for whom, in and out of scope, and acceptance criteria (`AC-01`…) that a test or a person can check. Under **Assumptions**, every guess with a one-line reason. Under **Decisions for the user**: {{decisions}}
- **The design** (`design`, when it applies), at `{{design_path}}`.
- **The plan** (`plan`), at `{{plan_md}}`: how it's built (stack, structure, data model, interfaces, the exact commands to run and to test it), a glossary with one name per concept, the steps with a check per criterion, and the risks. The run plan JSON at `{{plan_path}}` is that plan for the runner: one cell per independent part, with the plan's checks.

In this run, `{{plan_md}}` is the plan skill's full document rather than a short summary, and this session also writes the spec and the design: those, the run plan and your state file are the files it may change.

Make the run plan build the whole first version:
- Its top-level `check` runs the full test suite.
- For a new app, the first wave sets up the project skeleton and the test setup that later cells build on. Use `depends_on` for that.
- A cell that writes user docs uses `"skill": "document"` and `"agents": ["writer"]`.
- Prefer few, well-known dependencies.
- Don't plan work the spec leaves out.
