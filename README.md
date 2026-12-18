# stonesoup-webgpu

[![CI](https://github.com/MaxMil45/StoneSoup/actions/workflows/ci.yml/badge.svg)](https://github.com/MaxMil45/StoneSoup/actions/workflows/ci.yml)

A live, GPU-rendered consistency monitor for [Stone Soup](https://github.com/dstl/Stone-Soup) trackers. Stone Soup's plotters show results after the fact. This viewer streams a running tracker at 20 Hz and draws every track's covariance as a 3-D Gaussian volume. It flags filter inconsistency as it happens, using NIS/ANIS from innovations and, with ground truth, NEES/ANEES. Sessions save as small recordings anyone can open in a browser.

![Radar sample at 19.15 s: 25 tracks drawn as covariance volumes over the 5 km grid, with T-01 selected after its unmodelled turn, its truth trail, and EKF versus UKF NEES in the inspector](https://raw.githubusercontent.com/MaxMil45/StoneSoup/main/docs/hero.png)

**Open the viewer:** https://maxmil45.github.io/StoneSoup/ (Chrome or Edge with WebGPU). Pick a recording from **Samples** or drop an `.ssr` file onto the page. Nothing is uploaded.

**Share a session as a link:** put the `.ssr` anywhere served over HTTPS with CORS, such as a file in a GitHub repo, and add it as `?recording=`. For example, this link opens the radar sample: [maxmil45.github.io/StoneSoup/?recording=…radar.ssr](https://maxmil45.github.io/StoneSoup/?recording=https%3A%2F%2Fraw.githubusercontent.com%2FMaxMil45%2FStoneSoup%2Fmain%2Fexamples%2Fradar.ssr). The recording is fetched by the viewer's browser and nothing is uploaded.

**Monitor your tracker:** `pip install stonesoup-webgpu`, then `monitor(tracker)`. See [Monitor your own Stone Soup tracker](#monitor-your-own-stone-soup-tracker).

The bundled demo renders a deterministic 40-second Stone Soup simulation on a loop or opens a local recording. Each WebSocket client starts at zero with its own playback clock. The default demo computes the 800 paired frames once on demand in a worker thread and shares the cached packets across clients and loops. The UI uses WebGPU only.

## Inspect the example without Python

Open the [hosted viewer](https://maxmil45.github.io/StoneSoup/) and choose **Samples → Linear · unmodelled turn**, or locally run `npm ci` and `npm run dev` in frontend and open [turn.ssr](https://github.com/MaxMil45/StoneSoup/blob/main/examples/turn.ssr) with **Open session** or by dropping it on the page. **Samples → Radar · EKF vs UKF** is [radar.ssr](https://github.com/MaxMil45/StoneSoup/blob/main/examples/radar.ssr), a full radar loop recorded as SSR2 with its scenario metadata. Press Play or scrub to 19.15 s. Select T-01 and click **Follow**. The violet cross and trail show the simulated position and true path. The connecting segment shows the displacement from the estimate. Toggle **Truth** to hide the overlay.

The inspector compares instantaneous Euclidean position errors in metres. Click **EKF** or **UKF** to switch all estimates, covariance shells, alerts, history and CSV output. Both filters receive the same observations and prior. The constant-velocity and Cartesian measurement models are linear, so the extended and unscented filters agree within floating-point precision. The unmodeled turn affects both. At 19.15 s the position error is about 355.47 m.

**Save session** captures the whole buffered review window including both filters and truth when available. Opening a file pauses at its first frame. Play runs at 20 Hz and stops at the end. Live data continues buffering separately. **Live** switches back when connected. Files stay local. The viewer accepts up to 1,600 frames and 32 MiB.

## Run locally

Install Python 3.11+, Node 24+ and Chrome or Edge (WebGPU). Then, on Windows, double-click **start.bat** or run

```powershell
.\start.ps1                 # default linear demo
.\start.ps1 -Scenario radar # nonlinear radar comparison
```

On macOS or Linux run `./start.sh` or `./start.sh radar`. The first run creates backend/.venv and installs the Python and viewer packages. The script then starts the producer, opens the viewer in your browser and stops both on Ctrl+C.

To run the pieces by hand, start `backend/.venv/Scripts/python backend/stream.py` (add `--scenario radar` if wanted) and, in another terminal, `npm run dev -- --host 127.0.0.1` from frontend.

Drag to orbit, Shift-drag or right-drag to pan, and scroll to zoom. Click a track or use the selector. P95 measures the last 120 animation frame intervals.

## Live aircraft (ADS-B)

Run `python examples/adsb_live.py --airport LHR` and connect the viewer to the local monitor. The example polls every 5 seconds within 30 nautical miles. Use `--airport JFK`, or supply `--lat` and `--lon` together. Options include `--radius` (nautical miles), `--interval` (at least 1 second), `--port` and `--ground`. Use `--record 30` to write 30 scans to an SSR2 file in the system temporary directory instead of streaming.

One constant-velocity Kalman filter follows each ICAO address. Real turns and changes in speed can raise ANIS alerts. During gaps the clouds dim and grow as uncertainty increases. The example backs off on request errors and drops tracks after 60 seconds without a fresh fix. It subtracts `seen_pos` from the snapshot time and honours HTTP 429 `Retry-After`. The [keyless quota](https://www.adsb.lol/docs/open-data/api) of 500 requests per IP per day lasts about 42 minutes at this rate. Timing jitter, approximate measurement noise and fallback to barometric altitude can also cause alerts. This is a tracking demonstration, unsuitable for navigation.

Data: adsb.lol (ODbL)

## Monitor your own Stone Soup tracker

Install with Python 3.11 or newer:

```bash
pip install stonesoup-webgpu
```

To try changes that are not released yet, install from the repository instead: `pip install git+https://github.com/MaxMil45/StoneSoup`.

Pass an existing Stone Soup tracker (anything yielding `(time, tracks)`, such as `MultiTargetTracker`) to the monitor, then open the [hosted viewer](https://maxmil45.github.io/StoneSoup/) or a local one:

```python
from stonesoup_webgpu import monitor

tracker = MultiTargetTracker(initiator=..., deleter=..., detector=...,
                             data_associator=..., updater=...)
monitor(tracker, name="My tracker")  # streams ws://127.0.0.1:8765 until the tracker ends
```

For a complete runnable example with clutter, GNN association, initiation and deletion, run `python examples/stonesoup_tracker.py` from the repository.

- **Feed:** the tracker runs in a worker thread. All viewers share one live feed, paced at `rate_hz` (default 20), and frame time follows the tracker's timestamps.
- **NIS:** each Gaussian update needs a single hypothesis with a measurement prediction. NIS is computed from the innovation and its predicted covariance, using Stone Soup's angle arithmetic.
- **Timing:** Updates after the previous scan and up to and including the current scan are drawn at their own update time.
- **Missed detections:** with `coast=True` (default), a current Gaussian prediction after an update keeps the track visible and preserves the ANIS window. The inspector dims the last NIS and ANIS, the plot leaves a gap and no alert fires. Missing states and `coast=False` omit missed tracks and reset their history.
- **Labels:** pass `label(track)` returning a string or None. By default the monitor checks track metadata for `label`, `name`, then `callsign`. Labels are limited to 16 printable characters. The viewer refreshes `/metadata` every two seconds and merges `labels` and `compare_labels` (tracker B), keyed by decimal track ID. Each map holds up to 2,048 recent entries within a 30,000-byte budget. Save session includes these maps and optional `attribution` in SSR2.
- **Measurement dimension:** it sets the chi-square bounds and must stay fixed across the stream. ANIS averages up to ten consecutive scores against a 95% upper bound.
- **State order:** `[x, vx, y, vy, z, vz]` in local ENU metres and m/s. Four-dimensional `[x, vx, y, vy]` states are drawn with zero altitude and unit vertical variance.
- **Track IDs:** Stone Soup track IDs map to stable integer IDs for the session.
- **Endpoints:** With one tracker, `/` and `/compare` receive the same single-filter frames.
- **Ground truth:** pass `monitor(tracker, truths=truth)` with the same ground-truth simulator used by the detector. The monitor reads its current paths without advancing it. A collection of `GroundTruthPath` objects or a callable `truths(timestamp)` returning paths also works. Use the same state order and dimensions as the tracker.
- **Association:** only exact timestamp matches qualify. Consecutive updates keep their previous path within the association gate (default 200 m). Set `truth_gate` to a positive, finite distance in metres for both trackers. The monitor reports it as `truth_gate_m` in `/metadata`. Remaining tracks and paths are matched one-to-one within that gate, maximizing match count then minimizing total Euclidean position distance. Coasting retains eligibility. An omitted track releases its match.
- **NEES:** matched tracks gain a truth overlay and NEES. ANEES and its 95% interval use the matched count. Association and gating can bias scores. The six-dimensional reference limits are illustrative for padded 2D states.
- **Origins:** browser access is limited to loopback origins and the hosted viewer at `https://maxmil45.github.io`. Pass `allow_origins=("https://your-viewer.example",)` to permit another one.
- **Chrome:** the hosted page reaches your local producer at `127.0.0.1`, so Chrome may ask once for permission to access devices on your local network.

Scans with no tracks appear as an empty scene. More than 1,024 encoded rows per tracker in one scan raise `ValueError`.

By default, `monitor` blocks until the tracker finishes. Stop an endless simulation with Ctrl+C.

### Compare two trackers

```python
monitor(tracker_a, compare=tracker_b, name="Nominal", compare_name="High Q", truths=truth)
```

The monitor iterates `tracker_a.detector` once and calls both trackers' `update_tracker(time, detections)` with the same set each scan. It ignores `tracker_b.detector`. Both trackers must treat detections as read-only and return the scan timestamp. Each has independent IDs, innovation history and truth matches. Equal numeric IDs need not refer to the same target.

The root feed carries tracker A. Open `/compare` (the viewer default) for both. The inspector compares track and alert counts, plus matched counts, ANEES with its 95% interval and mean position error when truth is available. Select a tracker to switch the scene, history and CSV, which has one `nees` column in this mode. Metadata reports `comparison: "trackers"` and lists `filters`, `active_tracks` and `total_tracks_created` in A, B order.

Run `python examples/compare_trackers.py` or choose **Samples → Two trackers · process noise** to open [compare.ssr](https://github.com/MaxMil45/StoneSoup/blob/main/examples/compare.ssr). Both trackers use GNN assignment. High Q assumes more process noise and requires five hits for confirmation instead of three. Run `python examples/compare_trackers.py --record` to regenerate the 240-scan sample with seed 42.

### In Jupyter

Run the [example notebook](https://github.com/MaxMil45/StoneSoup/blob/main/examples/notebook.ipynb) with a local kernel.
Display the handle to see the viewer. If the browser blocks the embed, use the **Open viewer** link.
In a later cell, call `handle.stop()` to release the port or `handle.wait()` to wait for completion.
Both methods re-raise tracker errors.

```python
handle = monitor(tracker, truths=truth, block=False)
handle
```

## Live mode

Run `.\start.ps1 -Live` or `./start.sh --live`. For radar try `.\start.ps1 -Live -Scenario radar -Tracks 16` or `./start.sh --live radar 16`. To reproduce a run, start the backend directly with `python backend/stream.py --live --scenario radar --tracks 16 --seed 13`. The producer prints its random unsigned 32-bit seed when you omit `--seed`.

One worker computes both filters once per tick, even without viewers. Both endpoints share a clock. Joining or reconnecting gives you the latest frame. A slow socket has two pending frames and loses the oldest on overflow. Simulation time is always tick / 20 seconds. The uint32 sequence lasts about 6.8 years at 20 Hz. The default loop still restarts independently for each connection every 40 seconds.

Tracks enter at an edge of the 5 × 5 km square and head inward. Each has a 20% chance of a scheduled unmodelled 90° turn between 7 and 20 seconds of age. Leaving the square or reaching 60 seconds retires the ID permanently and immediately creates a replacement. Select an earlier frame to inspect an ended track. CSV includes only frames where that ID existed. SSR2 preserves the live mode and seed.

On a Windows host, 100 ticks after 20 warm-up ticks with 25 tracks, seed 13 and both filters averaged 13.8 ms linear and 38.3 ms radar against a 50 ms budget. Live linear defaults to 25 tracks and allows up to 32. Live radar defaults to 20 and allows up to 25 with a warning; at 25 radar tracks a loaded test machine ran at 17.6 Hz and fell 6.3 s behind in 40 s. For slower machines reduce `--tracks` if `lag_ms` keeps growing. This measures how late the latest frame was against the shared schedule. The producer catches up without skipping simulation steps. Live `/metadata` replaces loop duration and tick count with `tick`, `active_tracks`, `total_tracks_created` and `lag_ms`, and reports `mode` and `seed`.

## External producers

With the demo stopped, run `backend/.venv/Scripts/python examples/producer.py` from the repository root (use `backend/.venv/bin/python` on Unix). In frontend run `npm run dev`. Open [the root feed](http://localhost:5173/?producer=ws://127.0.0.1:8765/) on the port Vite prints. The example tracks four orbiting targets indefinitely with its own EKF and serves single frames on both paths.

Use `?producer=ws://host:port/path` or `wss://` to override the default `ws://127.0.0.1:8765/compare`. URL-encode the value if it contains query parameters. The viewer fetches `/metadata` at the same host and port over HTTP or HTTPS and retries dropped sockets.

- Import `serve_frames` and `StoneSoupWebGPUStream` from backend/stream.py. Run `asyncio.run(serve_frames(factory, metadata=info))`. Each connection calls `factory(compare)` with True for /compare. Return a fresh iterable or async iterable of binary packets. Keep slow computation off the event loop.
- Supply one packet every 50 ms (the helper paces sends at 20 Hz). Use the exact SS01 layout below, or concatenate matching EKF and UKF frames and truth as described under Comparison and recording formats. Match sequence, seconds, count and ID order across filters. Single frames can also carry the optional truth suffix described below.
- Use 1 to 1,024 unique uint32 IDs per tick. Keep each ID stable for its target. Tracks can appear or disappear. Supply finite ENU states, positive definite covariance and a fresh three-DOF NIS per update.
- Pass a JSON object or zero-argument callable as metadata. See Local access and metadata for the demo fields. For a live tracker, supply `format_version: 1`, a short `scenario` name, `rate_hz: 20`, `filters` and the nominal `track_count`. Omit inapplicable loop fields. The badge keeps up to 32 ASCII letters, digits, spaces, dots, underscores and hyphens, falling back to UNKNOWN SOURCE.
- The helper binds 127.0.0.1:8765 by default. Both HTTP and WebSocket requests accept loopback browser origins, the hosted viewer at https://maxmil45.github.io and clients without Origin. Pass exact additional viewer origins in `allow_origins` or use the demo's repeatable `--allow-origin`.

## Scaling

Run `python backend/stream.py --tracks 400` with the backend environment active, `.\start.ps1 -Tracks 400` or `./start.sh linear 400`. Both scenarios support 1 through 1,024 tracks. The default 25 retains its original random sequence and in-memory warm-up. Other counts use independent seeded streams per ID and up to 12 worker processes. T-01 still turns at 15 s.

Playback waits for all 800 ticks. Check the console or GET /metadata for `status` (computing or ready), `completed_tracks` and `track_count`. The producer verifies the size and SHA-256 digest of `backend/.cache/<scenario>-<tracks>-42-<source>.bin` before reuse, where `<source>` hashes stream.py so editing the simulation recomputes. Delete the cache folder to recompute after upgrading Stone Soup or numpy. A 1,024-track loop uses about 219 MiB on disk and in memory. On a Windows machine with 20 logical CPUs the first linear run took 71.4 s for 400 tracks and 175.6 s for 1,024.

The viewer draws every track and labels the selection. Each live or detached review window holds up to 1,600 frames or an estimated 128 MiB including decoded objects (about 56 paired frames at 1,024 tracks). Two windows can coexist. Actual browser heap usage varies. Recordings retain the 32 MiB limit. Save session reports an oversized capture before allocating the download.

## Radar comparison

Run `.\start.ps1 -Scenario radar` (or `./start.sh radar`), or start the producer with `--scenario radar`. Omitting the flag selects the original linear demo. The scenario applies to both endpoints and the shared cache. Use **Save session** to replay a radar run.

A fixed Stone Soup CartesianToElevationBearingRange sensor at ENU (2200, 400, 0) m lies east of the initial grid. Independent Gaussian noise has standard deviations of 0.10 rad in elevation, 0.15 rad in bearing and 8 m in range. Both filters receive the same detection generated from truth and share a cold-start prior: P0 has standard deviations of 400 m and 30 m/s horizontally and 150 m and 10 m/s vertically, and the initial mean is drawn from N(truth, P0). This spread is wide enough relative to the 0.8–4.5 km ranges that the measurement linearisation matters while the filters converge. The default linear demo keeps its original prior. Each 50 ms truth step uses the filters' constant-velocity transition and independent Gaussian process noise with the same covariance. T-01 still resets its horizontal velocity to (-50, 85) m/s at 15 s. Stone Soup angle subtraction wraps the bearing innovation across the +/- pi boundary. NIS uses each filter's predicted measurement covariance.

Seed 42 produced these results for the 24 non-turning tracks from the transmitted float32 values over all 800 ticks. The ANEES columns give the fraction of ticks above the two-sided 95% upper limit for 24 tracks, 7.463. A consistent filter exceeds it about 2.5% of the time.

| Filter | NEES, 0–5 s | NEES, 5–15 s | NEES, all | ANEES above limit, 0–5 s | ANEES above limit, all | NIS | Position error, 0–5 s |
|---|---:|---:|---:|---:|---:|---:|---:|
| EKF | 24.05 | 8.32 | 8.83 | 100% | 25.8% | 3.043 | 86.9 m |
| UKF | 6.80 | 5.63 | 5.93 | 27.0% | 3.4% | 3.008 | 75.1 m |

The EKF linearises the range-bearing model at a prior that can be hundreds of metres wrong. It becomes overconfident during convergence and remains slightly overconfident afterwards. The UKF stays close to the 6-DOF expectation. NIS barely separates the two, which shows why state consistency needs truth. In the inspector, the all-track ANEES at 1 s is 55.1 for the EKF and 9.1 for the UKF against [4.72, 7.43]. After 15 s T-01's turn dominates both filters' all-track ANEES.

## State consistency

When truth is present, the inspector shows the selected filter's instantaneous normalized estimation error squared (NEES). For six-component state error e and posterior covariance P = LL^T, solve Ly = e and compute y^T y. The viewer uses float64 arithmetic on float32 states, truth and packed covariance. A non-positive-definite full covariance makes the score and corresponding ensemble mean unavailable. CSV appends `nees_ekf` and `nees_ukf` for the selected track, leaving unavailable values blank.

For consistent Gaussian errors the two-sided 95% reference interval is [1.237, 14.449] for one track. ANEES averages NEES across N independent tracks at one tick. Its limits are the 2.5% and 97.5% chi-square quantiles with 6N degrees of freedom divided by N. The inspector includes T-01, whose unmodelled turn inflates ANEES after 15 s. The linear demo starts exactly at truth and omits truth process noise, so its scores are illustrative. Unlike ideal white innovations used for ANIS, successive state errors are correlated. A chi-square bound treating a time window of NEES values as independent would be invalid.

## Review a track

- When a covariance volume is too small to see, a diamond marks the track and a short tick shows its horizontal heading. **Labels** shows track names where they fit and starts on for sources with labels and up to 80 tracks.
- **Fit view** frames the current estimates and visible truth positions. The grid spacing follows zoom. Sources other than `linear` and `radar` fit once on the first non-empty frame unless you have moved the camera.
- The five-second plot shows **ANIS** and its upper bound. With matched truth in the window, choose **NEES** for the 95% band or **Error** for 3D position error in metres. The other filter appears faintly in paired EKF/UKF sessions. Independent trackers show only the selected tracker.
- **Follow** centers the camera on the selected estimate. Pan to release the camera or use **Reset view** for the full grid.
- **12 s trail** shows up to the last 240 estimated position changes. The white dashed line projects the current velocity three seconds forward. Neither is ground truth. The trail stops at sequence breaks.
- Amber timeline marks show the highest ANIS in each uninterrupted run of alerts for the selected track. Use the chevrons to jump between peaks. The arrow keys step by 50 ms when the slider and selector are unfocused.
- Scrub to pause. Play resumes from the cursor. When the live buffer (up to 80 seconds) would overwrite a paused or replaying window, the viewer preserves that window until you click **Live**. Playback stops at the end of a preserved window.
- **Export track CSV** downloads the selected track's entire review window, including sequence, simulation time, state, scores, threshold and alert flag. In loop mode the simulation clock and sequence restart every 40 seconds.

## Reproduce the warning

In the default linear demo and turn.ssr, select T-01. Its true velocity changes from (120, 0, 0) to (−50, 85, 0) m/s at 15 s. The EKF uses three independent constant-velocity models and receives only noisy position observations. Each NIS is the innovation quadratic form using the predicted measurement covariance before correction. At 19.15 s the seeded run shows a ten-sample average of 6.59 against 4.38. The warning uses a one-sided 95% reference bound χ²(3n, 0.95)/n with n up to 10. Noise can trigger other alerts. The instantaneous NIS display uses the 3-DOF bound 7.81.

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

Both mappings use integer track IDs. States are Stone Soup Gaussian states or tracks exposing state_vector and covar. Omitting an ID from the state mapping clears its scoring history. A missing score for a present track raises ValueError unless its ID is in `coasting` and has a previous score. The demo viewer assumes 20 Hz, 3 measurement DOF and at most 1,024 tracks.

## SS01 binary format

One little-endian message per tick at ws://127.0.0.1:8765. Header fields are ASCII SS01, uint32 sequence, uint32 count, float32 simulation seconds. Each record occupies 128 bytes, yielding 3,216 bytes for 25 tracks.

| Byte offset | Type | Meaning |
|---|---|---|
| 0 | u32 | Track ID |
| 4 | u8 | Filter type (1 = EKF) |
| 5 | u8 | Flags (bit 0 = high ANIS, bit 1 = coasting with repeated scores and bit 0 clear) |
| 6 | u16 | Measurement DOF |
| 8 | 6 f32 | East, east velocity, north, north velocity, up, up velocity in m and m/s |
| 32 | 21 f32 | Upper triangle including diagonal in row order |
| 116 | f32 | Current NIS |
| 120 | f32 | Average NIS in window |
| 124 | f32 | Upper bound for that average |

The renderer takes rows and columns 0, 2 and 4 of the covariance. Each cube spans ±3 in Cholesky coordinates. Forward substitution whitens the ray. The shader integrates a unit-peak Gaussian between the clipped sphere intersections using the error function and converts the integral to opacity. Derivative-based contours mark projected Mahalanobis radii 1 and 2. Translucent instances are sorted by center depth, so intersecting volumes can show blending artifacts.

### Local access and metadata

The producer binds to 127.0.0.1. WebSocket handshakes and HTTP requests accept HTTP or HTTPS origins on localhost, 127.0.0.1 or [::1] at any port, the hosted viewer origin https://maxmil45.github.io, plus clients without an Origin header. Other origins receive HTTP 403. Repeat `--allow-origin https://viewer.example` for additional exact origins. This browser restriction does not authenticate clients.

`GET http://127.0.0.1:8765/metadata` returns JSON and echoes an allowed Origin for CORS. Fields include `format_version`, `scenario`, `seed`, `rate_hz`, `tick_count`, `loop_seconds`, `track_count`, `initial_std` (prior standard deviations in state order), `filters` and `producer` (name and version). The `measurement_model` describes linear ENU noise (`noise_std_m`) or radar position (`sensor_enu_m`) and noise (`noise_std`, angles in radians and range in metres). The header shows UNKNOWN SOURCE when scenario metadata is unavailable.

### Comparison and recording formats

The original root endpoint remains unchanged. The viewer connects to `ws://127.0.0.1:8765/compare`. One binary message contains an EKF SS01 frame, a matching UKF SS01 frame (filter type 2), then six little-endian float32 truth values per track in the same ID and state order. The total is 7,032 bytes for 25 tracks. The viewer also accepts a single SS01 frame, optionally followed by six little-endian float32 truth values per track in SS01 row and state order (`16 + 128n + 24n` bytes total with truth). Each truth row must be entirely finite or, for unmatched tracks in this single-filter variant only, six NaNs. Both SSR1 and SSR2 store these messages unchanged.

For independent trackers the message starts with ASCII SSP1 followed by a little-endian uint32 byte length and the complete single SS01 message for A, then another little-endian uint32 byte length and the complete single SS01 message for B. Each length includes that tracker's optional truth suffix. Sequence and simulation seconds must agree. Counts (0 to 1,024 each), IDs and row order are independent. Both recording versions preserve SSP1 unchanged.

An SSR1 recording starts with the four ASCII bytes SSR1, followed by repeated little-endian uint32 payload lengths and their corresponding binary messages. The viewer still reads SSR1, including turn.ssr.

**Save session** writes ASCII SSR2, a little-endian uint32 metadata byte length, a UTF-8 JSON object (up to 64 KiB), then the same length-prefixed messages as SSR1. Metadata includes available producer fields plus `saved_at` (ISO UTC), `frame_count` and `source` (live or file).

## Benchmark

From frontend run `npm run benchmark` with Chrome installed. The script requests a high-performance adapter, reports the actual adapter, and writes [benchmark-results.json](https://github.com/MaxMil45/StoneSoup/blob/main/frontend/benchmark-results.json). It renders 25, 100, 400 and 1,024 synthetic instances at 1280 × 720 using the production Gaussian shader. The CPU computes the Cholesky factor before timing, as the viewer does when decoding a frame. Each case uses ten warmups and 100 timed submissions. Wall time covers state upload, encoding, offscreen draw and queue completion. It excludes the grid, browser presentation, HUD, simulation and socket. These timings measure neither isolated GPU execution nor end-to-end FPS.

## CI

On pushes and pull requests, GitHub Actions builds the viewer with Node 24, runs the frontend unit tests (`npm test` in frontend: frame decoding, SSR sessions, chi-square and NEES maths, history and CSV, and the bundled sample recordings) and runs `pytest` on Python 3.11 (`pip install -e ".[test]"`, then `pytest` from the repository root). The tests cover both default linear packet hashes, radar values after 100 ticks (to 5 cm, since trig and LAPACK round differently across platforms), radar determinism and layout, browser origins, metadata, the live shared clock, ADS-B and two-tracker streams, and the tracker monitor's encoding (padding, coasting, labels, truth association, row limit and handle errors). A separate `smoke` job runs `npm run smoke` in Chrome with SwiftShader but is allowed to fail: the runner's software WebGPU device is often destroyed before the viewer connects. Treat the local smoke run as the gate.

Pushes to `main` deploy the viewer to [GitHub Pages](https://maxmil45.github.io/StoneSoup/). To release, set `version` in pyproject.toml, then push a matching tag such as `v0.1.0`. The release workflow refuses a tag that doesn't match the version, builds the wheel and sdist, checks that the wheel imports in a clean venv, and attaches both files to a GitHub release.

## Verify

Stop the demo so port 8765 is free, then from frontend run `npm run smoke`. It type-checks and builds the viewer, starts temporary servers and drives an installed Chrome with SwiftShader through playback, alert navigation, the inspector, NEES display, CSV download, hidden canvas recovery and visible rendering failures. It writes a local screenshot to frontend/smoke.png, excluded from version control.

Released under the MIT license.
