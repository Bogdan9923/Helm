"""The web app's link to a run (TODO W-21 stage 3): a UI made of files instead of a terminal.

The app starts `orchestrate.py oneshot ...` with AI_RULES_BRIDGE=<folder>. Everything the runner would print or
ask goes through that folder instead of the console:

  events.jsonl     what the run says (notify) and asks, one JSON object per line, numbered (seq)
  answers/<id>.json the app's answer to an ask: {"text": "..."} (an empty text means "not now")
  commands/*.json  the app's requests for cells: {"op": "line", "cell": "...", "line": "/pause"}, one per file;
                   the runner runs each once and removes it
  stop             present: stop the run (like q in the console); work so far is kept
  live.json        the army that is running now, its open questions and paused cells (rewritten often)
  heartbeat        the time of the last sign of life (the app shows whether the run is still alive)

Cell commands go through the same code as the terminal cell console (runner/cellconsole.py), so a message to
a cell is checked against the plan by the super orchestrator before it is delivered, exactly as in the console.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from .relay import UI

ENV = "AI_RULES_BRIDGE"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, path)


class BridgeUI(UI):
    def __init__(self, folder: str | Path, heartbeat_s: float = 2.0):
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        for sub in ("answers", "commands"):
            (self.dir / sub).mkdir(exist_ok=True)
        self.board_path = None
        self.interrupt_stops = False
        self._lock = threading.Lock()
        self._seq = self._last_seq()
        self._work: queue.Queue = queue.Queue()
        self._worker: threading.Thread | None = None
        self._beat(heartbeat_s)

    # ------------------------------------------------------------ files

    def _last_seq(self) -> int:
        path = self.dir / "events.jsonl"
        if not path.exists():
            return 0
        last = 0
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                last = max(last, int(json.loads(line).get("seq", 0)))
            except (ValueError, AttributeError):
                continue
        return last

    def event(self, kind: str, **fields) -> dict:
        with self._lock:
            self._seq += 1
            e = {"seq": self._seq, "t": _now(), "kind": kind, **fields}
            with (self.dir / "events.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(e, ensure_ascii=False, default=str) + "\n")
            return e

    def _beat(self, every: float) -> None:
        def loop():
            while True:
                try:
                    (self.dir / "heartbeat").write_text(f"{time.time():.0f} {os.getpid()}", encoding="utf-8")
                except OSError:
                    pass
                time.sleep(every)
        threading.Thread(target=loop, daemon=True, name="bridge-heartbeat").start()

    def stopping(self) -> bool:
        return (self.dir / "stop").exists()

    # ------------------------------------------------------------ the UI the runner sees

    def notify(self, text: str) -> None:
        self.event("notify", text=text)

    def ask(self, question: str) -> str | None:
        """Wait for the app's answer. None when the run is being stopped or the answer is empty ("not now")."""
        qid = uuid.uuid4().hex[:12]
        self.event("ask", id=qid, question=question)
        path = self.dir / "answers" / f"{qid}.json"
        while True:
            if path.exists():
                try:
                    text = (json.loads(path.read_text(encoding="utf-8")) or {}).get("text")
                except (OSError, ValueError):
                    time.sleep(0.1)  # half written: read it again
                    continue
                try:
                    path.unlink()
                except OSError:
                    pass
                self.event("answered", id=qid, text=text or "")
                return (text or "").strip() or None
            if self.stopping():
                self.event("answered", id=qid, text="", stopped=True)
                return None
            time.sleep(0.25)

    def prompt(self, text: str) -> str | None:
        return self.ask(text.strip())

    @property
    def interactive(self) -> bool:
        return True  # cells' questions wait for the app (the inbox) instead of interrupting the run

    def poll_command(self) -> str | None:
        return "stop" if self.stopping() else None

    # ------------------------------------------------------------ an army's live view and cell commands

    def service(self, army) -> None:
        """Called by the army's main loop a few times a second."""
        live = {"army_id": army.army_id, "updated": _now(), "paused": sorted(army.user_paused),
                "questions": [{"cell": q["cell"], "question": q["q"], "asked": q.get("asked"),
                               "suggestion": (q.get("suggestion") or {}).get("answer"),
                               "suggesting": q.get("suggesting", False)}
                              for q in army.open_questions()]}
        try:
            _write_json(self.dir / "live.json", live)
        except OSError:
            pass
        folder = self.dir / "commands"
        for path in sorted(folder.glob("*.json")):
            try:
                cmd = json.loads(path.read_text(encoding="utf-8"))
                path.unlink()
            except (OSError, ValueError):
                continue
            self._work.put((army, cmd))
        if not self._work.empty() and (self._worker is None or not self._worker.is_alive()):
            # One command at a time, off the army's main loop: a command may wait for an answer (a held
            # message's choices), and the cells' questions must keep flowing meanwhile.
            self._worker = threading.Thread(target=self._run_commands, daemon=True, name="bridge-commands")
            self._worker.start()

    def _run_commands(self) -> None:
        from .cellconsole import run_line
        while True:
            try:
                army, cmd = self._work.get(timeout=0.5)
            except queue.Empty:
                return
            cell, line = cmd.get("cell"), (cmd.get("line") or "").strip()
            if cell not in army.rec["cells"] or not line:
                self.notify(f"Ignored a command for an unknown cell or with no text ({cell}).")
                continue
            if cmd.get("army") and cmd["army"] != army.army_id:
                self.notify(f"Ignored a command for {cell} of an earlier part of the run ({cmd['army']}).")
                continue
            try:
                run_line(army, cell, line)
            except Exception as e:  # never stop the run over one command
                self.notify(f"! The command for {cell} failed: {e!r}")


_UI: BridgeUI | None = None


def from_env() -> BridgeUI | None:
    """The process's bridge, when the app started this run (one per process)."""
    global _UI
    folder = os.environ.get(ENV)
    if not folder:
        return None
    if _UI is None:
        _UI = BridgeUI(folder)
    return _UI
