"""Per-run cooperative deadline, cancellation and repeated-call guard."""
from __future__ import annotations

import json
import threading
import time


class RunInterrupted(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


class RunControl:
    def __init__(self, cancel_event: threading.Event | None = None, *,
                 timeout_seconds: float = 120, guard_repeated_tools: bool = True, clock=None):
        self._event = cancel_event if cancel_event is not None else threading.Event()
        self._clock = clock or time.monotonic
        self._deadline = self._clock() + timeout_seconds
        self._guard_repeated_tools = guard_repeated_tools
        self._seen_calls: set[tuple[str, str]] = set()
        self._interruption = None

    def check(self):
        if self._interruption is not None:
            raise self._interruption
        if self._event.is_set():
            raise RunInterrupted("AGENT_DIAGNOSIS_CANCELLED", "AI diagnosis cancellation requested")
        if self._clock() >= self._deadline:
            raise RunInterrupted("AGENT_DIAGNOSIS_DEADLINE", "AI diagnosis reached its overall deadline")

    def check_tool(self, name: str, args: dict):
        self.check()
        if not self._guard_repeated_tools:
            return
        key = (name, json.dumps(args, sort_keys=True, ensure_ascii=True, separators=(",", ":")))
        if key in self._seen_calls:
            self._interruption = RunInterrupted("AGENT_NO_PROGRESS", "AI repeated the same tool request")
            raise self._interruption
        self._seen_calls.add(key)
