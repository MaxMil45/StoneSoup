# Security

## Reporting a problem

Report a vulnerability privately through [GitHub's security advisory form](https://github.com/MaxMil45/StoneSoup/security/advisories/new). If that form is not available, open an issue that says only that you have a security report and leave out the details and any recording until a maintainer replies. Don't attach recordings that contain real labels or locations to public issues.

## Threat model

The producer streams tracker state to a viewer on the same machine. It assumes the machine's local user is trusted and defends against two other parties: a web page open in the user's browser, and anyone on the network.

### What the producer accepts

This covers `frame_server` and `serve_frames` in `stonesoup_webgpu/stream.py`, `monitor()`, and the demo (`backend/stream.py`), which all share one request check.

- **Bind address:** loopback only. `frame_server` and `serve_frames` raise `ValueError` for any other `host`. Accepted values are literal addresses in 127.0.0.0/8 or `::1` (and `::ffff:` forms of 127.0.0.0/8), and `localhost` when every address it resolves to is loopback. `localhost` is resolved once and the server binds those numeric addresses. A `%scope` suffix is refused. Refused values include `""`, `0.0.0.0`, `::`, every other host name even if it resolves to loopback, and addresses on a LAN. `monitor()` has no `host` argument and binds `127.0.0.1`.
- **Origin:** a request carrying an `Origin` header is answered with HTTP 403 unless the origin is `http` or `https` on `localhost`, `127.0.0.1` or `[::1]` at any port, the hosted viewer `https://maxmil45.github.io`, or an exact string in `allow_origins` (the demo's `--allow-origin`). More than one `Origin` header is refused. This applies to the WebSocket handshake and to `/metadata`. A request without `Origin`, such as `curl` or a Python client, is accepted, because only browsers are obliged to send it.
- **Host:** a request must carry exactly one `Host` header, whose whole value is `localhost` (any case, one optional trailing dot), a 127.0.0.0/8 address or `[::1]`, with an optional port from 1 to 65535 and nothing else. Anything else, including a missing or repeated `Host`, is answered with HTTP 403. A page served from a name that an attacker has pointed at 127.0.0.1 (DNS rebinding) sends its own name as `Host`, and its same-origin GET of `/metadata` sends no `Origin`, so the origin check alone doesn't stop it. (Browsers always send `Origin` on a WebSocket handshake, so the socket was already covered by the origin check.) The 403 body says `Forbidden: Origin` or `Forbidden: Host`.
- **CORS:** `/metadata` echoes an allowed `Origin` in `Access-Control-Allow-Origin`. Nothing else is exposed over HTTP.

### What this does not do

- It doesn't authenticate anyone. Any program running as any user on the machine can connect to the port and read the stream. On a shared machine, other local users can too.
- The origin and host checks protect against browser pages only. They don't stop a local process that sets or omits headers.
- There is no encryption. Loopback traffic doesn't leave the machine.
- A producer stream shows tracker positions, covariances, track labels and, when supplied, ground truth. Treat it as sensitive if the tracks are.

### Remote viewing

Keep the producer on loopback and forward the port instead of exposing it, for example `ssh -L 8765:127.0.0.1:8765 user@remote`, then open the viewer on your own machine. The forwarded connection arrives as `localhost`, so it passes the checks above. A URL token was considered and dropped: it would end up in server and browser logs, and the viewer drops query parameters when it polls `/metadata`. Documentation for forwarding is planned in task 29 of the [roadmap](https://github.com/MaxMil45/StoneSoup/blob/main/docs/roadmap.md).

### Recordings and links

A recording (SSR1 or SSR2) is data the viewer decodes. The viewer code does not evaluate it as code, and track names, the scenario name, attribution and the origin name have control characters removed, are truncated, and are escaped before they reach the page. The decoder rejects lengths it does not expect. A malicious recording can still:

- show invented or misleading numbers, tracks, labels, scores or locations. The viewer cannot tell a real producer's output from a fabricated file.
- use up to the viewer's limits: 32 MiB per recording file and 1,024 tracks per frame, which together allow at most 255 frames of 1,024 tracks (a 1,600-frame file of that size is over the cap and refused whole). A file over 32 MiB opened from disk is refused before it is read. A file opened through `?recording=` is currently downloaded in full before the size check (roadmap task 20). The 128 MiB decoded-memory budget applies only to the live or detached review window. A decoded recording is not held to it: opening a 255-frame, 1,024-track file used about 150 MB of heap in Chrome (see [performance](https://github.com/MaxMil45/StoneSoup/blob/main/docs/performance.md)), so a recording can use more memory than the live window would.

A link can name where the viewer connects. `?producer=ws://host:port/path` makes the viewer open a WebSocket and fetch `/metadata` from that address, and `?recording=<url>` makes it fetch that URL, so open links from people you trust and read the address first.
