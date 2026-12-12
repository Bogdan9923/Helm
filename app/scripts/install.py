#!/usr/bin/env python3
"""Install Helm into a project (standard library only, Python 3.8+).

Examples:
  python scripts/install.py --project ~/code/myapp
  python scripts/install.py --project ~/code/myapp --client claude-code --profile beginner
  python scripts/install.py --project ~/code/myapp --dry-run
  python scripts/install.py --project ~/code/myapp --uninstall

What it does (all inside the project folder; nothing global):
  1. copies core/, guides/, templates/ to <project>/.helm/
  2. copies the skills to the client's skill folder
     (Codex: .agents/skills/, Claude Code: .claude/skills/)
  3. adds a managed block to AGENTS.md (Codex) and/or CLAUDE.md (Claude Code)
  4. writes the client's native permission settings for the profile
     (.codex/config.toml or .claude/settings.json); your own settings are kept
  --uninstall removes everything above, including only the settings it added
  5. strict profile only: writes .helm/permissions.json
  6. creates .ai-work/ (agents' writable work folder) with a .gitignore for scratch and run records
  7. adds subagents for your own sessions: helm-explorer (cheapest model, read-only search),
     helm-implementer and helm-reviewer, plus the reviewer's stronger form for hard work, the
     review skill's two debating reviewers helm-critic and helm-conservative (your session's
     model), in .claude/agents/ (Claude Code)
     and/or .codex/agents/ (Codex). Files you edited or wrote yourself are never replaced or removed.
     --no-subagents leaves them out.
  8. strict profile with --native-permissions (opt-in, preview): maps .helm/permissions.json onto each
     client's own enforcement, a Codex permission profile and Claude Code Read/Edit rules
     (scripts/native_permissions.py). Rerun the installer after you change permissions.json.
  9. --toggles FILE (written by the web app, scripts/catalog.py): leaves switched-off rules and skills out of
     the project's copy and adds the user's own rules (.helm/user-rules.md) and skills. It is kept as
     .helm/toggles.json, so a later reinstall without --toggles keeps the same choices.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))  # native_permissions.py
PROFILES = ("beginner", "standard", "strict")
CLIENTS = ("codex", "claude-code")
SKILL_DIRS = {"codex": ".agents/skills", "claude-code": ".claude/skills"}
INSTRUCTION_FILES = {"codex": "AGENTS.md", "claude-code": "CLAUDE.md"}
BEGIN, END = "<!-- helm:begin -->", "<!-- helm:end -->"
MARKER = ".helm-managed"
RULES_DIR = ".helm"
# Before W-56 the package was called ai-rules: an install from then is recognised and moved over.
LEGACY_DIR = ".ai-rules"
LEGACY_BEGIN, LEGACY_END = "<!-- ai-rules:begin -->", "<!-- ai-rules:end -->"
LEGACY_MARKER = ".ai-rules-managed"
LEGACY_WORK_GITIGNORE = "# ai-rules work folder\nscratch/\nruns/\nwt/\nrelay-consent.json\n"
# Agents write task files in tasks/ and .ai-work/: Codex's workspace-write sandbox keeps .agents/,
# .codex/ and .git/ read-only. Project rules in .ai-work/project/ are meant to be committed.
WORK_GITIGNORE = "# Helm work folder\nscratch/\nruns/\nwt/\nrelay-consent.json\n"
COPIED_DIRS = ("core", "guides", "templates")
AGENT_DIRS = {"codex": ".codex/agents", "claude-code": ".claude/agents"}
LIST_KEYS = ("allow", "ask", "deny", "additionalDirectories")  # Claude Code `permissions` keys we add to
SCALAR_KEYS = ("defaultMode", "blockReadsOutsideWorkingDirectories")  # set only when absent


class Plan:
    def __init__(self, dry: bool):
        self.dry = dry
        self.log: list[str] = []

    def note(self, msg: str) -> None:
        self.log.append(msg)
        print(("[dry-run] " if self.dry else "") + msg)

    def write(self, path: Path, text: str, what: str) -> None:
        self.note(f"write  {what}: {path}")
        if not self.dry:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")

    def copytree(self, src: Path, dst: Path, what: str) -> None:
        self.note(f"copy   {what}: {dst}")
        if not self.dry:
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)

    def remove(self, path: Path, what: str) -> None:
        self.note(f"remove {what}: {path}")
        if not self.dry:
            if path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()


def version() -> str:
    for line in (PKG / "CHANGELOG.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("## ") and not line.startswith("## Unreleased"):  # the latest released version (W-17: fragments wait in changelog.d/)
            return line[3:].split(" ")[0]
    return "unknown"


def load_local() -> dict:
    path = PKG / "config" / "local.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def skills() -> list[Path]:
    return sorted(p for p in (PKG / "skills").iterdir() if (p / "SKILL.md").exists())


def block_text(client: str, profile: str, toggles: dict | None = None) -> str:
    import catalog
    toggles = toggles or {}
    off = set(toggles.get("disabled") or [])
    template = (PKG / "adapters" / client / "block.md").read_text(encoding="utf-8")
    core = catalog.filter_core((PKG / "core" / "CORE.md").read_text(encoding="utf-8"), off).strip()
    prof = catalog.filter_profile(profile, (PKG / "core" / "profiles" / f"{profile}.md").read_text(encoding="utf-8"),
                                  off).strip()
    text = (template.replace("{{PROFILE}}", profile)
            .replace("{{VERSION}}", version())
            .replace("{{CORE}}", core)
            .replace("{{PROFILE_RULES}}", prof))
    user = catalog.user_rules_text(toggles.get("user_rules") or [])
    styles = [s for s in toggles.get("styles") or [] if catalog.style_text(s)]
    if client == "claude-code":
        extra = ([".helm/user-rules.md"] if user else []) + [f".helm/core/styles/{s}.md" for s in styles]
        if extra:
            text = text.replace(f"@.helm/core/profiles/{profile}.md",
                                f"@.helm/core/profiles/{profile}.md" + "".join(f"\n@{e}" for e in extra))
    else:
        inline = "\n\n".join(([user.strip()] if user else []) + [catalog.style_text(s) for s in styles])
        if inline:
            head, sep, tail = text.rpartition("\n---\n")
            text = f"{head}\n---\n\n{inline}\n{sep}{tail}" if sep else f"{text}\n\n{inline}"
    return f"{BEGIN}\n{text.strip()}\n{END}"


def load_toggles(path: str | None, project: Path) -> dict:
    """--toggles FILE, or the choices kept from the last install; {} when there are none."""
    src = Path(path) if path else project / RULES_DIR / "toggles.json"
    if not path and not src.exists():
        src = project / LEGACY_DIR / "toggles.json"  # kept from an install before the rename (W-56)
    if not src.exists():
        if path:
            raise ValueError(f"no toggles file at {src}")
        return {}
    data = json.loads(src.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("the toggles file must hold a JSON object")
    return data


def managed(skill_dir: Path) -> bool:
    return (skill_dir / MARKER).exists() or (skill_dir / LEGACY_MARKER).exists()


def modern_markers(text: str) -> str:
    """An instruction file from before W-56: its block's ai-rules markers read as Helm's."""
    if LEGACY_BEGIN in text and LEGACY_END in text and BEGIN not in text:
        return text.replace(LEGACY_BEGIN, BEGIN, 1).replace(LEGACY_END, END, 1)
    return text


def migrate_legacy(project: Path, plan: Plan) -> None:
    """Move an install from before W-56 (.ai-rules/) to .helm/, keeping the user's permissions and choices."""
    old, new = project / LEGACY_DIR, project / RULES_DIR
    if old.is_dir() and not new.exists():
        plan.note(f"move   the earlier install's folder: {old} -> {new}")
        if not plan.dry:
            shutil.move(str(old), str(new))


def merge_block(existing: str, block: str) -> str:
    existing = modern_markers(existing)
    if BEGIN in existing and END in existing:
        head, rest = existing.split(BEGIN, 1)
        _, tail = rest.split(END, 1)
        return head + block + tail
    sep = "" if not existing or existing.endswith("\n\n") else ("\n" if existing.endswith("\n") else "\n\n")
    return existing + sep + block + "\n"


def strip_block(existing: str) -> str:
    existing = modern_markers(existing)
    if BEGIN in existing and END in existing:
        head, rest = existing.split(BEGIN, 1)
        _, tail = rest.split(END, 1)
        return (head.rstrip("\n") + "\n" + tail.lstrip("\n")).strip("\n") + "\n"
    return existing


def strip_rules(settings: dict, added: dict) -> dict:
    """Remove the rules (and defaultMode) a previous install added; keep everything else."""
    out = json.loads(json.dumps(settings))
    perms = out.get("permissions", {})
    for key in LIST_KEYS:
        old = set(added.get(key, []))
        kept = [r for r in perms.get(key, []) if r not in old]
        if kept:
            perms[key] = kept
        else:
            perms.pop(key, None)
    for key in SCALAR_KEYS:
        if key in added and perms.get(key) == added[key]:
            perms.pop(key, None)
    if "permissions" in out and not perms:
        out.pop("permissions")
    return out


def add_rules(settings: dict, ours: dict) -> tuple[dict, dict]:
    """Add our rules; return the new settings and a record of exactly what was added."""
    out = json.loads(json.dumps(settings))
    perms = out.setdefault("permissions", {})
    added: dict = {}
    for key in LIST_KEYS:
        current = perms.get(key, [])
        new = [r for r in ours.get(key, []) if r not in current]
        if new:
            perms[key] = current + new
            added[key] = new
    for key in SCALAR_KEYS:
        if key not in perms and key in ours:
            perms[key] = ours[key]
            added[key] = ours[key]
    return out, added


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def agent_files(client: str) -> dict:
    """{file name: text} for the Helm subagents (runner/subagents.py), in the client's own format.
    Interactive sessions have no effort level: the explorer uses the `min` model, the others inherit yours."""
    sys.path.insert(0, str(PKG))
    from runner import effort as ef, subagents as sa
    defs = sa.definitions("codex" if client == "codex" else "claude", sa.levels(None),
                          ef.profiles((load_local().get("relay") or {})))
    out = {}
    for d in defs:
        s = d["settings"]
        if client == "codex":
            lines = [f"name = {json.dumps(d['name'])}", f"description = {json.dumps(d['description'])}",
                     f"developer_instructions = {json.dumps(d['prompt'])}",
                     f"sandbox_mode = {json.dumps(sa.CODEX_SANDBOX[d['role']])}"]
            if s.get("model"):
                lines.append(f"model = {json.dumps(s['model'])}")
            if s.get("effort"):
                lines.append(f"model_reasoning_effort = {json.dumps(s['effort'])}")
            out[f"{d['name']}.toml"] = "# Installed by Helm. Edit freely: an edited file is never replaced or removed.\n" \
                + "\n".join(lines) + "\n"
        else:
            head = [f"name: {d['name']}", f"description: {json.dumps(d['description'])}"]
            if sa.CLAUDE_TOOLS[d["role"]]:
                head.append("tools: " + ", ".join(sa.CLAUDE_TOOLS[d["role"]]))
            head += [f"{k}: {s[k]}" for k in ("model", "effort") if s.get(k)]
            out[f"{d['name']}.md"] = "---\n" + "\n".join(head) + "\n---\n\n" + d["prompt"]
    return out


def install_agents(project: Path, client: str, previous: dict, record: dict, plan: Plan, force: bool,
                   warnings: list) -> None:
    root = project / AGENT_DIRS[client]
    before = (previous.get("agents") or {}).get(client, {})
    mine = record.setdefault("agents", {}).setdefault(client, {})
    for name, text in agent_files(client).items():
        path, rel = root / name, f"{AGENT_DIRS[client]}/{name}"
        if path.exists():
            current = path.read_text(encoding="utf-8")
            if rel in before and _sha(current) != before[rel] and not force:
                warnings.append(f"kept your edited subagent {rel} (use --force to replace it)")
                continue  # yours now: not recorded, so uninstall leaves it too
            if rel not in before and _sha(current) != _sha(text) and not force:
                warnings.append(f"skipped subagent {rel}: a file you made has that name (use --force to replace it)")
                continue
        plan.write(path, text, f"subagent {name} ({client})")
        mine[rel] = _sha(text)
    for rel, digest in before.items():  # the last install's agents that aren't wanted now (e.g. the ai-rules-* names)
        path = project / rel
        if rel not in mine and path.is_file() and _sha(path.read_text(encoding="utf-8")) == digest:
            plan.remove(path, f"subagent {path.name} ({client}), no longer installed")


def remove_agents(project: Path, client: str, record: dict, plan: Plan) -> None:
    """Remove only the subagent files Helm wrote and nobody changed since."""
    for rel, digest in ((record.get("agents") or {}).get(client) or {}).items():
        path = project / rel
        if path.is_file():
            if _sha(path.read_text(encoding="utf-8")) == digest:
                plan.remove(path, f"subagent {path.name} ({client})")
            else:
                print(f"NOTE: kept {rel}: you changed it after install.")
    if not plan.dry:
        remove_empty(project / AGENT_DIRS[client], plan, project)


def load_record(project: Path) -> dict:
    path = project / RULES_DIR / "installed.json"
    if not path.exists():
        path = project / LEGACY_DIR / "installed.json"  # a dry run or an uninstall before the move
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def remove_empty(path: Path, plan: Plan, project: Path) -> None:
    """Remove path and then its parents while they're empty, never the project folder itself."""
    d = path
    while d != project and project in d.parents and d.is_dir() and not any(d.iterdir()):
        plan.remove(d, "empty folder")
        d = d.parent


def is_our_codex(text: str, record: dict) -> bool:
    """A .codex/config.toml Helm wrote: one of the templates, or the native file this install generated."""
    if bool(record.get("codex_config_sha")) and _sha(text) == record["codex_config_sha"]:
        return True
    if text.startswith("# ai-rules:"):  # a template written before W-56
        text = text.replace("# ai-rules:", "# Helm:", 1)
    return text in codex_templates()


def _native_entries(project: Path, plan: Plan) -> list[dict]:
    """permissions.json as it will be after this install (written just before, or the user's own)."""
    import native_permissions as npm
    target = project / RULES_DIR / "permissions.json"
    if target.exists():
        return npm.load(project)
    local = load_local().get("permissions")
    data = local or json.loads((PKG / "config" / "permissions.default.json").read_text(encoding="utf-8"))
    return data["entries"]  # dry run: the file this install would write


def native_codex(project: Path, plan: Plan, warnings: list) -> str:
    import native_permissions as npm
    text, notes = npm.codex_config(_native_entries(project, plan), project)
    warnings += [f"native permissions (Codex): {n}" for n in notes]
    user_cfg = Path.home() / ".codex" / "config.toml"
    try:
        if user_cfg.exists() and re.search(r"(?m)^\s*sandbox_mode\s*=", user_cfg.read_text(encoding="utf-8")):
            warnings.append(f"native permissions (Codex): {user_cfg} sets sandbox_mode, so Codex ignores the "
                            "permission profile. Remove that line to use it.")
    except OSError:
        pass
    warnings.append("native permissions (Codex): permission profiles are beta. If Codex refuses commands it "
                    "can't sandbox this way (e.g. Windows unelevated), reinstall without --native-permissions.")
    return text


def native_claude(project: Path, ours: dict, warnings: list) -> dict:
    import native_permissions as npm
    extra, notes = npm.claude_rules(_native_entries(project, None), project)
    warnings += [f"native permissions (Claude Code): {n}" for n in notes]
    merged = json.loads(json.dumps(ours))
    for key in LIST_KEYS:
        if extra.get(key):
            merged[key] = merged.get(key, []) + [r for r in extra[key] if r not in merged.get(key, [])]
    for key in SCALAR_KEYS:
        if key in extra:
            merged[key] = extra[key]
    return merged


def codex_templates() -> set[str]:
    return {(PKG / "adapters" / "codex" / f"config.{p}.toml").read_text(encoding="utf-8") for p in PROFILES}


def remove_client(project: Path, client: str, record: dict, plan: Plan) -> None:
    """Undo everything Helm installed for one client."""
    inst = project / INSTRUCTION_FILES[client]
    if inst.exists():
        text = modern_markers(inst.read_text(encoding="utf-8"))
        if BEGIN in text and END in text:
            stripped = strip_block(text)
            if stripped.strip():
                plan.write(inst, stripped, f"rules block removed ({client})")
            else:
                plan.remove(inst, f"{inst.name} (contained only the Helm block)")
    remove_agents(project, client, record, plan)
    skill_root = project / SKILL_DIRS[client]
    if skill_root.exists():
        for d in skill_root.iterdir():
            if managed(d):
                plan.remove(d, f"skill {d.name} ({client})")
        if not plan.dry:
            remove_empty(skill_root, plan, project)
    if client == "codex":
        for pattern in ("config.helm.*.toml", "config.ai-rules.*.toml"):
            for alt in (project / ".codex").glob(pattern):
                plan.remove(alt, "suggested Codex settings")
        cfg = project / ".codex" / "config.toml"
        if cfg.exists() and is_our_codex(cfg.read_text(encoding="utf-8"), record):
            plan.remove(cfg, "Codex settings written by Helm")
        if not plan.dry:
            remove_empty(project / ".codex", plan, project)
    else:
        settings = project / ".claude" / "settings.json"
        added = record.get("claude_settings")
        if settings.exists() and added:
            try:
                cleaned = strip_rules(json.loads(settings.read_text(encoding="utf-8")), added)
            except json.JSONDecodeError:
                print(f"NOTE: {settings} isn't valid JSON; left unchanged.")
            else:
                if cleaned:
                    plan.write(settings, json.dumps(cleaned, indent=2) + "\n", "Claude Code permissions (Helm entries removed)")
                else:
                    plan.remove(settings, "Claude Code settings written by Helm")
        if not plan.dry:
            remove_empty(project / ".claude", plan, project)


def install(project: Path, clients: list[str], profile: str, plan: Plan, force: bool, subagents: bool = True,
            native: bool = False, toggles: dict | None = None) -> int:
    import catalog
    toggles = toggles or {}
    off = set(toggles.get("disabled") or [])
    warnings: list[str] = []
    migrate_legacy(project, plan)
    rules_dir = project / RULES_DIR
    previous = load_record(project)
    record: dict = {"version": version(), "profile": profile, "clients": clients}
    if native:
        record["native_permissions"] = True

    for name in COPIED_DIRS:
        plan.copytree(PKG / name, rules_dir / name, f"package {name}/")
    if off and not plan.dry:  # the project's copy of the rules leaves out what the user switched off
        core_md = rules_dir / "core" / "CORE.md"
        core_md.write_text(catalog.filter_core(core_md.read_text(encoding="utf-8"), off), encoding="utf-8", newline="\n")
        for p in PROFILES:
            md = rules_dir / "core" / "profiles" / f"{p}.md"
            md.write_text(catalog.filter_profile(p, md.read_text(encoding="utf-8"), off), encoding="utf-8", newline="\n")
    user_rules = catalog.user_rules_text(toggles.get("user_rules") or [])
    if user_rules:
        plan.write(rules_dir / "user-rules.md", user_rules, "your rules")
    elif (rules_dir / "user-rules.md").exists():
        plan.remove(rules_dir / "user-rules.md", "your rules (none enabled now)")
    if toggles:
        plan.write(rules_dir / "toggles.json", json.dumps(toggles, indent=2) + "\n", "your rule and skill choices")
        if off:
            plan.note(f"note   switched off here: {', '.join(sorted(off))}")
    elif (rules_dir / "toggles.json").exists():
        plan.remove(rules_dir / "toggles.json", "your rule and skill choices (none now)")
    work_ignore = project / ".ai-work" / ".gitignore"
    if not work_ignore.exists() or work_ignore.read_text(encoding="utf-8") == LEGACY_WORK_GITIGNORE:
        plan.write(work_ignore, WORK_GITIGNORE, "work folder for agents (scratch, runs, worktrees ignored)")
    plan.write(rules_dir / "VERSION", f"{version()}\nprofile: {profile}\nclients: {', '.join(clients)}\n", "version stamp")

    for old_client in previous.get("clients", []):
        if old_client not in clients:
            remove_client(project, old_client, previous, plan)

    if profile == "strict":
        target = rules_dir / "permissions.json"
        local = load_local().get("permissions")
        data = local or json.loads((PKG / "config" / "permissions.default.json").read_text(encoding="utf-8"))
        if target.exists():
            plan.note(f"keep   your permissions (never overwritten): {target}")
            if force:
                plan.write(rules_dir / "permissions.default.json", json.dumps(data, indent=2) + "\n", "package defaults for comparison")
        else:
            plan.write(target, json.dumps(data, indent=2) + "\n", "strict-profile permissions")

    for client in clients:
        skill_root = project / SKILL_DIRS[client]
        wanted = [(src, "skill") for src in skills()]
        for us in toggles.get("user_skills") or []:
            src = Path(us.get("path", ""))
            if not (src / "SKILL.md").is_file() or not catalog.NAME_RE.match(src.name):
                warnings.append(f"skipped your skill '{us.get('name')}': {src} has no SKILL.md")
            elif any(s.name == src.name for s in skills()):
                warnings.append(f"skipped your skill '{src.name}': a package skill has that name")
            else:
                wanted.append((src, "your skill"))
        for src, what in wanted:
            dst = skill_root / src.name
            if what == "skill" and f"skill.{src.name}" in off:
                if managed(dst):
                    plan.remove(dst, f"skill {src.name} ({client}), switched off")
                continue
            if dst.exists() and not managed(dst) and not force:
                warnings.append(f"skipped skill '{src.name}': {dst} exists and isn't managed by Helm (use --force to replace)")
                continue
            plan.copytree(src, dst, f"{what} {src.name} ({client})")
            if not plan.dry:
                (dst / MARKER).write_text(version() + "\n", encoding="utf-8")
        keep = {src.name for src, _ in wanted}
        if skill_root.is_dir():  # your skills you removed or switched off since the last install
            for d in skill_root.iterdir():
                if managed(d) and d.name not in keep:
                    plan.remove(d, f"skill {d.name} ({client}), no longer enabled")

        if subagents:
            install_agents(project, client, previous, record, plan, force, warnings)
        else:
            remove_agents(project, client, previous, plan)

        inst = project / INSTRUCTION_FILES[client]
        existing = modern_markers(inst.read_text(encoding="utf-8")) if inst.exists() else ""
        if (BEGIN in existing) != (END in existing):
            warnings.append(f"{inst.name} has only one of the Helm markers, so it was left unchanged. Fix it by hand and rerun.")
        else:
            plan.write(inst, merge_block(existing, block_text(client, profile, toggles)), f"rules block ({client})")

        if client == "codex":
            cfg = project / ".codex" / "config.toml"
            ours = (PKG / "adapters" / "codex" / f"config.{profile}.toml").read_text(encoding="utf-8")
            if native:
                ours = native_codex(project, plan, warnings)
                record["codex_config_sha"] = _sha(ours)
            if cfg.exists() and not force and not is_our_codex(cfg.read_text(encoding="utf-8"), previous):
                alt = project / ".codex" / f"config.helm.{profile}.toml"
                plan.write(alt, ours, "suggested Codex settings (your config.toml was kept)")
                warnings.append(f"Codex: {cfg} already exists, so it was kept. Compare it with {alt.name} and merge by hand.")
            else:
                plan.write(cfg, ours, "Codex sandbox/approval settings")
            warnings.append("Codex reads .codex/config.toml only for trusted projects. Mark the project as trusted in Codex if asked.")
        else:
            cfg = project / ".claude" / "settings.json"
            ours = json.loads((PKG / "adapters" / "claude-code" / f"settings.{profile}.json").read_text(encoding="utf-8"))["permissions"]
            if native:
                ours = native_claude(project, ours, warnings)
            current: dict = {}
            if cfg.exists():
                try:
                    current = json.loads(cfg.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    warnings.append(f"Claude Code: {cfg} isn't valid JSON, so it was left unchanged.")
                    continue
            base = strip_rules(current, previous.get("claude_settings", {}))
            merged, added = add_rules(base, ours)
            plan.write(cfg, json.dumps(merged, indent=2) + "\n",
                       "Claude Code permissions" + (" (merged with your settings)" if base else ""))
            record["claude_settings"] = added

    plan.write(rules_dir / "installed.json", json.dumps(record, indent=2) + "\n", "install record")
    print()
    for w in warnings:
        print("NOTE: " + w)
    print(f"\n{'Would install' if plan.dry else 'Installed'} Helm {version()} (profile: {profile}) into {project}")
    if not plan.dry:
        print("Start a new agent session in that folder. To remove: add --uninstall.")
    return 0


def uninstall(project: Path, plan: Plan) -> int:
    record = load_record(project)
    for client in CLIENTS:
        remove_client(project, client, record, plan)
    perms = project / RULES_DIR / "permissions.json"
    if not perms.exists():
        perms = project / LEGACY_DIR / "permissions.json"
    if perms.exists():
        backup = project / "helm-permissions.backup.json"
        plan.write(backup, perms.read_text(encoding="utf-8"), "backup of your strict-profile permissions")
    work_ignore = project / ".ai-work" / ".gitignore"
    if work_ignore.exists() and work_ignore.read_text(encoding="utf-8") in (WORK_GITIGNORE, LEGACY_WORK_GITIGNORE):
        plan.remove(work_ignore, "work-folder .gitignore")
        if not plan.dry:
            remove_empty(project / ".ai-work", plan, project)
    plan.remove(project / RULES_DIR, "package copy")
    if (project / LEGACY_DIR).is_dir():
        plan.remove(project / LEGACY_DIR, "package copy from before the rename")
    print("\nHelm removed. Settings you added yourself were kept.")
    return 0


def main(argv: list[str] | None = None) -> int:
    local = load_local()
    ap = argparse.ArgumentParser(description="Install Helm into a project.")
    ap.add_argument("--project", required=True, help="project folder to install into")
    ap.add_argument("--client", choices=CLIENTS + ("both",), default=local.get("client", "codex"))
    ap.add_argument("--profile", choices=PROFILES, default=local.get("profile", "standard"))
    ap.add_argument("--dry-run", action="store_true", help="show what would change, write nothing")
    ap.add_argument("--force", action="store_true", help="replace unmanaged skills and existing settings")
    ap.add_argument("--uninstall", action="store_true", help="remove everything Helm installed")
    ap.add_argument("--native-permissions", action="store_true",
                    help="strict profile: enforce permissions.json with each client's own rules (preview)")
    ap.add_argument("--no-subagents", action="store_true",
                    help="don't add the Helm subagents (explorer, implementer, reviewer, critic, conservative)")
    ap.add_argument("--toggles", help="JSON file: rules and skills to switch off, your own rules and skills "
                                      "(written by the web app; see scripts/catalog.py)")
    args = ap.parse_args(argv)

    project = Path(args.project).expanduser().resolve()
    if not project.is_dir():
        print(f"error: {project} is not a folder", file=sys.stderr)
        return 2
    if project == PKG or PKG in project.parents:
        print("error: install into a project, not into the Helm package itself", file=sys.stderr)
        return 2
    plan = Plan(args.dry_run)
    if args.uninstall:
        return uninstall(project, plan)
    clients = list(CLIENTS) if args.client == "both" else [args.client]
    if args.native_permissions and args.profile != "strict":
        print("error: --native-permissions is for the strict profile (it enforces .helm/permissions.json)",
              file=sys.stderr)
        return 2
    try:
        toggles = load_toggles(args.toggles, project)
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return install(project, clients, args.profile, plan, args.force, subagents=not args.no_subagents,
                   native=args.native_permissions, toggles=toggles)


if __name__ == "__main__":
    sys.exit(main())
