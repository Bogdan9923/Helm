"""Accounts: several Claude Code sign-ins on one machine, each usable as its own relay provider.

Owner decision (2026-11-05, V1-16): any number of Claude accounts, switched automatically by the relay
rules; Codex stays one account (its normal login). Each extra Claude account is a separate Claude Code
profile folder selected with CLAUDE_CONFIG_DIR. The user signs in through Claude Code's own
`claude auth login`. The runner never reads, copies or stores a credential. It only checks
`claude auth status`, whose `configDirectory` field proves which profile a command really used.

For an added account, sign-in variables in the environment (CLAUDE_CODE_OAUTH_TOKEN, ANTHROPIC_API_KEY…)
are removed from its processes: Claude Code would prefer them over the profile's own sign-in, and every
"account" would silently be the same identity.

Built-in accounts: `claude` (Claude Code's normal profile) and `codex`. Added accounts: free names such
as `claude-2` or `claude-work`, stored in the `accounts/` folder of Helm's data folder, accounts.json (override with
AI_RULES_ACCOUNTS_HOME). Limits seen in one run are shared with later and parallel runs through
state.json in the same folder.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

DEFAULTS = {"claude": {"name": "claude", "type": "claude", "config_dir": None, "note": "Claude Code's normal sign-in"},
            "codex": {"name": "codex", "type": "codex", "config_dir": None, "note": "Codex's normal sign-in"}}
NAME_RE = re.compile(r"[a-z][a-z0-9-]{1,30}")
WIN_DEVICES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
# Variables that sign Claude Code in on their own, ahead of a profile's stored sign-in.
CREDENTIAL_VARS = ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR", "CLAUDE_CODE_OAUTH_REFRESH_TOKEN",
                   "CLAUDE_CODE_SESSION_ACCESS_TOKEN", "CLAUDE_CODE_GATEWAY_TOKEN", "ANTHROPIC_API_KEY",
                   "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR", "CLAUDE_CODE_USE_BEDROCK",
                   "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "ANTHROPIC_FOUNDRY_API_KEY")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


class AccountError(ValueError):
    pass


def home() -> Path:
    raw = os.environ.get("AI_RULES_ACCOUNTS_HOME")
    if raw:
        return Path(raw).expanduser().resolve()
    from runner import datahome
    return datahome.folder("accounts").resolve()


def _registry_path() -> Path:
    return home() / "accounts.json"


def _atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    for i in range(40):  # Windows refuses to replace a file another reader has open: retry briefly
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05)
    tmp.unlink(missing_ok=True)
    raise PermissionError(f"couldn't replace {path}")


def _read_json(path: Path) -> dict:
    for i in range(40):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except PermissionError:
            time.sleep(0.05)
    raise PermissionError(f"couldn't read {path}")


class FileLock:
    """Cross-process lock file holding a unique token; only its owner removes it. A lock whose pid is gone,
    or that is older than `stale_s`, is taken over.

    Windows (TODO W-13): a file can't be deleted while another handle has it open, and a file being deleted
    refuses a new O_EXCL create with PermissionError, not FileExistsError. So waiters open the lock rarely
    (every `inspect_s`), a busy create counts as "held", and the owner retries its delete instead of leaving
    the lock behind until it goes stale."""

    def __init__(self, path: Path, timeout_s: float = 5.0, stale_s: float = 30.0, inspect_s: float = 0.5):
        self.path, self.timeout_s, self.stale_s, self.inspect_s = path, timeout_s, stale_s, inspect_s
        self.token = f"{os.getpid()} {uuid.uuid4().hex}"

    def __enter__(self):
        from .drivers import pid_alive
        self.path.parent.mkdir(parents=True, exist_ok=True)
        end = time.monotonic() + self.timeout_s
        next_inspect = time.monotonic()  # inspect at the first collision (a dead owner is taken over at once)
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w") as f:
                    f.write(self.token)
                return self
            except (FileExistsError, PermissionError):  # held, or (Windows) still being deleted
                if time.monotonic() >= next_inspect:  # opening it blocks the owner's delete on Windows
                    next_inspect = time.monotonic() + self.inspect_s
                    try:
                        held = self.path.read_text(encoding="utf-8").split()
                        pid = int(held[0]) if held else 0
                        age = time.time() - self.path.stat().st_mtime
                        if (pid and pid != os.getpid() and not pid_alive(pid)) or age > self.stale_s:
                            self._take_stale(" ".join(held))
                            continue
                    except (OSError, ValueError):
                        pass
            if time.monotonic() > end:
                raise TimeoutError(f"{self.path} is held by another process")
            time.sleep(0.02)

    def _take_stale(self, seen: str) -> None:
        """Remove a stale lock only if it is still the one we judged stale: claim it by renaming it first,
        so two waiters can't both delete (one of them a fresh lock)."""
        claimed = self.path.with_name(f"{self.path.name}.stale.{uuid.uuid4().hex[:8]}")
        try:
            os.rename(self.path, claimed)
        except OSError:
            return  # someone else claimed or replaced it first
        try:
            if " ".join(claimed.read_text(encoding="utf-8").split()) != seen and not self.path.exists():
                os.rename(claimed, self.path)  # it was a fresh lock after all: put it back
                return
        except OSError:
            pass
        claimed.unlink(missing_ok=True)

    def __exit__(self, *exc):
        try:
            if self.path.read_text(encoding="utf-8") != self.token:
                return
        except OSError:
            return
        for _ in range(100):  # Windows: a waiter reading the file blocks the delete for a moment
            try:
                self.path.unlink(missing_ok=True)
                return
            except PermissionError:
                time.sleep(0.02)
            except OSError:
                return


# ---------------------------------------------------------------- registry

def _added() -> tuple[list[dict], str | None]:
    """(valid added accounts, problem with the registry or None). Never raises: a damaged registry must
    not stop runs that only use the built-in accounts."""
    p = _registry_path()
    if not p.exists():
        return [], None
    try:
        raw = _read_json(p).get("accounts", [])
    except (OSError, json.JSONDecodeError, AttributeError) as e:
        return [], f"can't read {p}: {e}"
    good, bad = [], 0
    for a in raw if isinstance(raw, list) else []:
        ok = (isinstance(a, dict) and isinstance(a.get("name"), str) and a.get("type") == "claude"
              and isinstance(a.get("config_dir"), str) and Path(a["config_dir"]).is_absolute()
              and a["name"] not in DEFAULTS)
        if ok:
            good.append(a)
        else:
            bad += 1
    return good, (f"{bad} damaged entr{'y' if bad == 1 else 'ies'} skipped in {p}" if bad else None)


def registry_problem() -> str | None:
    return _added()[1]


def all_accounts() -> dict[str, dict]:
    out = {k: dict(v) for k, v in DEFAULTS.items()}
    for a in _added()[0]:
        out[a["name"]] = a
    return out


def get(name: str) -> dict:
    acc = all_accounts().get(name)
    if not acc:
        problem = registry_problem()
        raise AccountError(f"unknown provider or account '{name}' (see `orchestrate.py accounts list`)"
                           + (f"; note: {problem}" if problem else ""))
    return acc


def validate_name(name: str, existing: dict) -> None:
    if name in DEFAULTS:
        raise AccountError(f"'{name}' is the built-in account for Claude Code's or Codex's normal sign-in")
    if not NAME_RE.fullmatch(name) or name in WIN_DEVICES:
        raise AccountError("use 2-31 lowercase letters, digits or '-', starting with a letter (e.g. claude-2)")
    if name.startswith("codex"):
        raise AccountError("names starting with 'codex' are reserved")
    if name in existing:
        raise AccountError(f"an account named '{name}' already exists")


def suggest_name(existing: dict | None = None) -> str:
    names = set(existing if existing is not None else all_accounts())
    n = 2
    while f"claude-{n}" in names:
        n += 1
    return f"claude-{n}"


def add(kind: str, name: str | None = None, note: str = "") -> dict:
    if kind == "codex":
        raise AccountError("only one Codex account is supported: Codex uses its normal sign-in (`codex login`). "
                           "Several Codex accounts aren't supported (owner decision V1-16).")
    if kind != "claude":
        raise AccountError(f"unknown account type '{kind}' (supported: claude)")
    with FileLock(_registry_path().with_name("accounts.json.lock")):
        added, problem = _added()
        if problem:  # rewriting now would drop what's damaged
            raise AccountError(f"{problem}; fix or move that file first")
        existing = {**DEFAULTS, **{a["name"]: a for a in added}}
        name = name or suggest_name(existing)
        validate_name(name, existing)
        config_dir = home() / name
        config_dir.mkdir(parents=True, exist_ok=True)
        acc = {"name": name, "type": "claude", "config_dir": str(config_dir), "note": note,
               "added": datetime.now().strftime("%Y-%m-%d %H:%M")}
        _atomic(_registry_path(), {"version": 1, "accounts": added + [acc]})
    return acc


def remove(name: str) -> dict:
    if name in DEFAULTS:
        raise AccountError(f"'{name}' is built in and can't be removed")
    with FileLock(_registry_path().with_name("accounts.json.lock")):
        added, _ = _added()
        acc = next((a for a in added if a["name"] == name), None)
        if not acc:
            raise AccountError(f"no added account named '{name}'")
        _atomic(_registry_path(), {"version": 1, "accounts": [a for a in added if a["name"] != name]})
    return acc


# ---------------------------------------------------------------- environment and sign-in status

def env_for(acc: dict) -> dict:
    """Environment overrides for this account's processes (empty for the normal sign-in)."""
    return {"CLAUDE_CONFIG_DIR": acc["config_dir"]} if acc.get("config_dir") else {}


def env_remove_for(acc: dict) -> tuple:
    """Variables to drop for this account: an added account must use only its own profile's sign-in."""
    return CREDENTIAL_VARS if acc.get("config_dir") else ()


def process_env(acc: dict) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in env_remove_for(acc)}
    env.update(env_for(acc))
    return env


def mask_email(email: str | None) -> str:
    if not email or "@" not in email:
        return email or ""
    user, _, domain = email.partition("@")
    return f"{user[:1]}***@{domain}"


def _same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def claude_status(acc: dict, claude_cmd: list[str] | None = None, timeout: int = 60, cwd: str | None = None) -> dict:
    """Ask Claude Code itself which account this profile is signed in to. Never reads credential files.
    For an added account, `ok` is True only when the sign-in is verified: a claude.ai sign-in, in this
    account's own folder."""
    cmd = list(claude_cmd or [shutil.which("claude") or "claude"])
    env = process_env(acc)

    def run(*extra):
        return subprocess.run(cmd + ["auth", "status", *extra], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, env=env, cwd=cwd)
    try:
        r = run()
    except (OSError, subprocess.SubprocessError) as e:
        return {"signed_in": False, "ok": False, "error": f"can't run claude: {e}"}
    try:
        data = json.loads(r.stdout or "{}")
    except json.JSONDecodeError:
        data = {}
    email = data.get("email") or data.get("emailAddress") or (data.get("account") or {}).get("email")
    if not email and r.returncode == 0:
        try:  # the readable form names the account where the JSON may not
            m = EMAIL_RE.search(run("--text").stdout or "")
            email = m.group(0) if m else None
        except (OSError, subprocess.SubprocessError):
            pass
    signed_in = r.returncode == 0 and data.get("loggedIn", True) is not False
    out = {"signed_in": signed_in, "auth_method": data.get("authMethod"), "email": email,
           "email_masked": mask_email(email), "config_dir": data.get("configDirectory"),
           "subscription": data.get("subscriptionType") or data.get("plan"), "ok": signed_in}
    problems = []
    if acc.get("config_dir"):
        if not out["config_dir"]:
            out["isolated"] = None
            problems.append("Claude Code didn't report its profile folder, so isolation can't be verified "
                            "(update Claude Code to 2.1.268 or later)")
        else:
            out["isolated"] = _same_path(out["config_dir"], acc["config_dir"])
            if not out["isolated"]:
                problems.append(f"Claude Code used {out['config_dir']} instead of this account's folder "
                                f"{acc['config_dir']}: CLAUDE_CONFIG_DIR isn't isolating this account")
        if signed_in and out["auth_method"] not in ("claude.ai", None):
            problems.append(f"signed in by '{out['auth_method']}', not a claude.ai sign-in of its own; "
                            "another sign-in source is overriding this profile")
    else:
        present = [v for v in CREDENTIAL_VARS if os.environ.get(v)]
        if present:
            out["warning"] = f"{', '.join(present)} is set, which overrides Claude Code's normal sign-in"
    if problems:
        out["error"], out["ok"] = "; ".join(problems), False
    return out


def claude_login_cmd(acc: dict, claude_cmd: list[str] | None = None, email: str | None = None) -> tuple[list, dict]:
    cmd = list(claude_cmd or [shutil.which("claude") or "claude"]) + ["auth", "login"]
    if email:
        cmd += ["--email", email]
    return cmd, process_env(acc)


def duplicates(statuses: dict[str, dict]) -> list[tuple[str, str]]:
    """Pairs of accounts that report the same email: the second profile isn't a different account."""
    seen, out = {}, []
    for name, st in statuses.items():
        e = (st.get("email") or "").lower()
        if e and st.get("signed_in"):
            if e in seen:
                out.append((seen[e], name))
            else:
                seen[e] = name
    return out


def login_hint(name: str) -> str:
    if name == "codex":
        return "run `codex login`"
    if name == "claude":
        return "run `claude auth login`"
    return f"run `orchestrate.py accounts login {name}`"


# ---------------------------------------------------------------- limits shared across runs

class SharedLimits:
    """Cooldowns per account that every relay on this machine sees (a later run, or parallel army cells)."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else home() / "state.json"
        self.lock = self.path.with_name(self.path.name + ".lock")

    def _limits(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            return dict(_read_json(self.path).get("limits", {}))
        except (OSError, json.JSONDecodeError, AttributeError):
            return {}

    def until(self, name: str) -> float:
        return _num(self._limits().get(name, {}).get("until"))

    def _update(self, change) -> None:
        with FileLock(self.lock):
            now = time.time()
            limits = {k: v for k, v in self._limits().items()
                      if isinstance(v, dict) and _num(v.get("until")) > now}  # forget expired and damaged
            change(limits, now)
            _atomic(self.path, {"version": 1, "limits": limits})

    def note(self, name: str, until: float, why: str) -> None:
        def change(limits, now):
            if until > _num(limits.get(name, {}).get("until")):
                limits[name] = {"until": until, "why": why[:200], "noted": now}
        self._update(change)

    def clear(self, name: str, noted_before: float) -> None:
        """The account worked again (a successful turn, or the user's 'try now'): forget its cooldown, but
        only one noted before `noted_before` (when the turn started): a limit that another run or cell saw
        while this turn was running is newer evidence and stays."""
        def change(limits, now):
            entry = limits.get(name)
            if entry and _num(entry.get("noted")) < noted_before:
                limits.pop(name, None)
        if self.until(name):
            self._update(change)


def _num(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0
