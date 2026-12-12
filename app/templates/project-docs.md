# Project documentation page formats

Use these with `.ai-rules/guides/project-docs.md`. Fill pages with real, checked content. Leave out any field that doesn't apply.

## Page header (every substantive page)

```markdown
**Scope:** <component / area / flow>
**Coverage:** current | partial | needs review — <gaps>
**Evidence checked:** <date>, <commit or state>, <inspected | executed | rendered | declared>
**Based on:** <paths, symbols, tests, original docs>
```

## README.md — index

````markdown
# <Project> — agent documentation

Read this index, then only the pages you need. Check claims against the code before relying on them.
Current behaviour and planned changes are kept apart. Decision states live in decisions/README.md.

| Topic | Purpose | Page or original doc | Source anchors |
| --- | --- | --- | --- |

**Known gaps:** <what isn't covered yet>
````

## overview.md

Purpose, users, key terms, what the product does today, boundaries and exclusions, and stable product constraints. Link to the original product docs. Planned changes link to their decisions.

## architecture.md

Major components and what each owns, how they connect (a small Mermaid diagram if it helps), data and state ownership, external services and pipelines, and constraints that affect changes. Small projects can describe components here instead of in separate pages.

## components/<name>.md

Purpose and exclusions; entry anchors; responsibilities; inputs and outputs and their meaning; owned state; collaborators; failure behaviour and invariants; related decisions; how to test it; known limits.

## flows/<name>.md

Trigger and outcome, participants, the steps across components, state changes, failure paths, and how to verify it. A sequence diagram can replace prose.

## sources.md

One entry per analysed document: path or URL, what was read, date, what was kept and where it went, and any conflicts. Also list docs that were seen but not analysed.

## decisions/README.md

| ID | Decision | Scope | State | Link |
| --- | --- | --- | --- | --- |

## decisions/DEC-0001-<name>.md

```markdown
# DEC-0001 — <title>

**State:** Settled — not yet implemented | Partially implemented | Implemented | Changed (→ DEC-xxxx) | Deleted
**Decided by / date:** <user or delegated choice, date> · **From task:** <link>
**Affects:** <pages / components>

## Context
## Decision
## Why (and alternatives considered)
## Consequences
## Implementation evidence / what remains
```
