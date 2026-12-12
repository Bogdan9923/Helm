"""Pending tool approvals from chats: the hook asks, the page answers (Allow / Deny)."""
from __future__ import annotations

import threading
import time
import uuid

WAIT_S = 580  # under the hook's own 600-second limit


class Approvals:
    def __init__(self):
        self._lock = threading.Lock()
        self._items: dict[str, dict] = {}

    def ask(self, chat: str, tool_name: str, tool_input, on_open=None, wait_s: float = WAIT_S) -> dict:
        """Called on the hook's request thread: blocks until the page decides or the wait ends."""
        aid = uuid.uuid4().hex[:12]
        item = {"id": aid, "chat": chat, "tool_name": tool_name, "tool_input": tool_input, "created": time.time(),
                "event": threading.Event(), "decision": None}
        with self._lock:
            self._items[aid] = item
        if on_open:
            on_open(item)
        try:
            if not item["event"].wait(wait_s):
                return {"behavior": "deny", "message": "Nobody answered in time."}
            return item["decision"]
        finally:
            with self._lock:
                self._items.pop(aid, None)

    def answer(self, aid: str, allow: bool) -> bool:
        with self._lock:
            item = self._items.get(aid)
        if not item:
            return False
        item["decision"] = {"behavior": "allow"} if allow else {"behavior": "deny", "message": "You denied this in the app."}
        item["event"].set()
        return True

    def pending(self, chat: str | None = None) -> list[dict]:
        with self._lock:
            return [{k: v for k, v in i.items() if k != "event"} for i in self._items.values()
                    if chat is None or i["chat"] == chat]

    def cancel_chat(self, chat: str) -> None:
        with self._lock:
            items = [i for i in self._items.values() if i["chat"] == chat]
        for i in items:
            i["decision"] = {"behavior": "deny", "message": "The chat was stopped."}
            i["event"].set()
