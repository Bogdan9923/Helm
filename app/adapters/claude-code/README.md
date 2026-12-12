# Claude Code adapter

Installed by `python3 scripts/install.py --project <folder> --client claude-code --profile <profile>`.

| What | Where | Notes |
| --- | --- | --- |
| Rules | `CLAUDE.md`, inside the `ai-rules:begin/end` block | It uses `@.ai-rules/core/CORE.md` and `@.ai-rules/core/profiles/<profile>.md` imports, which Claude Code loads automatically. |
| Skills | `.claude/skills/<name>/SKILL.md` | Discovered automatically; invoked by description or with `/<name>`. |
| Enforcement | `.claude/settings.json` | Merged into any existing file: your rules are kept, ours are added, and `defaultMode` is set only if you haven't set one. The installer records exactly what it added, so reinstalling or uninstalling removes only those entries. |

| Profile | `defaultMode` | Always allowed | Asks first | Denied |
| --- | --- | --- | --- | --- |
| beginner | `acceptEdits` | read-only git, branch, add, commit | amend, push, pull, fetch, reset --hard, rebase, merge, clean, rm -rf | reading .env and key files |
| standard | `acceptEdits` | read-only git, fetch, branch | commit, amend, pull, push, reset --hard, rebase, merge, clean, rm -rf | key files, force-push |
| strict | `default` | read-only git | commit, branch switching, and every remote, rebase, reset, amend, stash and `gh` command, so an approved HARD-003 sequence can actually run | key files |

**Strict allowlist natively (preview, `--native-permissions`).** The installer adds rules generated from `.ai-rules/permissions.json` to the strict settings:
- `permissions.blockReadsOutsideWorkingDirectories: true` fences reads outside the working directories.
- `additionalDirectories` adds granted folders outside the project.
- `Read()` / `Edit()` deny rules cover narrower entries, and `Edit(/.ai-rules/**)` is denied.
- **What's not covered:** these rules bind Claude's own tools and the file commands it recognises in Bash, not arbitrary programs, so use the sandbox below for operating-system isolation. Single files outside the project and `execute` grants can't be expressed; the installer lists them.
- Like every rule the installer adds, they're recorded and removed again on reinstall or uninstall.

On macOS, Linux and WSL2 you can also turn on Claude Code's Bash sandbox (`"sandbox": {"enabled": true}` or `/sandbox`), which adds operating-system isolation.

Sources checked 2026-11-04: see `maintainer/SOURCES.md`.
