"""Local access: loopback-only binds, and Origin and Host checks through all three entry points."""
import asyncio
import inspect
import json
import socket
import sys
from contextlib import asynccontextmanager
from http.client import HTTPConnection

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from stonesoup_webgpu import monitor
from stonesoup_webgpu.stream import frame_server, is_loopback_host, serve_frames
from test_monitor import endless

monitor_module = sys.modules["stonesoup_webgpu.monitor"]  # The package attribute is the function.

PACKET = b"x" * 16
INFO = {"format_version": 1, "scenario": "access"}
OFFERED = "https://viewer.example"


@pytest.mark.parametrize("host", [
    "127.0.0.1", "127.0.0.2", "127.255.255.254", "::1", "localhost", "LOCALHOST", "localhost.",
    "::ffff:127.0.0.1",
])
def test_loopback_hosts_are_accepted(host):
    assert is_loopback_host(host)


@pytest.mark.parametrize("host", [
    "", None, 8765, "0.0.0.0", "::", "192.168.1.5", "10.0.0.1", "128.0.0.1", "126.255.255.255",
    "8.8.8.8", "example.com", "127.0.0.1.example.com", "localhost.example.com", "[::1]",
    "::ffff:10.0.0.1", "127.1", "0x7f.0.0.1", "127.0.0.1:8765", "localhost\n",
])
def test_other_hosts_are_refused(host):
    assert not is_loopback_host(host)


def test_localhost_must_resolve_to_loopback_only(monkeypatch):
    def resolve(addresses):
        return lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, 0)) for a in addresses]
    monkeypatch.setattr(socket, "getaddrinfo", resolve(["127.0.0.1", "10.1.2.3"]))
    assert not is_loopback_host("localhost")
    monkeypatch.setattr(socket, "getaddrinfo", resolve([]))
    assert not is_loopback_host("localhost")

    def fail(*args, **kwargs):
        raise socket.gaierror("no such host")
    monkeypatch.setattr(socket, "getaddrinfo", fail)
    assert not is_loopback_host("localhost")
    assert is_loopback_host("127.0.0.1")  # Literals never need resolution.


@pytest.mark.parametrize("host", ["0.0.0.0", "", "::", "192.168.1.5", "example.com"])
def test_frame_server_and_serve_frames_reject_non_loopback_binds(host):
    with pytest.raises(ValueError, match="Refusing to bind .*loopback.*ssh -L"):
        frame_server(lambda compare: [PACKET], metadata=INFO, host=host, port=0)
    with pytest.raises(ValueError, match="Refusing to bind"):
        asyncio.run(serve_frames(lambda compare: [PACKET], metadata=INFO, host=host, port=0))


def test_frame_server_binds_loopback_by_default():
    assert inspect.signature(frame_server).parameters["host"].default == "127.0.0.1"

    async def run():
        async with frame_server(lambda compare: [PACKET], metadata=INFO, port=0) as server:
            assert {s.getsockname()[0] for s in server.sockets} == {"127.0.0.1"}
    asyncio.run(run())


def test_monitor_has_no_host_argument_and_binds_loopback(monkeypatch):
    assert "host" not in inspect.signature(monitor).parameters
    with pytest.raises(TypeError):
        monitor(endless(), host="0.0.0.0", port=0, block=False)
    seen = {}
    real = monitor_module.frame_server

    def spy(*args, **kwargs):
        seen.update(kwargs)
        server = real(*args, **kwargs)
        seen["server"] = server
        return server
    monkeypatch.setattr(monitor_module, "frame_server", spy)
    handle = monitor(endless(), port=0, rate_hz=1000, block=False)
    try:
        assert "host" not in seen  # So the 127.0.0.1 default applies.
        assert handle.url.startswith("ws://127.0.0.1:")
    finally:
        handle.stop()


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@asynccontextmanager
async def entry(kind):
    """Yield the port of a running server started through one of the three entry points."""
    if kind == "frame_server":
        async with frame_server(lambda compare: [PACKET] * 1000, metadata=INFO, port=0,
                                allow_origins=(OFFERED,)) as server:
            yield server.sockets[0].getsockname()[1]
    elif kind == "serve_frames":
        port = free_port()
        task = asyncio.create_task(serve_frames(lambda compare: [PACKET] * 1000, metadata=INFO,
                                                port=port, allow_origins=(OFFERED,)))
        try:
            for _ in range(100):
                try:
                    _, writer = await asyncio.open_connection("127.0.0.1", port)
                    writer.close()
                    break
                except OSError:
                    await asyncio.sleep(0.05)
            yield port
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    else:
        handle = await asyncio.to_thread(
            lambda: monitor(endless(), port=0, rate_hz=1000, block=False, allow_origins=(OFFERED,)))
        try:
            yield int(handle.url.rsplit(":", 1)[1])
        finally:
            await asyncio.to_thread(handle.stop)


KINDS = ["frame_server", "serve_frames", "monitor"]
ALLOWED = ["http://localhost:5173", "http://127.0.0.1:8765", "https://[::1]:3000", "https://maxmil45.github.io", OFFERED]
DENIED = ["https://foreign.example", "http://localhost.evil.example", "http://127.0.0.1.evil.example:8765",
          "http://127.0.0.2:8765", "null", "http://localhost:99999x", "file://"]


def fetch(port, origin=None, host=None, path="/metadata"):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.putrequest("GET", path, skip_host=host is not None)
    if host is not None:
        conn.putheader("Host", host)
    if origin is not None:
        conn.putheader("Origin", origin)
    conn.endheaders()
    with conn.getresponse() as response:
        body = response.read()
        result = response.status, response.getheader("Access-Control-Allow-Origin"), body
    conn.close()
    return result


async def websocket(port, origin=None, host=None):
    extra = {"Host": host} if host else None
    async with asyncio.timeout(5), connect(f"ws://127.0.0.1:{port}/compare", origin=origin,
                                           additional_headers=extra) as socket_:
        return await socket_.recv()


@pytest.mark.parametrize("kind", KINDS)
def test_origin_checks_for_websocket_and_metadata(kind):
    async def run():
        async with entry(kind) as port:
            for origin in ALLOWED:
                assert await websocket(port, origin)
                status, cors, body = await asyncio.to_thread(fetch, port, origin)
                assert status == 200 and cors == origin and json.loads(body)["scenario"]
            assert await websocket(port)  # Absent Origin: a non-browser client.
            status, cors, body = await asyncio.to_thread(fetch, port)
            assert status == 200 and cors is None and json.loads(body)["format_version"] == 1
            for origin in DENIED:
                with pytest.raises(InvalidStatus) as error:
                    await websocket(port, origin)
                assert error.value.response.status_code == 403
                status, cors, _ = await asyncio.to_thread(fetch, port, origin)
                assert status == 403 and cors is None
    asyncio.run(run())


@pytest.mark.parametrize("kind", KINDS)
def test_host_header_must_be_loopback(kind):
    async def run():
        async with entry(kind) as port:
            for host in (f"localhost:{port}", f"127.0.0.1:{port}", f"[::1]:{port}", "LOCALHOST"):
                assert (await asyncio.to_thread(fetch, port, None, host))[0] == 200
            for host in (f"rebound.example:{port}", f"127.0.0.1.example:{port}", f"192.168.1.5:{port}", ""):
                status, cors, _ = await asyncio.to_thread(fetch, port, None, host)
                assert status == 403 and cors is None
            with pytest.raises(InvalidStatus) as error:
                await websocket(port, host=f"rebound.example:{port}")
            assert error.value.response.status_code == 403
    asyncio.run(run())
