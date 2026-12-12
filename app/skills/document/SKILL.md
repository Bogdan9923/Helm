---
name: document
description: Writes and updates documentation for the people who use or run a product, such as tutorials, how-to guides, reference and explanations, READMEs and upgrade notes. Runs every command and sample before writing it down, takes reference from the source where it can, follows the project's own docs tool, and leaves a map of what exists and what is missing. Not for agent-facing project docs (implement keeps those).
metadata:
  version: "1.0.0"
---

# Document

Write docs people can follow and trust. Output: pages in the project's docs folder, and a map, `docs-map.md`, from [the template](assets/docs-map.md), next to them. Sizes, stops, files and words: `.ai-rules/guides/workflow.md`. Style: `.ai-rules/guides/writing.md`.

## 1. Know the reader and what exists

- Who reads this (a new user, someone doing one job, an operator, an integrator), and what do they know?
- Inventory the existing docs: README, the docs folder and its tool (MkDocs, Docusaurus, Sphinx, plain Markdown), help text, changelog. Follow that tool's structure and conventions; don't introduce a second one.
- Read the spec, design and plan for the change, and the code as it now is. Docs describe what the product does.

## 2. One kind per page

| Kind | For | Shape |
| --- | --- | --- |
| Tutorial | Learning, first success | One path, every step works, no choices |
| How-to | One job, done by someone who knows the basics | Goal, prerequisites, steps, result |
| Reference | Looking something up | Complete, exact, ordered like the product |
| Explanation | Understanding why | Context, trade-offs, no steps |

A page that mixes kinds gets split, or links to the other kind. Reference comes from the source where a generator exists (API docs, `--help`, schemas); otherwise check each entry against the code.

## 3. Write, then prove it

- **Run every command and sample** on the current version before it goes in, in `.ai-work/scratch/<task-id>/` when it creates files or data. Paste real output. A sample you couldn't run is marked as not run, with why.
- Exact names, versions, paths and defaults, taken from the code. Secrets appear by name only.
- Breaking changes and upgrade steps go first, where readers look before upgrading.
- Link pages instead of repeating them. Render the docs with the project's tool when it has one, and fix broken links.

## Finish

Update `docs-map.md`: each page with its kind, reader and the version it was checked on, and the gaps (features without docs, pages that are stale). Status Done when the pages are written and checked. In chat: the pages changed, what you ran to check them, and the largest gap left.
