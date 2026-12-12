---
name: first-run-setup
description: Install or reconfigure the ai-rules package for a project. Asks which project, which agent (Codex or Claude Code) and which profile (beginner, standard or strict), previews the changes, then runs the installer. Use when the user wants to set up, change the profile of, move or remove ai-rules.
metadata:
  version: "1.0.0"
---

# First-run setup

Set up ai-rules for the user with as few questions as possible. The deterministic installer does the work (`scripts/install.py` in the package). Your job is to choose the right options and explain them.

## 1. Find the package and the project

- **Package:** the folder that contains `scripts/install.py` and `core/CORE.md`. If you were pointed at this skill inside an installed project (`.agents/skills/` or `.claude/skills/`), ask where the package itself lives.
- **Project:** the folder the user wants agents to work in. Never install into the package folder itself. If the user doesn't say, ask; suggest the current folder if it looks like a project.

## 2. Ask three things, with defaults

Ask in one message, with the recommended default for each:

1. **Agent:** Codex or Claude Code (or both)? Use the one you're running in as the default.
2. **Profile:**
   - **beginner**: the agent explains in plain language, asks only about preferences, and makes local git checkpoints so everything can be undone.
   - **standard** (recommended): the agent gets on with the work, asks about consequential choices and asks before committing or pushing.
   - **strict**: an explicit file allowlist, no git commits or remote access without approval of exact commands, and an "ask on any doubt" rule.
3. **Strict only:** which folders may agents read, write, edit, delete in or execute from? The project folder is granted by default; everything else is denied. Record the answers per operation; a bare path isn't an answer for all five.

If the user says "just use the defaults", use: the current agent, standard, the current folder.

## 3. Preview, then install

Find a Python 3.8+ interpreter (`python3 --version` or `py -3 --version`). If none is available, explain that Python is needed and stop. Don't install it without permission.

Run a dry run first and show the user the summary of what would change:

```sh
python3 <package>/scripts/install.py --project <project> --client <codex|claude-code|both> --profile <profile> --dry-run
```

If the user agrees, run it again without `--dry-run`. For strict, record exactly the grants the user stated in this conversation in `<project>/.ai-rules/permissions.json`, using the format of `config/permissions.default.json`. That counts as the user's change. Read the file back to them.

## 4. Finish

Tell the user:

- what was installed, and where
- any NOTE lines from the installer, such as an existing settings file that was kept, or Codex needing to trust the project
- to start a **new** agent session in the project folder so the rules load
- how to undo: run the same command with `--uninstall`
- the suggested next step: run `init-project` so agents learn this project's commands and conventions

To change the profile or client later, rerun the installer with the new options. To remove ai-rules, use `--uninstall`. It removes everything the installer added, including only the settings entries it added, and saves any strict permissions as `ai-rules-permissions.backup.json`.
