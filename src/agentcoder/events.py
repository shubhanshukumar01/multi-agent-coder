"""Per-run event bus: the live feed behind the real-time UI.

Every event has a monotonically increasing ``seq``. Persistent events are appended to
``events.jsonl`` so a reconnecting browser (or a restarted server) can replay the timeline.
High-frequency events such as streamed LLM tokens are delivered live only.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger("agentcoder.events")

Event = dict[str, Any]


class EventBus:
    def __init__(
        self,
        run_id: str,
        log_path: Path | None = None,
        forward: Callable[[Event], None] | None = None,
    ) -> None:
        self.run_id = run_id
        self.log_path = log_path
        self.seq = 0
        self.history: list[Event] = []
        self._subscribers: set[asyncio.Queue[Event | None]] = set()
        self._forward = forward
        if log_path and log_path.exists():
            self._load_history(log_path)

    def _load_history(self, path: Path) -> None:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            self.history.append(event)
            self.seq = max(self.seq, int(event.get("seq", 0)))

    def emit(self, type: str, agent: str | None = None, *, persist: bool = True, **data: Any) -> Event:
        self.seq += 1
        event: Event = {
            "seq": self.seq,
            "ts": time.time(),
            "run_id": self.run_id,
            "type": type,
            "agent": agent,
            "data": data,
        }
        if persist:
            self.history.append(event)
            if self.log_path:
                try:
                    with self.log_path.open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps(event, default=str) + "\n")
                except OSError as exc:  # never let logging break a run
                    log.warning("Could not write event log: %s", exc)
        for queue in list(self._subscribers):
            queue.put_nowait(event)
        if self._forward:
            try:
                self._forward(event)
            except Exception:  # pragma: no cover - defensive
                log.exception("Event forwarder failed")
        return event

    def subscribe(self) -> tuple[list[Event], asyncio.Queue[Event | None]]:
        """Return the persisted history and a queue of live events, atomically."""
        queue: asyncio.Queue[Event | None] = asyncio.Queue()
        self._subscribers.add(queue)
        return list(self.history), queue

    def unsubscribe(self, queue: asyncio.Queue[Event | None]) -> None:
        self._subscribers.discard(queue)

    def close(self) -> None:
        for queue in list(self._subscribers):
            queue.put_nowait(None)
