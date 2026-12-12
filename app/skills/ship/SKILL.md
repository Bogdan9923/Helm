---
name: ship
description: Prepares a release without deploying it, covering what is in it, the version by the project's own scheme, a changelog and release notes written for users with breaking changes first, a checklist with real results on the release commit, and the commit, pull request and tag text. Commits, tags or pushes only as far as the profile and the user allow. Use when work is reviewed and ready to go out. Not for putting it on servers (use deploy).
metadata:
  version: "1.0.0"
---

# Ship

Make a release people can trust. Output: `tasks/<task>/release.md`, from [the template](assets/release.md), plus the project's own changelog and version files. **Deploy nothing.** Sizes, stops, files and words: `.ai-rules/guides/workflow.md`.

## 1. What is in it

- Collect the changes since the last release: `git log <last tag>..HEAD`, merged pull requests, the documents in `tasks/`. Check `git status`: uncommitted work is not in the release.
- Each change is user-facing, internal, or a fix, with its task ID. An open review finding is a blocker. If the project keeps reviews (`tasks/*/review.md`, pull-request reviews) and a change has none, say so; a missing review alone doesn't block.
- **Breaking changes:** anything that changes a public contract, a command, a config name, stored data or a default. Each needs its upgrade step.

## 2. Version and notes

- Find the project's scheme (semantic versions, dates, a `VERSION` file, the package manifest) and follow it. Breaking changes raise the major part under semver. Don't invent a scheme; ask when none exists.
- **Changelog** in the project's format (often Keep a Changelog: Added, Changed, Fixed, Removed, Security). Generate it from fragments or commits where the project does, then edit for readers.
- **Release notes** for users: breaking changes and upgrade steps first, then what's new in their words, then fixes. No internal task names.

## 3. Checklist on the release commit

Run each item and record the real result, never "assumed": tests and build; migrations apply on a copy and roll back; configuration and its documented defaults; dependency audit and a secret scan with the project's tools; docs updated (`document`); feature flags in their intended state. An item that can't run here is "not run", with why. Any failure stops the release.

## 4. Hand over

- Write the commit message, the pull request text and the tag name and message into `release.md`.
- Commit, tag or push only as your profile allows and the user asked. Never move or delete an existing tag.
- Write the rollout note for `deploy`: flags, migration order, what to watch.

## Finish

Status Ready when the checklist passes and nothing blocks. In chat: the version, the breaking changes, the checklist result, the path, and the next stage, usually `deploy`.
