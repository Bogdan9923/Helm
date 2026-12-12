# Adapters

The rules in `core/` and the skills in `skills/` don't depend on any one client. An adapter tells `scripts/install.py` how one client loads them:

| File | Purpose |
| --- | --- |
| `block.md` | The managed block added to the client's instruction file. `{{CORE}}`, `{{PROFILE_RULES}}`, `{{PROFILE}}` and `{{VERSION}}` are filled in at install time. |
| native settings per profile | The client's own sandbox and permission settings, which *enforce* what the rules describe |

Supported today:

| Client | Instruction file | Skills folder | Enforcement |
| --- | --- | --- | --- |
| [Codex](codex/README.md) | `AGENTS.md` (core and profile inlined) | `.agents/skills/` | `.codex/config.toml`: `sandbox_mode`, `approval_policy`, network off |
| [Claude Code](claude-code/README.md) | `CLAUDE.md` (`@` imports) | `.claude/skills/` | `.claude/settings.json`: `permissions.defaultMode`, `allow`, `ask`, `deny` |

## Adding a client

1. Create `adapters/<client>/block.md` and one settings file per profile.
2. Add the client to `SKILL_DIRS`, `INSTRUCTION_FILES` and the settings branch in `scripts/install.py`.
3. Check the client's current documentation for instruction loading, skill discovery and permission settings, and record the date in `maintainer/SOURCES.md`.
4. Run `python3 scripts/check.py` and an eval pass (`evals/README.md`) with the new client.
