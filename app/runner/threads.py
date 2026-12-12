"""Cell threads (M3): the user's conversation with one cell, relayed by the super orchestrator.

A thread is an append-only JSONL record per cell (`<army run>/cells/<id>/thread.jsonl`). Each entry has an
author (user, cell, orchestrator), a kind (message, reply, note, question, answer, hold, plan-change) and
a state for user messages (held, queued, delivered, answered, withdrawn). Updates are appended too and
folded when read, so the history is never rewritten.

`CellInbox` connects a thread to the cell's relay:
- `pending()` gives queued messages for the next session's brief;
- `delivered()` marks them;
- `after_attempt()` posts the cell's reply, summarised by the brain, or puts messages back in the queue
  when the session ended before answering.
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path

from .state import redact

REPLIES_RE = re.compile(r"^#{1,3}\s*Replies to the user\s*\n(.*?)(?=^#{1,3}\s|^STATUS:|^ACTION:|\Z)", re.S | re.M | re.I)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Thread:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def add(self, author: str, kind: str, text: str, **meta) -> str:
        entry = {"id": uuid.uuid4().hex[:8], "at": _now(), "author": author, "kind": kind, "text": text, **meta}
        self._append(entry)
        return entry["id"]

    def update(self, entry_id: str, **fields) -> None:
        self._append({"update": entry_id, "at": _now(), **fields})

    def _append(self, record: dict) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def items(self) -> list[dict]:
        if not self.path.exists():
            return []
        entries: dict[str, dict] = {}
        order: list[str] = []
        with self._lock:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        for line in lines:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "update" in rec:
                target = entries.get(rec.pop("update"))
                if target is not None:
                    rec.pop("at", None)
                    target.update(rec)
            elif "id" in rec:
                entries[rec["id"]] = rec
                order.append(rec["id"])
        return [entries[i] for i in order]


def extract_replies(text: str) -> str:
    """The cell's answer to the user's messages; without the heading, its whole final text minus STATUS lines."""
    m = REPLIES_RE.search(text or "")
    if m and m.group(1).strip():
        return m.group(1).strip()
    return "\n".join(l for l in (text or "").splitlines() if not re.match(r"\s*(STATUS|QUESTION):", l)).strip()


class CellInbox:
    def __init__(self, cell_id: str, thread: Thread, brain=None, on_post=None, on_delivered=None, cancel=None):
        self.cell_id, self.thread, self.brain = cell_id, thread, brain
        self.on_post = on_post  # callback(text) when something new is posted, for the console
        self.on_delivered = on_delivered  # callback() once queued messages went into a session's brief
        self.cancel = cancel  # threading.Event: the run is stopping, don't wait for a summary
        self._in_flight: dict[int, list[str]] = {}
        self._lock = threading.Lock()
        # Messages left "delivered" by a crash or an earlier process were never answered: send them again.
        for e in self.thread.items():
            if e["author"] == "user" and e["kind"] == "message" and e.get("state") == "delivered" \
                    and not e.get("from_record"):
                self._requeue(e["id"], "the run stopped before the cell answered")

    def _requeue(self, mid: str, why: str) -> None:
        resent = ("this message was sent before, but that session ended before answering; it may already have "
                  "acted on it, so check before repeating anything")
        before = next((e.get("note_for_cell") for e in self.thread.items() if e["id"] == mid), None)
        if before and resent not in before:
            resent = f"{before}; {resent}"
        self.thread.update(mid, state="queued", note=f"resent: {why}", note_for_cell=resent)

    def pending(self) -> list[dict]:
        return [e for e in self.thread.items() if e["author"] == "user" and e["kind"] == "message"
                and e.get("state") == "queued"]

    def delivered(self, ids: list[str], attempt: int, provider: str) -> None:
        for i in ids:
            self.thread.update(i, state="delivered", attempt=attempt, provider=provider)
        with self._lock:
            self._in_flight[attempt] = list(ids)
        if self.on_delivered:
            self.on_delivered()

    def release(self, attempt: int, why: str) -> None:
        """The attempt ended without after_attempt posting a reply: put its messages back in the queue."""
        with self._lock:
            ids = self._in_flight.pop(attempt, [])
        for i in ids:
            self._requeue(i, why)

    def after_attempt(self, attempt: int, provider: str, outcome: str, last_text: str) -> None:
        with self._lock:
            ids = self._in_flight.pop(attempt, [])
        if not ids:
            return
        if outcome != "finished":  # ended before answering (limit, urgent restart, stop): deliver again
            for i in ids:
                self._requeue(i, f"the session ended ({outcome}) before answering")
            return
        raw = redact(extract_replies(last_text))[0]
        if self.brain:
            summary = self.brain.summarise(self.cell_id, raw, cancel=self.cancel)
        else:
            summary = {"text": raw, "summarised": False, "note": "not summarised: no AI configured"}
        self.thread.add("cell", "reply", summary["text"], raw=raw, summarised=summary.get("summarised", False),
                        summary_by=summary.get("provider"), note=summary.get("note"), provider=provider,
                        attempt=attempt, answers=ids)
        for i in ids:
            self.thread.update(i, state="answered")
        if self.on_post:
            self.on_post(f"[{self.cell_id}] replied: {summary['text'][:160]}")
