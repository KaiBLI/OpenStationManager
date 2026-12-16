# SPDX-License-Identifier: GPL-3.0-or-later
"""Thread-safe fan-out of events to WebSocket clients."""
from __future__ import annotations

import asyncio
import json
from typing import Any


class EventBus:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subs: set[asyncio.Queue[str]] = set()

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=100)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._subs.discard(q)

    def _deliver(self, msg: str) -> None:
        for q in list(self._subs):
            if q.full():
                self._subs.discard(q)
            else:
                q.put_nowait(msg)

    def publish(self, kind: str, data: Any) -> None:
        msg = json.dumps({"type": kind, "data": data}, default=str)
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._deliver(msg)
        else:
            loop.call_soon_threadsafe(self._deliver, msg)
