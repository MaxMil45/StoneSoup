"""SS01 encoding and WebSocket transport."""

import asyncio
import ipaddress
import json
import re
import socket

import numpy as np
from stonesoup_webgpu_codec import HEADER, ROW, UPPER, FrameEncoder, _bound, unpack_frame  # noqa: F401
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed


class StoneSoupWebGPUStream(FrameEncoder):
    """The SS01 encoder from ``stonesoup_webgpu_codec`` plus a WebSocket sender."""

    async def run(self, socket, frames, hz=20):
        loop = asyncio.get_running_loop()
        deadline = loop.time()

        async def packets():
            if hasattr(frames, "__aiter__"):
                async for frame in frames:
                    yield frame
            else:
                for frame in frames:
                    yield frame

        async for frame in packets():
            await asyncio.sleep(max(0, deadline - loop.time()))
            await socket.send(frame)
            deadline = max(deadline + 1 / hz, loop.time())


def radar_residual(observed, predicted):
    # Preserve Stone Soup Bearing and Elevation arithmetic until after subtraction.
    return np.asarray(observed - predicted, dtype=float).ravel()


LOOPBACK = re.compile(r"https?://(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", re.I)
# The project's published viewer on GitHub Pages may read a local producer by default.
HOSTED_VIEWERS = ("https://maxmil45.github.io",)


def _loopback_address(text):
    if "%" in text:  # No scope suffixes: loopback needs none, and "%junk" is not an interface.
        return False
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    return (getattr(address, "ipv4_mapped", None) or address).is_loopback


def loopback_bind_addresses(host):
    """Resolve host once and return the numeric loopback addresses to bind, or raise ValueError.

    Accepts literal 127.0.0.0/8 and ::1 addresses (and ::ffff:127.0.0.0/104), and the name
    localhost when every address it resolves to is loopback. Everything else is refused,
    including "", "0.0.0.0", "::", other host names (whatever they resolve to), IPv6
    addresses in brackets and any address with a %scope suffix. Bind the returned
    addresses, not the name, so a resolver that answers differently later can't matter.
    """
    found = []
    if isinstance(host, str) and _loopback_address(host):
        found = [host]
    elif isinstance(host, str) and host.lower() in ("localhost", "localhost."):
        try:
            found = sorted({str(item[4][0]) for item in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)})
        except OSError:
            found = []
        if not all(_loopback_address(item) for item in found):
            found = []
    if not found:
        raise ValueError(
            f"Refusing to bind {host!r}: the frame server only listens on loopback "
            "(127.0.0.0/8, ::1 or localhost). To view a remote producer, keep it on 127.0.0.1 "
            "and forward the port, for example ssh -L 8765:127.0.0.1:8765 user@remote."
        )
    return found


def is_loopback_host(host):
    """True when loopback_bind_addresses accepts host."""
    try:
        loopback_bind_addresses(host)
    except ValueError:
        return False
    return True


_AUTHORITY = re.compile(r"(?:(localhost)\.?|([0-9]{1,3}(?:\.[0-9]{1,3}){3})|\[([0-9a-f:]+)\])(?::([0-9]{1,5}))?", re.I)


def _loopback_authority(value):
    """A complete Host header value: loopback host plus an optional port from 1 to 65535."""
    match = _AUTHORITY.fullmatch(value)
    if not match:
        return False
    name, ipv4, ipv6, port = match.groups()
    if ipv6 is not None:  # Any spelling of ::1 (for example [0:0:0:0:0:0:0:1]); no scopes, no mapped IPv4.
        try:
            if ipaddress.IPv6Address(ipv6) != ipaddress.IPv6Address("::1"):
                return False
        except ValueError:
            return False
    return (port is None or 1 <= int(port) <= 65535) and (ipv4 is None or _loopback_address(ipv4))


class SharedFeed:
    """Keep a snapshot for late joiners and drop old packets for slow clients."""

    def __init__(self):
        self.clients = {}
        self.latest = None

    async def send(self, socket, compare):
        queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=2)
        self.clients[queue] = compare
        try:
            if self.latest:
                await socket.send(self.latest[compare])
            while socket.close_code is None:
                try:
                    packet = await asyncio.wait_for(queue.get(), timeout=1)
                except TimeoutError:
                    continue
                await socket.send(packet)
        finally:
            del self.clients[queue]

    def publish(self, single, paired):
        self.latest = single, paired
        for queue, compare in self.clients.items():
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(self.latest[compare])


def frame_server(
    factory, *, metadata, host="127.0.0.1", port=8765, allow_origins=(), recording=None, viewer_mode="compare"
):
    """Create a loopback WebSocket and HTTP server for use as an async context manager.

    Pass a factory accepting a comparison flag and returning a packet iterable.
    Metadata may be a mapping or a callable returning one. Port zero selects a free port.
    """
    from .viewer import has_bundled_viewer, viewer_response

    bundled = has_bundled_viewer()
    bind = loopback_bind_addresses(host)

    async def client(socket):
        try:
            compare = socket.request.path.partition("?")[0] == "/compare"
            if isinstance(factory, SharedFeed):
                return await factory.send(socket, compare)
            frames = factory(compare)
            if asyncio.iscoroutine(frames):
                frames = await frames
            await StoneSoupWebGPUStream().run(socket, frames)
        except ConnectionClosed:
            pass

    # One origin check for every handshake and HTTP request, independent of the
    # websockets release. Requests without Origin come from non-browser clients.
    def process_request(connection, request):
        origins = request.headers.get_all("Origin")
        origin = origins[0] if origins else None
        hosts = request.headers.get_all("Host")
        # A page on a rebound DNS name reaches /metadata with a foreign Host and, being
        # same-origin, no Origin header.
        if len(hosts) != 1 or not _loopback_authority(hosts[0]):
            return connection.respond(403, "Forbidden: Host\n")
        if len(origins) > 1 or (
            origin is not None
            and not LOOPBACK.fullmatch(origin)
            and origin not in allow_origins
            and origin not in HOSTED_VIEWERS
        ):
            return connection.respond(403, "Forbidden: Origin\n")
        if recording is not None:
            return viewer_response(connection, request.path, "file", recording)
        if bundled and "Upgrade" not in request.headers and request.path != "/metadata":
            return viewer_response(connection, request.path, viewer_mode)
        if request.path == "/metadata":
            response = connection.respond(200, json.dumps(metadata() if callable(metadata) else metadata))
            del response.headers["Content-Type"]
            response.headers["Content-Type"] = "application/json"
            response.headers["Vary"] = "Origin"
            if origin:
                response.headers["Access-Control-Allow-Origin"] = origin
            return response
        return None

    return serve(client, bind[0] if len(bind) == 1 else bind, port, compression=None, process_request=process_request)


async def serve_frames(factory, *, metadata, host="127.0.0.1", port=8765, allow_origins=()):
    """Call factory(compare) for a fresh sync or async packet iterable per client."""
    async with frame_server(factory, metadata=metadata, host=host, port=port, allow_origins=allow_origins) as server:
        from .viewer import has_bundled_viewer

        address, bound = server.sockets[0].getsockname()[:2]
        authority = f"[{address}]:{bound}" if ":" in address else f"{address}:{bound}"
        print(f"Streaming ws://{authority}", flush=True)
        if has_bundled_viewer():
            print(f"Viewer http://{authority}/", flush=True)
        await server.serve_forever()
