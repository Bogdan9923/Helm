"""Native enforcement of the strict profile's filesystem allowlist (TODO W-04; opt-in: install.py
--native-permissions).

`.ai-rules/permissions.json` (HARD-002) grants read, write, edit, delete and execute per path, and denies
everything else. This maps it onto what each client enforces itself, so the allowlist doesn't rest on the
agent's discipline alone:

- **Codex** (checked against developers.openai.com/codex/permissions, beta, 2026-11-09): a named permission
  profile selected by `default_permissions`. Profiles and `sandbox_mode` are mutually exclusive: if any loaded
  config sets `sandbox_mode`, or `--sandbox` is passed, Codex silently uses the old settings. So the generated
  config has no `sandbox_mode`, and the runner drops `--sandbox` for such projects (runner/drivers.py).
- **Claude Code** (checked against code.claude.com/docs/en/permissions, 2026-11-09):
  `permissions.blockReadsOutsideWorkingDirectories` fences reads outside the working directories,
  `additionalDirectories` adds granted folders outside the project, and `Read()` / `Edit()` deny rules narrow
  what's inside. They bind Claude's own tools and the file commands it recognises in Bash, not arbitrary
  programs; OS-level enforcement for those needs Claude Code's sandbox, which this doesn't turn on.

What can't be mapped is returned as notes, and the prose rule still covers it: `execute` (neither client
grants per-path execution), and single files outside the project for Claude Code (additionalDirectories takes
folders only).
"""
from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath, PureWindowsPath

PROFILE = "ai-rules-strict"
# Secrets nobody reads, mirrored from adapters/claude-code/settings.strict.json's deny list.
SECRET_GLOBS = ("**/.env", "**/.env.*", "**/*.pem", "**/*.key", "**/id_rsa*")
# Folders agents must not change: version control, client config, and the allowlist itself.
PROTECTED = (".git", ".codex", ".claude", ".agents", ".ai-rules")
GLOB_DEPTH = 8  # how deep the secret-file deny globs reach on platforms that expand them


class PermissionsError(ValueError):
    pass


def load(project: Path) -> list[dict]:
    path = project / ".ai-rules" / "permissions.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise PermissionsError(f"{path} can't be read ({e}); native enforcement needs it") from e
    if data.get("default_access") != "deny" or not isinstance(data.get("entries"), list):
        raise PermissionsError(f"{path}: needs default_access 'deny' and a list of entries")
    return data["entries"]


def _is_windows_abs(raw: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:[\\/]", raw)) or raw.startswith("\\\\")


def _place(raw: str, project: Path) -> tuple[str, str]:
    """('inside', posix path relative to the project, '' for its root) or ('outside', absolute path)."""
    if raw == "${PROJECT_ROOT}" or raw.startswith(("${PROJECT_ROOT}/", "${PROJECT_ROOT}\\")):
        rel = raw[len("${PROJECT_ROOT}"):].replace("\\", "/").strip("/")
        if ".." in rel.split("/"):
            raise PermissionsError(f"'{raw}': '..' isn't allowed")
        return "inside", rel
    if _is_windows_abs(raw):  # also on other systems, so the mapping is testable everywhere
        win, proj = PureWindowsPath(raw), PureWindowsPath(str(project))
        try:
            rel = win.relative_to(proj).as_posix() if proj.drive else None
        except ValueError:
            rel = None
        return ("inside", "" if rel == "." else rel) if rel is not None else ("outside", str(win))
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise PermissionsError(f"'{raw}': use an absolute path, ~/…, or ${{PROJECT_ROOT}}/…")
    try:
        rel = p.resolve().relative_to(project.resolve()).as_posix()
        return "inside", "" if rel == "." else rel
    except ValueError:
        return "outside", str(p)


def _rights(entry: dict) -> dict:
    perms = entry.get("permissions") or {}
    return {k: bool(perms.get(k)) for k in ("read", "write", "edit", "delete", "execute")}


def _codex_access(r: dict) -> str:
    if r["write"] or r["edit"] or r["delete"]:
        return "write"
    return "read" if r["read"] else "deny"


def _toml_key(text: str) -> str:
    return json.dumps(text)  # a JSON string is a valid TOML basic string (quoted key)


def codex_config(entries: list[dict], project: Path) -> tuple[str, list[str]]:
    """The project's .codex/config.toml for strict with native enforcement, and notes."""
    notes, root, inside, outside = [], None, [], []
    for e in entries:
        where, path = _place(str(e.get("path", "")), project)
        r = _rights(e)
        if r["execute"] and not (r["read"]):
            notes.append(f"{e.get('path')}: execute without read can't be expressed natively")
        if where == "inside" and path == "":
            root = _codex_access(r)
        elif where == "inside":
            inside.append((path, _codex_access(r)))
        else:
            outside.append((path, _codex_access(r)))
    lines = ["# ai-rules: Codex settings for the strict profile, with native enforcement of",
             "# .ai-rules/permissions.json (install.py --native-permissions). Generated: rerun the installer",
             "# after you change permissions.json. Codex applies it only for trusted projects, and only if no",
             "# loaded config sets sandbox_mode (they're mutually exclusive).",
             'approval_policy = "on-request"', f'default_permissions = "{PROFILE}"', "",
             f"[permissions.{PROFILE}]",
             'description = "ai-rules strict: generated from .ai-rules/permissions.json"', "",
             f"[permissions.{PROFILE}.filesystem]",
             # Linux, WSL and Windows expand `**` deny globs when a command starts; without a cap Codex
             # warns on every turn (checked with Codex 0.166.0, 2026-11-09).
             f"glob_scan_max_depth = {GLOB_DEPTH}",
             '":minimal" = "read"', '":tmpdir" = "write"']
    lines += [f"{_toml_key(p)} = \"{a}\"" for p, a in outside]
    lines += ["", f'[permissions.{PROFILE}.filesystem.":workspace_roots"]']
    lines.append(f'"." = "{root or "deny"}"')
    if root is None:
        notes.append("no entry grants ${PROJECT_ROOT}: the project itself is denied")
    lines += [f"{_toml_key(p)} = \"{a}\"" for p, a in inside]
    if root == "write":
        lines += [f"{_toml_key(p)} = \"read\"" for p in PROTECTED if p not in dict(inside)]
    lines += [f"{_toml_key(g)} = \"deny\"" for g in SECRET_GLOBS]
    lines += ["", f"[permissions.{PROFILE}.network]", "enabled = false", ""]
    return "\n".join(lines), notes


def _claude_abs(path: str) -> str:
    """Claude Code matches absolute paths as //path; on Windows C:\\x becomes //c/x."""
    win = PureWindowsPath(path)
    if win.drive and re.match(r"^[A-Za-z]:$", win.drive):
        return "//" + win.drive[0].lower() + "/" + "/".join(win.parts[1:])
    return "/" + PurePosixPath(path).as_posix() if path.startswith("/") else "//" + path


def claude_rules(entries: list[dict], project: Path) -> tuple[dict, list[str]]:
    """Extra Claude Code `permissions` keys for strict with native enforcement, and notes."""
    notes = []
    out = {"blockReadsOutsideWorkingDirectories": True, "additionalDirectories": [], "allow": [], "deny": []}
    root_granted = False
    for e in entries:
        where, path = _place(str(e.get("path", "")), project)
        r, tree = _rights(e), e.get("scope", "tree") == "tree"
        writes = r["write"] or r["edit"]
        if where == "inside" and path == "":
            root_granted = r["read"]
            if not r["read"]:
                out["deny"].append("Read(/**)")
            if not writes:
                out["deny"].append("Edit(/**)")
            continue
        if where == "inside":
            pat = f"/{path}/**" if tree else f"/{path}"
            if not r["read"]:
                out["deny"].append(f"Read({pat})")
            if not writes:
                out["deny"].append(f"Edit({pat})")
            continue
        pat = _claude_abs(path) + ("/**" if tree else "")
        if r["read"] and tree:
            out["additionalDirectories"].append(path)
        elif r["read"]:
            notes.append(f"{e.get('path')}: Claude Code can't grant reading one file outside the project; "
                         "the prose rule still applies")
        if writes:
            out["allow"].append(f"Edit({pat})")
        else:
            out["deny"].append(f"Edit({pat})")
    if not root_granted:
        notes.append("no entry grants reading ${PROJECT_ROOT}: Claude Code is denied the project")
        out["deny"] += [r for r in ("Read(/**)", "Edit(/**)") if r not in out["deny"]]
    out["deny"] += [f"Edit(/{p}/**)" for p in (".ai-rules",)]  # only the user changes permissions.json
    if any(_rights(e)["execute"] for e in entries):
        notes.append("execute grants can't be enforced per path by either client; the prose rule covers them")
    return {k: v for k, v in out.items() if v not in ([], None)}, notes
