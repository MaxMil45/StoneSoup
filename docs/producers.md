# Writing a producer

How to feed the viewer from your own code. For Stone Soup trackers, `monitor()` in the [README](https://github.com/MaxMil45/StoneSoup/blob/main/README.md#monitor-your-own-stone-soup-tracker) does this for you. Byte layouts are in [formats.md](formats.md).

## External producers

With the demo stopped, run `backend/.venv/Scripts/python examples/producer.py` from the repository root (use `backend/.venv/bin/python` on Unix). In frontend run `npm run dev`. Open [the root feed](http://localhost:5173/?producer=ws://127.0.0.1:8765/) on the port Vite prints. The example tracks four orbiting targets indefinitely with its own EKF and serves single frames on both paths.

Use `?producer=ws://host:port/path` or `wss://` to override the default `ws://127.0.0.1:8765/compare`. URL-encode the value if it contains query parameters. The viewer fetches `/metadata` at the same host and port over HTTP or HTTPS and retries dropped sockets.

- Import `serve_frames` and `StoneSoupWebGPUStream` from `stonesoup_webgpu`. Run `asyncio.run(serve_frames(factory, metadata=info))`. Each connection calls `factory(compare)` with True for /compare. Return a fresh iterable or async iterable of binary packets. Keep slow computation off the event loop.
- Supply one packet every 50 ms (the helper paces sends at 20 Hz). Use the exact [SS01 layout](formats.md#ss01-binary-format), or concatenate matching EKF and UKF frames and truth as described under [Comparison and recording formats](formats.md#comparison-and-recording-formats). Match sequence, seconds, count and ID order across filters. Single frames can also carry the optional truth suffix described below.
- Use 0 to 1,024 unique uint32 IDs per tick. Keep each ID stable for its target. Tracks can appear or disappear. Supply finite ENU states, a covariance whose float32 values are finite and whose east, north and up block is positive definite (the viewer runs an unpivoted float64 Cholesky and rejects the frame if any pre-square-root pivot is at or below `1e-12` of the block's largest diagonal entry; a full 6×6 covariance that fails the same whole-matrix test is drawn without NEES) and a fresh NIS per update (three DOF unless you pass `dofs`). When using `monitor()` with ground truth, `gospa_order` must be in `[1, 10]` (default `1`; Stone Soup users normally use `1` or `2`).
- Pass a JSON object or zero-argument callable as metadata. See [Local access and metadata](formats.md#local-access-and-metadata) for the demo fields. For a live tracker, supply `format_version: 1`, a short `scenario` name, `rate_hz: 20`, `filters` and the nominal `track_count`. Omit inapplicable loop fields. The badge keeps up to 32 ASCII letters, digits, spaces, dots, underscores and hyphens, falling back to UNKNOWN SOURCE.
- The helper binds 127.0.0.1:8765 by default. `frame_server` and `serve_frames` raise `ValueError` for a `host` that is not loopback (127.0.0.0/8, `::1` or `localhost`), so `host="0.0.0.0"` no longer works: forward the port over SSH instead. Both HTTP and WebSocket requests accept loopback browser origins, the hosted viewer at https://maxmil45.github.io and clients without Origin, and refuse a missing, repeated or non-loopback Host header with HTTP 403. Pass exact additional viewer origins in `allow_origins` or use the demo's repeatable `--allow-origin`.
- **Compatibility change (unreleased, after 0.2.0):** before, `host` accepted any address, including `0.0.0.0`, and the Host header was not checked. A producer that bound a LAN address, or that a browser reached through a non-loopback name, now fails with a clear error or HTTP 403. `monitor()` is unchanged. `stonesoup_webgpu.stream.is_loopback_host(host)` is the check.

## Without Stone Soup

`pip install "git+https://github.com/MaxMil45/StoneSoup#subdirectory=codec"` installs `stonesoup-webgpu-codec`, which needs only numpy and scipy. `FrameEncoder.encode({id: (mean, covariance)}, {id: nis}, seconds, filter_type)` writes an SS01 frame from plain arrays, `pack_frame` writes explicit scores with numpy only, and `pack_recording(packets, metadata)` writes an SSR2 file. The filter type defaults to generic (`0`), so a producer that is not an EKF does not claim to be one; use `FILTER_PARTICLE` for a particle filter, or one code per track with a mapping. The main package ships the same module, and `StoneSoupWebGPUStream` is the encoder with a WebSocket sender (its `plot_tracks` default stays `1`). The named golden frame is in `tests/fixtures/golden_frame.json` (inputs and bytes) and `tests/fixtures/golden.ssr`; `scripts/make_golden.py` rewrites both.

## From TypeScript

`frontend/producer/codec.ts` has no DOM or Node imports and runs in a browser or Node: `packFrame(seq, seconds, rows)` writes an SS01 packet and `packRecording(packets, metadata)` an SSR2 file (a browser can offer it as a download). Rows take `id`, `mean`, `cov` (36 or 21 numbers, or rows of 6), optional `filter` (default generic), `dof` and `flags`, and scores `nis`, `avg` and `limit`, which are NaN or omitted for an unscored row. `frontend/producer/server.ts` exports `serveFrames({frames, port, hz, metadata, allowOrigins})`, a send-only Node WebSocket server on 127.0.0.1 with the Host and Origin checks of the Python server; it starts when the first viewer connects and `await server.close()` stops it. The TypeScript and Python writers share `tests/fixtures/golden_frame.json`, and tests compare the bytes of the golden frame and recording in Python, in Node and in Chrome. Metadata that contains non-ASCII text serialises differently in the two languages (Python escapes it), and both forms are valid JSON.

## Producer API

Create a StoneSoupWebGPUStream per independent sequence. Supply one fresh NIS per track per call. Keep IDs stable and use positive definite covariances. For a custom websockets handler with an iterable of observations, use

```python
from stream import StoneSoupWebGPUStream

async def publish(socket, observations):
    stream = StoneSoupWebGPUStream(window=10, dof=3)
    frames = (stream.plot_tracks(states, scores, seconds)
              for seconds, states, scores in observations)
    await stream.run(socket, frames, hz=20)
```

Both mappings use integer track IDs. States are Stone Soup Gaussian states or tracks exposing state_vector and covar. Omitting an ID from the state mapping clears its scoring history. A missing score for a present track raises ValueError unless its ID is in `coasting` and has a previous score. `dof` sets the default measurement DOF for a row, and `plot_tracks(..., dofs={id: dof})` overrides it per track and call. A window that mixes DOFs averages NIS as sum(NIS)/n against χ²(sum of DOFs, 0.95)/n. The demo viewer assumes 20 Hz and at most 1,024 tracks.
