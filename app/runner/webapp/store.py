"""Where the app keeps its own data: the `app/` folder of Helm's data folder (runner/datahome.py, W-55);
AI_RULES_APP_HOME moves just this folder (tests)."""
from __future__ import annotations

import json
import os
import threading
import uuid
from pathlib import Path

_lock = threading.Lock()


def home() -> Path:
    raw = os.environ.get("AI_RULES_APP_HOME")
    if raw:
        path = Path(raw).expanduser()
    else:
        from runner import datahome
        path = datahome.folder("app")
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_json(path: Path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def locked():
    return _lock
