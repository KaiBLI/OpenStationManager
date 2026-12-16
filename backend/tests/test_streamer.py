# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio
import base64

from osm.streamer import SourceServer, StreamHub


def test_source_ingest_and_metadata_interleave():
    async def run():
        hub = StreamHub(metaint=100, burst_bytes=0)
        server = SourceServer(hub, "127.0.0.1", 0, "pw")
        server.port = 0
        srv = await asyncio.start_server(server._handle, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]

        # wrong password
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(b"SOURCE /live HTTP/1.0\r\nAuthorization: Basic " + base64.b64encode(b"source:no") + b"\r\n\r\n")
        await w.drain()
        assert b"401" in await r.readline()
        w.close()

        listener = hub.listen(True, lambda: "StreamTitle='X';")
        first = asyncio.ensure_future(listener.__anext__())
        await asyncio.sleep(0)

        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(b"PUT /live HTTP/1.1\r\nAuthorization: Basic " + base64.b64encode(b"source:pw")
                + b"\r\nContent-Type: audio/mpeg\r\n\r\n")
        await w.drain()
        assert b"200" in await r.readline()
        w.write(b"a" * 250)
        await w.drain()

        got = b""
        got += await asyncio.wait_for(first, 2)
        while len(got) < 250 + 2 * 17:
            got += await asyncio.wait_for(listener.__anext__(), 2)
        block = bytes([1]) + b"StreamTitle='X';"
        assert got[:100] == b"a" * 100
        assert got[100:117] == block
        assert got[117:217] == b"a" * 100
        assert got[217:234] == block
        assert hub.source_connected
        w.close()
        await asyncio.sleep(0.05)
        assert not hub.source_connected
        srv.close()

    asyncio.run(run())
