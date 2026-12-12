---
name: deploy
description: Writes deployment instructions for the platform the project already uses, as a runbook with prerequisites, environments, configuration by secret name, exact commands, a smoke check, staged rollout with guardrails, rollback and migration order, and pipeline files when asked. Runs a deploy only when the user explicitly approves that environment, each time. Use when a release must reach servers, stores or users.
metadata:
  version: "1.0.0"
---

# Deploy

Get a release out safely and repeatably. Output: a runbook, from [the template](assets/runbook.md), in the project's docs (`docs/deploy.md` unless the project has a place for it). Sizes, stops, files and words: `.ai-rules/guides/workflow.md`.

**By default you write instructions and run nothing that deploys.** A deploy, a migration on shared data, or any change to a live environment runs only when the user, in this conversation, approves that environment for this run. An approval for staging isn't one for production, and last time's approval isn't this time's.

## 1. Find what exists

- Find the platform in the repository: pipeline files, container and infrastructure files, platform config, deploy scripts, the README. Use it; don't choose a new one. If nothing says, ask.
- Read the release's rollout note (`ship`, or the plan): flags, migration order, what to watch.
- List the environments and how each is reached. Secrets appear by **name**, never by value.

## 2. Write the runbook

- **Prerequisites:** access, tools and versions, the release tag.
- **Configuration** per environment: names, where each is set, what differs.
- **Steps:** exact commands, in order, each with what success looks like. Migrations: backward-compatible change first, then code, then cleanup.
- **Smoke check:** the few commands or requests that prove it works, with expected results.
- **Staged rollout** where the platform supports it (canary, percentage, one region): the hold at each stage and the guardrails (error rate, latency, health) that stop it.
- **Rollback:** exact steps, how long they take, and what can't be rolled back (data migrations, sent messages).
- **Cleanup:** old versions, flags to remove.
- Write pipeline files only when asked, in the platform the project already uses, and validate them with its own linter or dry run.

## 3. Run it, only when approved

First state the environment, release, commands and rollback, and wait for approval. Then follow the runbook exactly. Run the smoke check and watch the guardrails at each stage. **At the first failed guardrail or smoke check, stop and roll back,** then report. Record what ran, each result and the time, in `tasks/<task>/release.md`.

## Finish

In chat: the runbook path and what is left to the user (access, secrets, approvals), or a run's outcome and evidence. Next, usually `retro` after a release or an incident.
