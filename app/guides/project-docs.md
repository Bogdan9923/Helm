# Maintained project documentation

A small, living knowledge base that saves agents from rediscovering the project on every task. It lives in `project-agentic-documentation/` (or the folder named in `.ai-work/project/README.md`). It describes **what the system does and why**. It never holds copies of code.

## Layout

```text
project-agentic-documentation/
  README.md              short index: topic → page or original doc → source anchors; coverage gaps
  overview.md            purpose, users, terms, current product behaviour, boundaries
  architecture.md        components, how they connect, data/state ownership, constraints
  sources.md             which existing docs were analysed, what was kept, conflicts
  components/<name>.md   only for substantial components
  flows/<name>.md        only for important cross-component flows
  decisions/README.md    decision index: ID, title, scope, state, link
  decisions/DEC-0001-<name>.md
```

Page formats are in `.ai-rules/templates/project-docs.md`. Create component, flow and decision pages only when there's real content for them. Never create empty scaffolding.

## Reading

1. Read `README.md`, then only the pages relevant to the task.
2. Follow their source anchors (file paths, symbols) and check the claims you rely on against the actual code. Docs can be stale. If docs and code disagree, say so and don't silently trust either.
3. If the docs are missing or thin, work from the code. That alone doesn't block a task.

## Writing what the system does

- Describe responsibilities, contracts, data meaning, state, failure behaviour and constraints. File paths and symbol names are anchors. Code listings, pseudocode, log dumps and secrets don't belong here.
- Keep **current behaviour** separate from **planned behaviour**. A plan isn't implemented until the code shows it.
- Give each substantive page a header with: scope, coverage (`current`, `partial` or `needs review`), the date evidence was checked, and the anchors it's based on.
- Keep existing project docs where they are. Summarise them and link to the original.
- Diagrams (Mermaid) are welcome when they clarify connections. Keep their labels consistent with the prose.

## Decisions and their delivery state

Record choices that affect product boundaries, visible behaviour, contracts, component responsibilities, data ownership, security, significant dependencies or meaningful trade-offs. Skip routine edits.

Each record holds: context, the choice, why it was made, the alternatives considered, consequences, who decided and when, the originating task, and the affected pages. Each record has one **delivery state**:

| State | Meaning |
| --- | --- |
| **Settled — not yet implemented** | Decided in refine or plan; the code doesn't reflect it yet |
| **Partially implemented** | Some parts exist; say which, and which remain |
| **Implemented** | Visible in the saved code, with evidence |
| **Changed** | Replaced by a later decision; link it and keep the old reasoning |
| **Deleted** | Withdrawn; record why, who withdrew it, and any leftover code |

## Who writes what

| Skill | Writes to the docs |
| --- | --- |
| refine, plan | New settled decisions as *Settled — not yet implemented*. Leave current-behaviour pages alone. |
| implement (and any agent changing code or assets) | Updates affected pages to match the saved result, and moves relevant decisions to Implemented, Partially implemented, Changed or Deleted, with evidence. |
| review, debug | Nothing. Report documentation drift in their own output file. |

Check whether a change affects the documented model. If it doesn't, don't touch the docs. A tiny edit that completes a recorded decision still updates that decision's state.

Before writing, read the current page and keep other people's edits. Assign decision IDs against the current index. When several agents work at once, one coordinator owns the shared index.
