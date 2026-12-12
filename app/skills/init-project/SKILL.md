---
name: init-project
description: Prepare an existing or new project for agent work. Inspects the codebase, builds the maintained project documentation, interviews the owner, researches practices for this stack, and writes concise project rules (real build/test commands, conventions, boundaries) that every skill then uses. Use once per project, or to refresh after big changes.
metadata:
  version: "1.0.0"
---

# Init project

Give future agents a head start on this project: an accurate map, the real commands and the owner's intent. The steps run in order: **discover → document → interview → research → write rules → verify**. This usually spans a conversation with the owner. Save progress at each step so it can resume.

If `.helm/core/CORE.md` isn't already in your context, read it first.

## Boundaries

- Work only inside the project root the user named. If the current folder could be the wrong one (a parent workspace, the rules package itself, a subproject), ask.
- Don't do feature work, install dependencies, run unreviewed scripts or change global settings. Running a build or tests is fine only if the owner agrees and you've checked what the command touches.
- Keep the existing docs where they are. Summarise them and link to them.

## 1. Discover

List the whole project tree, including hidden folders, but don't read secrets or dump binaries. Then read what matters:

- manifests, lockfiles, build and CI config, entry points
- the main source folders, tests and fixtures
- asset pipelines, existing docs, and agent instructions (`AGENTS.md`, `CLAUDE.md`)

Determine the stack and versions, the architecture, the subprojects, and the build, test and lint commands, with the file each comes from. A command found in config is *discovered*, not *verified*. Record which areas you didn't examine.

## 2. Document

Create `project-agentic-documentation/` (or the existing equivalent) as described in `.helm/guides/project-docs.md`, using `.helm/templates/project-docs.md`. Write real content as you go, not empty pages:

- `README.md` (index plus coverage)
- `overview.md`
- `architecture.md`
- `sources.md`

Add component, flow and decision pages only where there's substance. Mark coverage honestly: partial is fine.

## 3. Interview the owner

Summarise what you found in a few lines, then ask about what the code can't tell you: purpose, users, current stage, goals, constraints, how they like to work, and what agents may or may not change. Ask in small batches, make the questions concrete with what you observed, and don't ask what's already answered.

Save the answers in `.ai-work/project/context.md`. Record settled product or system choices as decisions. New intent is **Settled — not yet implemented**. Don't start broad research until the essential answers are in; save your progress and wait. If the owner wants to skip the interview, record that, and the assumptions you'll make.

## 4. Research

Form 2–5 focused questions from the stack, the project's stage and the owner's goals. For example: "testing conventions for <framework> <version>", or "known pitfalls when agents edit <tool> projects". If subagents are available, give each one question, a short summary of the project with no private details, and a required answer format: claim, source URL and date, applicability. Otherwise research them yourself. Use current primary sources. Compare advice with what the project actually does. Don't propose a stack migration nobody asked for.

Save the findings in `.ai-work/project/research.md`. If web access isn't available, say so and continue with the labelled limitation.

## 5. Write the project rules

Create these files:

- **`.ai-work/project/README.md`:** short index pointing to context, rules, research, the docs folder (`documentation_root`), task documents (`tasks/`) and task state (`tasks/`).
- **`.ai-work/project/rules.md`:** concise rules, each of the form *when → do → how to check*. Include:
  - the exact build, test and lint commands and their status (verified or discovered)
  - conventions to follow
  - files or areas not to touch
  - asset and pipeline rules
  - the owner's preferences

  Ground each rule in evidence, an owner answer or research. Keep it under about 600 words. The skills read this file, so put project specifics here, not in copies of the skills.

Then add a short block to the project's agent instruction file: `AGENTS.md` for Codex or `CLAUDE.md` for Claude Code. Use [the block](assets/project-block.md) and keep the existing content. If the file already has an older block between `<!-- ai-rules:project:begin -->` and `<!-- ai-rules:project:end -->`, replace that one. Check for override files (for Codex, `AGENTS.override.md` takes precedence).

## 6. Verify and hand off

Check:

- every link resolves
- the commands in `rules.md` match the real config
- the docs keep current and planned behaviour apart
- the instruction block is in the file the client actually loads

If the owner allowed it, run the build or tests once and mark those commands *verified*. Report:

- what you found
- what the owner clarified
- the research you applied
- the files created
- coverage gaps
- the next step

On a rerun, compare with the previous state and update only what changed. Keep human edits.
