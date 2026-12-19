# stonesoup-webgpu

[![CI](https://github.com/MaxMil45/StoneSoup/actions/workflows/ci.yml/badge.svg)](https://github.com/MaxMil45/StoneSoup/actions/workflows/ci.yml)

A live, GPU-rendered consistency monitor for [Stone Soup](https://github.com/dstl/Stone-Soup) trackers. Stone Soup's plotters show results after the fact. This viewer streams a running tracker at 20 Hz and draws every track's covariance as a 3-D Gaussian volume. It flags filter inconsistency as it happens, using NIS/ANIS from innovations and, with ground truth, NEES/ANEES. Sessions save as small recordings anyone can open in a browser.

![Radar sample at 19.15 s: 25 tracks drawn as covariance volumes over the 5 km grid, with T-01 selected after its unmodelled turn, its truth trail, and EKF versus UKF NEES in the inspector](https://raw.githubusercontent.com/MaxMil45/StoneSoup/main/docs/hero.png)

[Citation](https://github.com/MaxMil45/StoneSoup/blob/main/CITATION.cff) and [archival checklist](https://github.com/MaxMil45/StoneSoup/blob/main/docs/archival.md)

[Viewer guides](https://maxmil45.github.io/StoneSoup/docs/) | [Guided examples](https://maxmil45.github.io/StoneSoup/docs/gallery.html)

**Open the viewer:** https://maxmil45.github.io/StoneSoup/ (3D WebGPU in Chrome or Edge; automatic top-down Canvas 2D fallback elsewhere, or force 2D with `?renderer=2d`). Pick a recording from **Samples** or drop an `.ssr` file onto the page. Nothing is uploaded.

**Share a session as a link:** put the `.ssr` anywhere served over HTTPS with CORS, such as a file in a GitHub repo, and add it as `?recording=`. For example, this link opens the radar sample: [maxmil45.github.io/StoneSoup/?recording=…radar.ssr](https://maxmil45.github.io/StoneSoup/?recording=https%3A%2F%2Fraw.githubusercontent.com%2FMaxMil45%2FStoneSoup%2Fmain%2Fexamples%2Fradar.ssr). The recording is fetched by the viewer's browser and nothing is uploaded.

**Monitor your tracker:** install with `pip install stonesoup-webgpu`, then `monitor(tracker)`. See [Monitor your own Stone Soup tracker](#monitor-your-own-stone-soup-tracker).

The bundled demo renders a deterministic 40-second Stone Soup simulation on a loop or opens a local recording. Each WebSocket client starts at zero with its own playback clock. The default demo computes the 800 paired frames once on demand in a worker thread and shares the cached packets across clients and loops. The viewer uses WebGPU for 3D volumes and falls back automatically to a top-down Canvas 2D view (with 2-sigma rotated east/north ellipses, truth, labels, timeline, inspector and plots) when WebGPU is unavailable or lost (`?renderer=2d` forces Canvas 2D).

### Browser support

| Browser | OS | Device | Date checked | Rendering path |
|---|---|---|---|---|
| Google Chrome | Windows 11 | Desktop (x86_64) | 2026-12-18 | WebGPU (3D) and Canvas 2D (`?renderer=2d`, fallback) |
| Google Chrome | Ubuntu Linux (CI) | Virtual runner (SwiftShader) | 2026-12-18 | WebGPU (SwiftShader Vulkan) and Canvas 2D fallback |
| Microsoft Edge | Windows / macOS | Desktop | Untested | Untested (WebGPU expected; Canvas 2D fallback available) |
| Firefox | Windows / macOS / Linux | Desktop | Untested | Untested (Canvas 2D fallback available) |
| Safari | macOS | Desktop | Untested | Untested (Canvas 2D fallback available) |
| Chrome | Android | Mobile | Untested | Untested (Canvas 2D fallback available) |
| Safari | iOS | Mobile | Untested | Untested (Canvas 2D fallback available) |

## Inspect the example without Python

**Samples → Manoeuvre · constant velocity vs turn-aware** is the first sample, [manoeuvre.ssr](https://github.com/MaxMil45/StoneSoup/blob/main/examples/manoeuvre.ssr) (208 KB, seed 11), and opens with a short story card and captions. Three targets fly straight at 100 m/s, then turn left at 3 degrees per second from 30 s to 60 s. Both trackers read the same detections. Tracker A assumes constant velocity (acceleration noise 0.05) and tracker B is the same filter with acceleration noise 25, so it allows for the turn. B is not an IMM or a constant-turn filter, because a track is one Gaussian on the wire. During the turn A has 132 alerting track-scans against B's 20, and its mean NEES is 1873 against B's 4.9. Run `python examples/manoeuvre.py --record` to regenerate it (byte for byte on Windows, where it was written; other platforms round differently), or `python examples/manoeuvre.py` to watch it live.

**Samples → Find the bug · late timestamps** is [latency.ssr](https://github.com/MaxMil45/StoneSoup/blob/main/examples/latency.ssr) (279 KB, seed 21), with a story card and captions. The sensor delivers each scan 200 ms after it measured it (give or take up to 100 ms). Both trackers are the same filter on the same detections. Tracker A stamps each scan with its arrival time and tracker B with its measurement time. Three targets fly straight at 30 m/s, speed up to 200 m/s while turning, slow down and fly straight again. On the straight legs neither raises an alert and their mean position errors are 6.1 m and 2.8 m. While the targets manoeuvre A has 107 alerting track-scans against B's 0, and its mean position error is 24.4 m against 13.0 m. Run `python examples/latency.py --record` to regenerate it (byte for byte on Windows, where it was written), or `python examples/latency.py` to watch it live.

**Samples → GPS dropout · predicting blind** is [dropout.ssr](https://github.com/MaxMil45/StoneSoup/blob/main/examples/dropout.ssr) (79 KB, seed 31), with a story card, captions and the road drawn as an overlay. Two vehicles drive at 15 m/s, the second 8 s behind the first, and a GNSS-like sensor reports their positions with 4 m noise. A tunnel covers 225 m of the road, so each vehicle is not detected for 15 s, and the road turns left through 90 degrees inside it. Both trackers are the same filter on the same detections and differ only in when they delete a track. Tracker A deletes a track after 3 s without a detection, and starts a new track with a new ID when the vehicle comes out: it has 2 ID switches (one per vehicle) against B's 0. Tracker B keeps its tracks for 30 s and only predicts ("coasts") in the gap: its position uncertainty grows on every one of the 29 scans, from 4.1 m to 102 m (one standard deviation) for the first vehicle, and the truth stays inside its 95% ellipse on all of them, even though the turn leaves the vehicle 106 m from B's straight-line prediction. Run `python examples/dropout.py --record` to regenerate it (byte for byte on Windows, where it was written), or `python examples/dropout.py` to watch it live.

**Samples → Real aircraft · Heathrow approach** is [approach.ssr](https://github.com/MaxMil45/StoneSoup/blob/main/examples/approach.ssr) (673 KB), with a story card, captions, the two runways drawn from published thresholds and the credit "Data: adsb.lol (ODbL)". It is real data: 50 polls of adsb.lol around Heathrow, from 13:11 UTC on 19 December 2026 (4.6 minutes, 71 aircraft, callsigns as broadcast), recorded once and committed as `examples/data/approach_capture.json` under the ODbL. There is no truth. Tracker A is `examples/adsb_live.py` as it is, and tracker B is the same filter with the horizontal process noise raised from 1 to 25. Below 6,000 ft, in the 155 track-scans where an aircraft turns at 1 degree per second or more, A alerts on 125 and B on 49, and the mean NIS is 47.3 for A and 5.0 for B. B is not specific to turns: in straight flight its mean NIS falls from 2.9 to 1.4 and its position uncertainty grows by a factor of 1.2. Run `python examples/approach.py --record` to rebuild it from the capture (byte for byte on Windows, where it was written), or `python examples/approach.py` to watch it live. The re-record steps are in [the gallery](docs/gallery.md).

**Samples → Real ships · New York harbour** is [harbour.ssr](https://github.com/MaxMil45/StoneSoup/blob/main/examples/harbour.ssr) (1.5 MB), with a story card, captions, a shoreline drawn as an overlay and the credit "Data: NOAA / BOEM MarineCadastre AIS (public domain); shoreline: US Census TIGER (public domain)". It is real data: 1,529 AIS position reports from 193 ships in the Upper Bay of New York and New Jersey, 14:15 to 14:35 UTC on 11 September 2024, scanned every 30 s, cut from NOAA and BOEM's daily file by `scripts/make_ais.py` and committed as `examples/data/harbour_ais.csv` (112 KB, names and MMSI numbers as broadcast). There is no truth. Both trackers are the same constant-velocity filter. A has process noise 0.01, as for a cruising aircraft, and B has 0.2, enough for a tug or ferry to stop or turn between reports. Between two reports of a ship that changed speed or course, A alerts on 281 of 485 track-scans and B on 47, and the mean NIS is 37.2 for A and 2.0 for B. B is not specific to stops: on ships holding a steady speed its position uncertainty is 4.2 times A's. 108 of the 193 ships never moved, and reports come 88 s apart at the median, so 74% of track-scans coast. Run `python examples/harbour.py --record` to rebuild it from the extract (byte for byte on Windows, where it was written), or `python examples/harbour.py` to watch it live. The re-cut steps are in [the gallery](docs/gallery.md).

Open the [hosted viewer](https://maxmil45.github.io/StoneSoup/) and choose **Samples → Linear · unmodelled turn**, or locally run `npm ci` and `npm run dev` in frontend and open [turn.ssr](https://github.com/MaxMil45/StoneSoup/blob/main/examples/turn.ssr) with **Open session** or by dropping it on the page. **Samples → Radar · EKF vs UKF** is [radar.ssr](https://github.com/MaxMil45/StoneSoup/blob/main/examples/radar.ssr), a full radar loop recorded as SSR2 with its scenario metadata. Press Play or scrub to 19.15 s. Select T-01 and click **Follow**. The violet cross and trail show the simulated position and true path. The connecting segment shows the displacement from the estimate. Toggle **Truth** to hide the overlay.

The inspector compares instantaneous Euclidean position errors in metres. Click **EKF** or **UKF** to switch all estimates, covariance shells, alerts, history and CSV output. Both filters receive the same observations and prior. The constant-velocity and Cartesian measurement models are linear, so the extended and unscented filters agree within floating-point precision. The unmodeled turn affects both. At 19.15 s the position error is about 355.47 m.

**Save session** captures the whole buffered review window including both filters and truth when available. Opening a file pauses at its first frame. Play advances using the recording's timestamp deltas at the chosen speed (default `1×`, up to `10×`) and stops at the end. Live data continues buffering separately. **Live** switches back when connected. Files stay local. The viewer accepts up to 1,600 frames and 32 MiB, whichever comes first (255 frames at 1,024 tracks), and rejects a larger file whole.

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

The example sends the airport or `--lat`/`--lon` position as `origin` in `/metadata` and in recordings. When the metadata has an `origin`, the viewer draws a lat/lon graticule on the ground plane (z = 0) and a cross and ring with the airport code at the origin. Lines fall on multiples of a step of 0.001 to 10 degrees (1, 2 or 5 times a power of ten), the smallest step that gives at most 10 intervals across the grid, and are labelled with their coordinates. The positions use the same WGS-84 east/north conversion as the example's measurements. The up component is dropped, so the plane ignores Earth curvature (about 200 m at 50 km). There are no map tiles and nothing is fetched. Without an `origin` nothing changes. Other producers can pass `origin=(lat, lon)` or `(lat, lon, name)` to `monitor()`.

One constant-velocity Kalman filter follows each ICAO address. An aircraft that reports a position but no altitude is tracked on east and north alone (a 2-DOF measurement), and its altitude estimate keeps its prior and coasts on the vertical velocity. Rows from aircraft with altitude use 3 DOF. Real turns and changes in speed can raise ANIS alerts. During gaps the clouds dim and grow as uncertainty increases. The example backs off on request errors and drops tracks after 60 seconds without a fresh fix. It subtracts `seen_pos` from the snapshot time and honours HTTP 429 `Retry-After`. The [keyless quota](https://www.adsb.lol/docs/open-data/api) of 500 requests per IP per day lasts about 42 minutes at this rate. Timing jitter, approximate measurement noise and fallback to barometric altitude can also cause alerts. This is a tracking demonstration, unsuitable for navigation.

Data: adsb.lol (ODbL)

## Monitor your own Stone Soup tracker

Install with Python 3.11 or newer:

```bash
pip install stonesoup-webgpu
```

For unreleased changes, install the current `main` with `pip install git+https://github.com/MaxMil45/StoneSoup`.

With a staged or installed viewer, open the printed loopback URL for the demo or monitor. Run `stonesoup-webgpu view FILE.ssr` to open a recording offline. It serves a snapshot on a temporary loopback port until Ctrl+C. Use `--no-browser` to print the URL only or `--port 9000` to choose a port. The file viewer makes no live connection. Unstaged monitors retain the hosted viewer link.

For a remote producer with bundled assets on port 8765, run `ssh -N -L 127.0.0.1:9876:127.0.0.1:8765 user@server` on the laptop and open `http://127.0.0.1:9876/`. Leave SSH running. The viewer uses that same forwarded port for WebSocket frames and HTTP metadata. Keep both ends on loopback. The production CSP restricts scripts to the viewer origin and permits HTTP(S) recordings and WS(S) producers subject to browser origin and mixed-content rules.

Install the hosted viewer from the browser menu where supported. Once the service worker has installed, reopen the project root offline and use **Open** for a local recording. Only the application shell is precached. Samples and shared links require a connection. Close all viewer tabs to activate a waiting update. The bundled Python server does not install a worker.

Published wheels and source distributions (`sdist`) bundle the built static viewer assets (`index.html`, JS and CSS, about 29 KiB compressed inside the wheel) under `stonesoup_webgpu._viewer` (`stonesoup_webgpu.viewer_dir()`), so rebuilding from an sdist needs no Node. To keep the wheel small, the 9.3 MiB of example `.ssr` recordings are omitted from the bundled wheel and its **Samples** menu is hidden accordingly; the hosted viewer at https://maxmil45.github.io/StoneSoup/ keeps all three samples. From a Git checkout or editable install (`pip install -e .`), run `python scripts/stage_viewer.py` (requires Node 24+) if you want to populate `stonesoup_webgpu/_viewer` locally.

Pass an existing Stone Soup tracker (anything yielding `(time, tracks)`, such as `MultiTargetTracker`) to the monitor, then open the [hosted viewer](https://maxmil45.github.io/StoneSoup/) or a local one:

```python
from stonesoup_webgpu import monitor

tracker = MultiTargetTracker(initiator=..., deleter=..., detector=...,
                             data_associator=..., updater=...)
monitor(tracker, name="My tracker")  # streams ws://127.0.0.1:8765 until the tracker ends
```

For a complete runnable example with clutter, GNN association, initiation and deletion, run `python examples/stonesoup_tracker.py` from the repository.

- **Feed:** the tracker runs in a worker thread. All viewers share one live feed, paced at `rate_hz` (default 20), and frame time follows the tracker's timestamps.
- **NIS:** each Gaussian update needs a single hypothesis with a measurement prediction. NIS is computed from the innovation and its predicted covariance, using Stone Soup's angle arithmetic and an unpivoted float64 Cholesky factor of that covariance. A residual or covariance that is not finite, a covariance that is not symmetric, or one that is singular to working precision (any pre-square-root Cholesky pivot at or below `1e-12` of the matrix's largest diagonal entry) raises an error for a Gaussian track, because there is no valid score. The same input gives a particle track a row without a score. The viewer draws a Gaussian track whose state is finite as float32 and whose east, north and up position covariance passes the same Cholesky test, so `monitor()` raises an error for any other state before sending it. A state whose full 6×6 covariance fails that test (such as a singular velocity block) is still drawn, with NEES unavailable and shown as a dash.
- **Particle filters:** a `ParticleState` is drawn as the Gaussian with the same weighted mean and covariance. Its NIS uses the predicted measurement's mean and sample covariance, which Stone Soup's `ParticleUpdater` computes with measurement noise included. With a few particles that covariance is noisy and can raise ANIS alerts that a Kalman filter would not. An update with no predicted measurement, or one whose sample covariance is singular, is drawn without a score: the inspector shows dashes, the plot has a gap, no alert fires and the ANIS window is untouched. A cloud with a degenerate covariance is drawn with the smallest diagonal jitter that keeps the whole 6x6 matrix positive definite after rounding to float32, judged by the same test as the viewer's. A cloud whose mean is not finite as float32 is left out of the frame. Run `python examples/particle_tracker.py` for a complete example.
- **Timing:** each SS01 frame carries one transmitted timestamp: the scan's elapsed seconds from the first scan (scan timestamps must not move backwards). Updates after the previous scan and up to and including the current scan (or up to the first scan) are emitted in that scan's frame with their state, covariance and NIS/ANIS from `state.timestamp`, without extrapolating to the scan time. Delayed observations whose `state.timestamp` is at or before the previous scan, future states (`state.timestamp > stamp`) and untimestamped states are skipped.
- **Missed detections:** with `coast=True` (default), a current Gaussian prediction after an update keeps the track visible and preserves the ANIS window. The inspector dims the last NIS and ANIS, the plot leaves a gap and no alert fires. Missing states and `coast=False` omit missed tracks and reset their history.
- **Labels:** pass `label(track)` returning a string or None. By default the monitor checks track metadata for `label`, `name`, then `callsign`. Labels are limited to 16 printable characters. The viewer refreshes `/metadata` every two seconds and merges `labels` and `compare_labels` (tracker B), keyed by decimal track ID. Each map holds up to 2,048 recent entries within a 30,000-byte budget. Save session includes these maps and optional `attribution` in SSR2.
- **Measurement dimension:** each row's DOF is the measurement dimension (`ndim_meas`) of its own update, so tracks, and one track over time, can mix 2-, 3- or other-dimensional measurements. ANIS averages up to ten consecutive scores as sum(NIS)/n. Its 95% upper bound is χ²(d, 0.95)/n, where d is the sum of the DOFs of those n updates, since a sum of independent chi-square values is chi-square with the summed DOF. With a constant DOF this is χ²(n × DOF, 0.95)/n. A coasting row repeats the DOF of its last update. The inspector's NIS limit uses the row's own DOF.
- **State order:** `[x, vx, y, vy, z, vz]` in local ENU metres and m/s. Four-dimensional `[x, vx, y, vy]` states are drawn with zero altitude and unit vertical variance.
- **Track IDs:** Stone Soup track IDs map to stable integer IDs for the session.
- **Endpoints:** With one tracker, `/` and `/compare` receive the same single-filter frames.
- **Ground truth:** pass `monitor(tracker, truths=truth)` with the same ground-truth simulator used by the detector. The monitor reads its current paths without advancing it. A collection of `GroundTruthPath` objects or a callable `truths(timestamp)` returning paths also works. Use the same state order and dimensions as the tracker.
- **Association:** only exact scan-timestamp matches qualify: both the track state and the ground-truth state must be stamped at the scan time (`state.timestamp == stamp`). An update that fell between scans (`state.timestamp < stamp`) is still drawn with its NIS/ANIS, but is left unmatched (no truth row and no cross-time NEES) and releases any previous match. Consecutive on-stamp rows keep their previous path within the association gate (default 200 m). Set `truth_gate` to a positive, finite distance in metres for both trackers. The monitor reports it as `truth_gate_m` in `/metadata`. Remaining on-stamp tracks and paths are matched one-to-one within that gate, maximizing match count then minimizing total Euclidean position distance. Coasting predictions are stamped at the scan time and retain eligibility. An omitted or off-stamp track releases its match.
- **Scene metrics:** with `truths`, each scan whose emitted tracks are all stamped at the scan time (including empty scans) also reports GOSPA (alpha 2, cut-off `gospa_cutoff` metres, default `truth_gate`, order `gospa_order` in `[1, 10]`, default `1`; Stone Soup users normally use `1` or `2`; `gospa_cutoff` at most `1e30`, and a frame whose GOSPA would not fit in a float32 raises an error) over 3-D positions, plus missed truths, false tracks and ID switches. If any emitted track in a scan falls between scans, the `SM01` trailer is withheld for that scan instead of scoring across time or dropping active tracks from the estimate set, leaving a gap in the **GOSPA** plot and blank scene columns in CSV. Assignment solves `(min(d, c) / c)^p` once in float64; for `p <= 10`, a cost only underflows when `d < c * 1e-30`, so any mis-ordering among such pairs changes localisation by under `c * 1e-30` and cannot change missed or false counts (all such pairs lie inside the cut-off). When two assignments tie on total distance, the localisation and missed and false counts can differ between them. An ID switch is a truth linked to a different track than the last track it was linked to on a scored scan. The inspector shows the counts, the **GOSPA** plot mode draws the last 100 scans and the track CSV adds the four values. Pass `scene_metrics=False` to leave out the trailer. That removes only the trailer: viewers older than 0.2.0 still reject rows that carry no NIS (flag bit 2, NaN scores), empty scans and SSP1 frames, so use a 0.2.0 viewer for those. The monitor reports the settings as `gospa` in `/metadata`.
- **NEES:** matched tracks gain a truth overlay and NEES. ANEES and its 95% interval use the matched count. Association and gating can bias scores. The six-dimensional reference limits are illustrative for padded 2D states.
- **Origins:** browser access is limited to loopback origins and the hosted viewer at `https://maxmil45.github.io`. Pass `allow_origins=("https://your-viewer.example",)` to permit another one. The producer listens on loopback only. To view it from another machine, forward the port over SSH. See the [security notes](https://github.com/MaxMil45/StoneSoup/blob/main/SECURITY.md).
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

Use **Save HTML report** in the inspector to download a standalone snapshot of the current history. Scan indices start at zero. Alert rows count scans above the transmitted limit. Missing data stays explicit, including scans without scene metrics. The plots use scan order and require no network access.

### In Jupyter

For recording review, install `pip install "stonesoup-webgpu[notebook]"` from a release with bundled assets. In a source checkout also run `python scripts/stage_viewer.py`. In a notebook cell use

```python
from stonesoup_webgpu import show
show("radar.ssr")
```

The kernel reads up to 32 MiB and sends the recording through the widget channel. Each cell has its own sandboxed viewer. No viewer server is needed. Saved notebook widget state may include the recording. Without anywidget or the bundled viewer, the fallback embeds the hosted page and requires manually opening a browser-local file.

| Environment | Recording widget result |
|---|---|
| JupyterLab 4.7.0, anywidget 0.11.0, Windows, Chromium | Passed with only the Jupyter server reachable. Two cells loaded compare and radar independently. Seeking radar to 19.15 s left compare at 0.00 s. |
| VS Code notebooks | Untested |
| Colab | Untested |

For live monitoring, use the handle below. Its `hosted_url` remains available when the embedded local viewer cannot be displayed.

Run the [example notebook](https://github.com/MaxMil45/StoneSoup/blob/main/examples/notebook.ipynb) with a local kernel.
With the notebook extra and bundled assets, display `handle.show()` for live binary frames through the kernel. One view per handle is supported. Rerunning replaces the comm. Slow views retain the newest two scans, then display stop or error after draining. JupyterLab 4.7.0 with anywidget 0.11.0 on Windows passed live delivery, replacement (the prior comm closed) and stop notification in Chromium with only the Jupyter server reachable. VS Code and Colab are untested.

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

## Radar comparison

Run `.\start.ps1 -Scenario radar` (or `./start.sh radar`), or start the producer with `--scenario radar`. Omitting the flag selects the original linear demo. The scenario applies to both endpoints and the shared cache. Use **Save session** to replay a radar run.

A fixed Stone Soup CartesianToElevationBearingRange sensor at ENU (2200, 400, 0) m lies east of the initial grid. Independent Gaussian noise has standard deviations of 0.10 rad in elevation, 0.15 rad in bearing and 8 m in range. Both filters receive the same detection generated from truth and share a cold-start prior: P0 has standard deviations of 400 m and 30 m/s horizontally and 150 m and 10 m/s vertically, and the initial mean is drawn from N(truth, P0). This spread is wide enough relative to the 0.8–4.5 km ranges that the measurement linearisation matters while the filters converge. The default linear demo keeps its original prior. Each 50 ms truth step uses the filters' constant-velocity transition and independent Gaussian process noise with the same covariance. T-01 still resets its horizontal velocity to (-50, 85) m/s at 15 s. Stone Soup angle subtraction wraps the bearing innovation across the +/- pi boundary. NIS uses each filter's predicted measurement covariance.

Seed 42 results for both filters (NEES, ANEES, NIS and position error) are in [Radar comparison results](https://github.com/MaxMil45/StoneSoup/blob/main/docs/performance.md#radar-comparison-results).

## State consistency

When truth is present, the inspector shows the selected filter's instantaneous normalized estimation error squared (NEES). For six-component state error e and posterior covariance P = LL^T, solve Ly = e and compute y^T y. The viewer uses float64 arithmetic on float32 states, truth and packed covariance. A non-positive-definite full covariance makes the score and corresponding ensemble mean unavailable. CSV appends `nees_ekf` and `nees_ukf` for the selected track, leaving unavailable values blank.

With `monitor(..., extensions=True)`, SSX1 preserves the original dimensions. NEES uses the matching 4D or 6D state subspace. Mismatched dimensions are excluded. Ensemble limits divide chi-square quantiles for the summed state dimensions by the number of scored matches. A singular matched covariance makes the ensemble mean unavailable. Gating biases the sample and particle regularisation changes its interpretation. See [extension details](docs/formats.md#dims).

For legacy 6D Gaussian errors the two-sided 95% reference interval is [1.237, 14.449] for one track. ANEES averages NEES across N independent tracks at one tick. Its limits are the 2.5% and 97.5% chi-square quantiles with 6N degrees of freedom divided by N. The inspector includes T-01, whose unmodelled turn inflates ANEES after 15 s. The linear demo starts exactly at truth and omits truth process noise, so its scores are illustrative. Unlike ideal white innovations used for ANIS, successive state errors are correlated. A chi-square bound treating a time window of NEES values as independent would be invalid.

## Plain-English readouts and stories

Beside the numbers, the inspector adds a line of words under the tracker name. It uses the same flags and bounds as the numbers: a track that is coasting shows "no measurement: predicting"; one above its ANIS bound (the alert) shows "overconfident: measurements fall outside the predicted uncertainty"; with truth, a NEES above the upper 95% bound shows "error larger than the filter believes" and one below the lower bound shows "conservative: uncertainty larger than the error". A nominal or unscored track shows no words.

A recording or live session can carry a `story` in its metadata: a title, a question and up to 16 captions pinned to times. The viewer shows the title and question in a card you can dismiss, the caption for the current time above the scrubber with previous and next buttons (keys `[` and `]`) that seek the frame and pick the tracker and track a caption names, and a mark for each caption on the track lifetime strip. Pass `story=` to `monitor()` or `pack_recording()`. The fields and limits are in [docs/formats.md](https://github.com/MaxMil45/StoneSoup/blob/main/docs/formats.md#local-access-and-metadata).

A recording or live session can also carry `overlays` in its metadata: ground-plane lines for runways, coast, roads, boundaries or other lines (at most 32 entries and 4,096 points), given as `[lat, lon]` points (with an `origin`) or `points_enu_m` in metres. Both renderers draw them under the tracks, styled by kind, and show a distance scale bar that follows the zoom. Pass `overlays=` to `monitor()` or `pack_recording()`. The fields and limits are in [docs/formats.md](https://github.com/MaxMil45/StoneSoup/blob/main/docs/formats.md#local-access-and-metadata).

## Review a track

- When a covariance volume is too small to see, a diamond marks the track and a short tick shows its horizontal heading. **Labels** shows track names where they fit and starts on for sources with labels and up to 80 tracks.
- **Fit view** frames the current estimates and visible truth positions. The grid spacing follows zoom. Sources other than `linear` and `radar` fit once on the first non-empty frame unless you have moved the camera.
- The five-second plot shows **ANIS** and its upper bound. With matched truth in the window, choose **NEES** for the 95% band or **Error** for 3D position error in metres. The other filter appears faintly in paired EKF/UKF sessions. Independent trackers show only the selected tracker.
- **Follow** centers the camera on the selected estimate. Pan to release the camera or use **Reset view** for the full grid.
- **Trail** shows up to the last 240 contiguous estimated position changes and reports its elapsed duration in the bottom readout alongside any lost-frame count. The white dashed line projects the current velocity three seconds forward. Neither is ground truth. The trail stops at sequence breaks.
- Below the scrubber, the first strip shows the selected track, dashed coasts and alert peaks. The second shows scene-wide ID switches without assigning them to a track. Click a strip or focus it and use Left, Right, Home or End. Each tracker has its own history.
- Amber timeline marks show the highest ANIS in each uninterrupted run of alerts for the selected track. Use the chevrons to jump between peaks. The arrow keys step one frame at a time when the slider and selector are unfocused, and the playback speed menu scales replay from `0.25×` to `10×`.
- Scrub to pause. Play resumes from the cursor. When the live buffer (up to 80 seconds) would overwrite a paused or replaying window, the viewer preserves that window until you click **Live**. Playback stops at the end of a preserved window.
- **Export track CSV** downloads the selected track's entire review window, including sequence, simulation time, state, scores, threshold and alert flag. In loop mode the simulation clock and sequence restart every 40 seconds.

## Reproduce the warning

In the default linear demo and turn.ssr, select T-01. Its true velocity changes from (120, 0, 0) to (−50, 85, 0) m/s at 15 s. The EKF uses three independent constant-velocity models and receives only noisy position observations. Each NIS is the innovation quadratic form using the predicted measurement covariance before correction. At 19.15 s the seeded run shows a ten-sample average of 6.59 against 4.38. The warning uses a one-sided 95% reference bound χ²(3n, 0.95)/n with n up to 10. Noise can trigger other alerts. The instantaneous NIS display uses the selected row's own bound, 7.81 for 3 DOF.

## More documentation

- [Wire and recording formats](https://github.com/MaxMil45/StoneSoup/blob/main/docs/formats.md): SS01, SSP1, SSR1 and SSR2 layouts, local access and metadata.
- [Writing a producer](https://github.com/MaxMil45/StoneSoup/blob/main/docs/producers.md): external producers and the Python producer API.
- [Performance and results](https://github.com/MaxMil45/StoneSoup/blob/main/docs/performance.md): scaling to 1,024 tracks, the benchmark and the radar results table.
- [Contributing](https://github.com/MaxMil45/StoneSoup/blob/main/CONTRIBUTING.md): setup, the standard checks, packet invariants and issue reporting.

## CI

On pushes and pull requests, GitHub Actions runs a `lint` job (`ruff check`, `ruff format --check`, `mypy stonesoup_webgpu`, `npm run lint` with ESLint, and `tsc --noEmit`) alongside a `verify` job that builds the viewer with Node 24, runs the frontend unit tests with coverage (`npm run test:coverage` in frontend: frame decoding, SSR sessions, chi-square and NEES maths, history and CSV, and the bundled sample recordings) and runs `pytest --cov=stonesoup_webgpu` on Python 3.11 (`pip install -e ".[test]"`). A `compat` matrix also runs `pytest` on minimum and latest supported Python (3.11 and 3.13) and Stone Soup (`1.9` and latest `<2`) on Linux, plus representative Windows and macOS runs. The tests cover both default linear packet hashes, radar values after 100 ticks (to 5 cm, since trig and LAPACK round differently across platforms), radar determinism and layout, browser origins, metadata, the live shared clock, ADS-B and two-tracker streams, and the tracker monitor's encoding (padding, coasting, labels, truth association, row limit and handle errors). A separate `smoke` job runs `npm run smoke` in the runner's Chrome, using SwiftShader's Vulkan backend for WebGPU because the runner has no GPU, and uploads the screenshot.

Pushes to `main` deploy the viewer to [GitHub Pages](https://maxmil45.github.io/StoneSoup/). To release, set `version` in pyproject.toml, then push a matching tag such as `v0.1.0`. The release workflow refuses a tag that doesn't match the version, builds the wheel and sdist, checks that the wheel imports in a clean venv, and attaches both files to a GitHub release.

## Verify

For the Canvas 2D regression test, run `npx playwright-core install --only-shell chromium`, `npm run build` and `npm run visual` in frontend. The comparison isolates the radar canvas at frame 383. Review the PNGs in `visual-results/` before regenerating the baseline with `npm run visual -- --update`.

Run `npm run budget` in frontend after the hosted build. CI allows 10% growth over each reviewed `budget.json` baseline for gzip JS, gzip CSS and raw sample bytes. It reports the median of nine radar recording decodes after two warmups. Throughput is informational because runner speeds vary.

Stop the demo so port 8765 is free, then from frontend run `npm run smoke`. It type-checks and builds the viewer, starts temporary servers and drives an installed Chrome with SwiftShader through playback, alert navigation, the inspector, NEES display, CSV download, hidden canvas recovery and visible rendering failures. It writes a local screenshot to frontend/smoke.png, excluded from version control.

Released under the MIT license.
