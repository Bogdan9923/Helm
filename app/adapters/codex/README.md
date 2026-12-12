# Codex adapter

Installed by `python3 scripts/install.py --project <folder> --client codex --profile <profile>`.

| What | Where | Notes |
| --- | --- | --- |
| Rules | `AGENTS.md`, inside the `ai-rules:begin/end` block | The core and the profile are inlined, so Codex loads them automatically. Codex's default limit for combined project instructions is 32 KiB; the block is 7–9 KiB depending on the profile. An `AGENTS.override.md` in the same folder takes precedence over `AGENTS.md`. |
| Skills | `.agents/skills/<name>/SKILL.md` | Codex's project-local skill folder. Each skill has `agents/openai.yaml` UI metadata. |
| Enforcement | `.codex/config.toml` | Applied only for **trusted** projects. If the file already exists, the installer leaves it alone and writes `config.ai-rules.<profile>.toml` next to it for you to merge. |

| Profile | `sandbox_mode` | `approval_policy` | network |
| --- | --- | --- | --- |
| beginner | `workspace-write` | `on-request` | off |
| standard | `workspace-write` | `on-request` | off |
| strict | `workspace-write` | `on-request` | off |

The sandbox enforces "write only inside the project" and "no network for commands". The approval policy decides when Codex asks you. Strict used `untrusted` until 2026-11-09, but Codex 0.166.0 refuses to load a config that sets it.

**The strict allowlist, `.ai-rules/permissions.json`:**
- **By default** the agent follows it as an instruction.
- **With `--native-permissions`** (preview), the installer turns it into a Codex permission profile instead: `default_permissions = "ai-rules-strict"`, with `[permissions.ai-rules-strict.filesystem]` entries for each granted path. The profile keeps `.git`, `.codex`, `.claude`, `.agents` and `.ai-rules` read-only, and denies the usual secret files. Generator: `scripts/native_permissions.py`.
- **Profiles and `sandbox_mode` are mutually exclusive.** If any loaded config sets `sandbox_mode`, for example your `~/.codex/config.toml`, Codex silently ignores the profile; the installer warns you if it finds one.
- **The runner** doesn't pass `--sandbox` for such projects.
- **Profiles are beta.** On Windows, the unelevated sandbox refuses policies it can't enforce. If Codex stops running commands, reinstall without the flag.

To install globally for every project instead, merge the block into `~/.codex/AGENTS.md` and copy the skills to your user skill folder by hand. Try it on one project first.

Sources checked 2026-11-04: see `maintainer/SOURCES.md`.
