# SPDX-License-Identifier: GPL-3.0-or-later
"""MP3 stream relay with ICY metadata insertion.

Liquidsoap encodes the programme to MP3 and pushes it here using the
Icecast source protocol (``SOURCE``/``PUT``).  Listeners are served from the
web app; when they send ``Icy-MetaData: 1`` a metadata block in the PAD
layout (see ``icy.py``) is inserted every ``metaint`` bytes.

Standard Icecast can only set ``StreamTitle``, which is why this relay exists:
it lets us emit the extra ``StreamUrl``/``inf``/``track_info``/``UTC``
fields the PAD service reads.
"""
from __future__ import annotations

import asyncio
import base64
import collections
import logging
from collections.abc import AsyncIterator, Callable

from .icy import metadata_block

log = logging.getLogger(__name__)

LISTENER_QUEUE_MAX = 256  # chunks; a listener this far behind is dropped


class StreamHub:
    def __init__(self, metaint: int = 8000, burst_bytes: int = 65536):
        self.metaint = metaint
        self.burst_bytes = burst_bytes
        self._burst: collections.deque[bytes] = collections.deque()
        self._burst_len = 0
        self._listeners: set[asyncio.Queue[bytes | None]] = set()
        self.source_connected = False
        self.source_info: dict[str, str] = {}
        self.bytes_in = 0

    @property
    def listener_count(self) -> int:
        return len(self._listeners)

    def publish(self, chunk: bytes) -> None:
        if not chunk:
            return
        self.bytes_in += len(chunk)
        self._burst.append(chunk)
        self._burst_len += len(chunk)
        while self._burst and self._burst_len - len(self._burst[0]) >= self.burst_bytes:
            self._burst_len -= len(self._burst.popleft())
        for q in list(self._listeners):
            if q.qsize() >= LISTENER_QUEUE_MAX:
                self._listeners.discard(q)
                q.put_nowait(None)
                continue
            q.put_nowait(chunk)

    async def listen(
        self, with_metadata: bool, metadata: Callable[[], str]
    ) -> AsyncIterator[bytes]:
        q: asyncio.Queue[bytes | None] = asyncio.Queue()
        for chunk in self._burst:
            q.put_nowait(chunk)
        self._listeners.add(q)
        until_meta = self.metaint
        try:
            while True:
                chunk = await q.get()
                if chunk is None:
                    return
                if not with_metadata:
                    yield chunk
                    continue
                out = bytearray()
                view = memoryview(chunk)
                while view:
                    take = min(until_meta, len(view))
                    out += view[:take]
                    view = view[take:]
                    until_meta -= take
                    if until_meta == 0:
                        out += metadata_block(metadata())
                        until_meta = self.metaint
                yield bytes(out)
        finally:
            self._listeners.discard(q)


class SourceServer:
    """Accepts one Icecast-protocol source connection and feeds the hub."""

    def __init__(self, hub: StreamHub, host: str, port: int, password: str, mount: str = ""):
        self.hub = hub
        self.host = host
        self.port = port
        self.password = password
        self.mount = mount
        self._server: asyncio.base_events.Server | None = None

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, self.host, self.port)
        log.info("Source ingest listening on %s:%s", self.host, self.port)

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()

    def _authorised(self, headers: dict[str, str]) -> bool:
        auth = headers.get("authorization", "")
        if not auth.lower().startswith("basic "):
            return False
        try:
            user, _, pw = base64.b64decode(auth[6:]).decode().partition(":")
        except Exception:
            return False
        return pw == self.password

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10)
        except Exception:
            writer.close()
            return
        lines = head.decode("latin-1").split("\r\n")
        method, _, rest = lines[0].partition(" ")
        path = rest.split(" ")[0]
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        async def reply(status: str, body: str = "") -> None:
            writer.write(f"HTTP/1.0 {status}\r\nServer: OpenStationManager\r\nContent-Length: {len(body)}\r\n\r\n{body}".encode())
            await writer.drain()

        if method == "GET" and path.startswith("/admin/"):
            # Liquidsoap may try to push title updates; metadata comes from the
            # scheduler instead, so accept and ignore.
            await reply("200 OK", "<?xml version=\"1.0\"?><iceresponse><return>1</return></iceresponse>")
            writer.close()
            return
        if method not in ("SOURCE", "PUT"):
            await reply("405 Method Not Allowed")
            writer.close()
            return
        if not self._authorised(headers):
            await reply("401 Unauthorized")
            writer.close()
            return
        if self.hub.source_connected:
            await reply("403 Forbidden", "Mountpoint in use")
            writer.close()
            return
        writer.write(b"HTTP/1.0 200 OK\r\nServer: OpenStationManager\r\n\r\n")
        await writer.drain()
        self.hub.source_connected = True
        self.hub.source_info = {k: v for k, v in headers.items() if k.startswith(("ice-", "icy-", "content-type"))}
        log.info("Source connected from %s (%s %s)", peer, method, path)
        chunked = headers.get("transfer-encoding", "").lower() == "chunked"
        try:
            if chunked:
                while True:
                    size_line = await reader.readline()
                    if not size_line:
                        break
                    size = int(size_line.split(b";")[0].strip() or b"0", 16)
                    if size == 0:
                        break
                    data = await reader.readexactly(size)
                    await reader.readexactly(2)
                    self.hub.publish(data)
            else:
                while True:
                    data = await reader.read(16384)
                    if not data:
                        break
                    self.hub.publish(data)
        except (asyncio.IncompleteReadError, ConnectionError) as exc:
            log.info("Source connection ended: %s", exc)
        finally:
            self.hub.source_connected = False
            log.info("Source disconnected")
            writer.close()
