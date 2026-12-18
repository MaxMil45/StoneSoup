import asyncio
import json
from http.client import HTTPConnection

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from stream import LiveFeed, frame_server, metadata, unpack_frame


def test_origins_and_metadata(radar_packets):
    packet = radar_packets[0]
    origin = "http://localhost:5173"
    info = metadata("radar")

    async def run():
        async with frame_server(lambda compare: [packet], metadata=info, port=0) as server:
            port = server.sockets[0].getsockname()[1]
            url = f"ws://127.0.0.1:{port}/compare"
            with pytest.raises(InvalidStatus) as error:
                async with connect(url, origin="https://foreign.example"):
                    pass
            assert error.value.response.status_code == 403
            async with connect(url, origin=origin) as socket:
                assert await socket.recv() == packet

            def fetch():
                conn = HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/metadata", headers={"Origin": origin})
                with conn.getresponse() as response:
                    assert response.status == 200
                    assert response.getheader("Access-Control-Allow-Origin") == origin
                    assert json.load(response) == info
                conn.close()

            await asyncio.to_thread(fetch)

    asyncio.run(run())


def test_live_shared_clock():
    async def run():
        feed = LiveFeed("linear", 2, 17)
        async with frame_server(feed, metadata=feed.info, port=0) as server:
            port = server.sockets[0].getsockname()[1]
            url = f"ws://127.0.0.1:{port}"
            clock = asyncio.create_task(feed.run())
            try:
                async with asyncio.timeout(5), connect(url) as first:
                    for _ in range(4):
                        await first.recv()
                    async with connect(url + "/compare") as late:
                        packet = await late.recv()
                        seq, _, _ = unpack_frame(packet[:272])
                        assert seq >= 3
                        # Compare the next tick since the initial snapshot may already
                        # have been consumed on the first connection.
                        packet = await late.recv()
                        root = await first.recv()
                        while unpack_frame(root)[0] < unpack_frame(packet[:272])[0]:
                            root = await first.recv()
                        assert packet.startswith(root)

                    def fetch():
                        conn = HTTPConnection("127.0.0.1", port, timeout=3)
                        conn.request("GET", "/metadata")
                        with conn.getresponse() as response:
                            info = json.load(response)
                        conn.close()
                        return info

                    info = await asyncio.to_thread(fetch)
                    assert info["mode"] == "live" and info["seed"] == 17
                    assert info["tick"] > seq and info["active_tracks"] == 2
            finally:
                clock.cancel()
                await asyncio.gather(clock, return_exceptions=True)

    asyncio.run(run())


def test_bundled_http_routes(tmp_path, monkeypatch):
    from stonesoup_webgpu import viewer

    monkeypatch.setattr(viewer, "VIEWER_DIR", tmp_path)
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/app.js").write_bytes(b"app")
    (tmp_path / "index.html").write_bytes(b"<head></head>")
    (tmp_path / "private").write_bytes(b"secret")

    async def run(recording):
        async with frame_server(lambda compare: [b"live"], metadata={}, port=0, recording=recording) as server:
            port = server.sockets[0].getsockname()[1]

            def get(path, headers=None):
                conn = HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", path, headers=headers or {})
                with conn.getresponse() as response:
                    return response.status, response.read()

            fetch = asyncio.to_thread
            assert (b"file" if recording else b"compare") in (await fetch(get, "/?x"))[1]
            assert await fetch(get, "/assets/app.js") == (200, b"app")
            assert (await fetch(get, "/", {"Origin": "https://bad.example"}))[0] == 403
            for path in ("/private", "/assets/../private", "/assets/%2e%2e/private"):
                assert (await fetch(get, path))[0] == 404
            if recording:
                assert await fetch(get, "/recording.ssr") == (200, recording)
                assert (await fetch(get, "/metadata"))[0] == 404
            else:
                async with connect(f"ws://127.0.0.1:{port}/") as socket:
                    assert await socket.recv() == b"live"

    asyncio.run(run(None))
    asyncio.run(run(b"SSR2"))
