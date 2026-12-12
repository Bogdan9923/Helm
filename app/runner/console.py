"""Console v0: the single screen for a relay run (standard library only).

While a run is active: press `b` for the status board, `s` to switch provider now, `q` to stop
at once (work so far is kept; resume later). In army mode, `c` opens the cell console (talk to a cell) and
`n` the "needs you" inbox (every cell's open question, one after another).
Questions from the agent are asked here.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

from .relay import UI


class ConsoleUI(UI):
    def __init__(self, board_path=None, interrupt_stops=False):
        self.board_path = board_path
        self.interrupt_stops = interrupt_stops  # army mode: Ctrl+C at a question stops the run, not just the question

    def notify(self, text: str) -> None:
        print(f"{datetime.now().strftime('%H:%M:%S')}  {text}", flush=True)

    def ask(self, question: str) -> str | None:
        print("\n" + "=" * 60 + f"\nThe task needs you:\n  {question}\n" + "=" * 60, flush=True)
        if not sys.stdin or not sys.stdin.isatty():
            print("(no interactive terminal; the run will wait. Answer with: orchestrate.py resume)", flush=True)
            return None
        try:
            answer = input("Your answer (empty = answer later): ").strip()
        except EOFError:
            return None
        except KeyboardInterrupt:
            if self.interrupt_stops:
                raise
            return None
        return answer or None

    @property
    def interactive(self) -> bool:
        """Someone can type: army questions wait in the inbox (n) instead of interrupting."""
        return bool(sys.stdin and sys.stdin.isatty())

    def poll_command(self) -> str | None:
        key = _read_key()
        if key == "b" and self.board_path and os.path.exists(self.board_path):
            print(open(self.board_path, encoding="utf-8").read(), flush=True)
        elif key == "s":
            return "switch"
        elif key == "q":
            return "stop"
        elif key == "c":
            return "cells"
        elif key == "n":
            return "inbox"
        return None

    def prompt(self, text: str) -> str | None:
        if not sys.stdin or not sys.stdin.isatty():
            return None
        try:
            return input(text)
        except EOFError:
            return None
        except KeyboardInterrupt:
            if self.interrupt_stops:
                raise
            return None


def decode_windows_key(kbhit, getwch) -> str | None:
    """Read one key press; arrow/function keys arrive as a '\\x00' or '\\xe0' prefix plus a scan code
    (Page Down is 'Q', Delete is 'S'), which must not be mistaken for the q/s commands."""
    if not kbhit():
        return None
    ch = getwch()
    if ch in ("\x00", "\xe0"):
        getwch()  # discard the scan code
        return None
    return ch.lower()


def _read_key() -> str | None:
    if not sys.stdin or not sys.stdin.isatty():
        return None
    if os.name == "nt":
        import msvcrt
        return decode_windows_key(msvcrt.kbhit, msvcrt.getwch)
    import select
    import termios
    import tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        ready, _, _ = select.select([sys.stdin], [], [], 0)
        return sys.stdin.read(1).lower() if ready else None
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
