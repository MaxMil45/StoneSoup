# Running the demos

The bundled simulations, from a checkout of the repository: the default loop, live mode, the radar scenario and live aircraft.

The bundled demo renders a deterministic 40-second Stone Soup simulation on a loop or opens a local recording. Each WebSocket client starts at zero with its own playback clock. The default demo computes the 800 paired frames once on demand in a worker thread and shares the cached packets across clients and loops. The viewer uses WebGPU for 3D volumes and falls back automatically to a top-down Canvas 2D view (with 2-sigma rotated east/north ellipses, truth, labels, timeline, inspector and plots) when WebGPU is unavailable or lost (`?renderer=2d` forces Canvas 2D).

## Run locally

Install Python 3.11+, Node 24+ and Chrome or Edge (WebGPU). Then, on Windows, double-click **start.bat** or run

```powershell
.\start.ps1                 # default linear demo
.\start.ps1 -Scenario radar # nonlinear radar comparison
```

On macOS or Linux run `./start.sh` or `./start.sh radar`. The first run creates backend/.venv and installs the Python and viewer packages. The script then starts the producer, opens the viewer in your browser and stops both on Ctrl+C.

To run the pieces by hand, start `backend/.venv/Scripts/python backend/stream.py` (add `--scenario radar` if wanted) and, in another terminal, `npm run dev -- --host 127.0.0.1` from frontend.

Drag to orbit, Shift-drag or right-drag to pan, and scroll to zoom. Click a track or use the selector. The P95 time in the inspector's notes measures the last 120 animation frame intervals.

## Live aircraft (ADS-B)

Run `python examples/adsb_live.py --airport LHR` and connect the viewer to the local monitor. The example polls every 5 seconds within 30 nautical miles. Use `--airport JFK`, or supply `--lat` and `--lon` together. Options include `--radius` (nautical miles), `--interval` (at least 1 second), `--port` and `--ground`. Use `--record 30` to write 30 scans to an SSR2 file in the system temporary directory instead of streaming.

The example sends the airport or `--lat`/`--lon` position as `origin` in `/metadata` and in recordings. When the metadata has an `origin`, the viewer draws a lat/lon graticule on the ground plane (z = 0) and a cross and ring with the airport code at the origin. Lines fall on multiples of a step of 0.001 to 10 degrees (1, 2 or 5 times a power of ten), the smallest step that gives at most 10 intervals across the grid, and are labelled with their coordinates. The positions use the same WGS-84 east/north conversion as the example's measurements. The up component is dropped, so the plane ignores Earth curvature (about 200 m at 50 km). There are no map tiles and nothing is fetched. Without an `origin` nothing changes. Other producers can pass `origin=(lat, lon)` or `(lat, lon, name)` to `monitor()`.

One constant-velocity Kalman filter follows each ICAO address. An aircraft that reports a position but no altitude is tracked on east and north alone (a 2-DOF measurement), and its altitude estimate keeps its prior and coasts on the vertical velocity. Rows from aircraft with altitude use 3 DOF. Real turns and changes in speed can raise ANIS alerts. During gaps the volumes dim and grow as uncertainty increases. The example backs off on request errors and drops tracks after 60 seconds without a fresh fix. It subtracts `seen_pos` from the snapshot time and honours HTTP 429 `Retry-After`. The [keyless quota](https://www.adsb.lol/docs/open-data/api) of 500 requests per IP per day lasts about 42 minutes at this rate. Timing jitter, approximate measurement noise and fallback to barometric altitude can also cause alerts. This is a tracking demonstration, unsuitable for navigation.

Data: adsb.lol (ODbL)

## Live mode

Run `.\start.ps1 -Live` or `./start.sh --live`. For radar try `.\start.ps1 -Live -Scenario radar -Tracks 16` or `./start.sh --live radar 16`. To reproduce a run, start the backend directly with `python backend/stream.py --live --scenario radar --tracks 16 --seed 13`. The producer prints its random unsigned 32-bit seed when you omit `--seed`.

If a filter breaks down (a value that is not finite, or a covariance that is not positive definite), the live demo ends that track, starts a new one in the same frame and prints the time and the command that reproduces it. It stops with an error if the new tracks keep failing too. This applies only to the demo's own filters. `monitor()` reports a problem in your tracker and never restarts anything.

One worker computes both filters once per tick, even without viewers. Both endpoints share a clock. Joining or reconnecting gives you the latest frame. A slow socket has two pending frames and loses the oldest on overflow. Simulation time is always tick / 20 seconds. The uint32 sequence lasts about 6.8 years at 20 Hz. The default loop still restarts independently for each connection every 40 seconds.

Tracks enter at an edge of the 5 × 5 km square and head inward. Each has a 20% chance of a scheduled unmodelled 90° turn between 7 and 20 seconds of age. Leaving the square or reaching 60 seconds retires the ID permanently and immediately creates a replacement. Select an earlier frame to inspect an ended track. CSV includes only frames where that ID existed. SSR2 preserves the live mode and seed.

On a Windows host, 100 ticks after 20 warm-up ticks with 25 tracks, seed 13 and both filters averaged 13.8 ms linear and 38.3 ms radar against a 50 ms budget. Live linear defaults to 25 tracks and allows up to 32. Live radar defaults to 20 and allows up to 25 with a warning; at 25 radar tracks a loaded test machine ran at 17.6 Hz and fell 6.3 s behind in 40 s. For slower machines reduce `--tracks` if `lag_ms` keeps growing. This measures how late the latest frame was against the shared schedule. The producer catches up without skipping simulation steps. Live `/metadata` replaces loop duration and tick count with `tick`, `active_tracks`, `total_tracks_created` and `lag_ms`, and reports `mode` and `seed`.

## Radar comparison

Run `.\start.ps1 -Scenario radar` (or `./start.sh radar`), or start the producer with `--scenario radar`. Omitting the flag selects the original linear demo. The scenario applies to both endpoints and the shared cache. Use **Save session** to replay a radar run.

A fixed Stone Soup CartesianToElevationBearingRange sensor at ENU (2200, 400, 0) m lies east of the initial grid. Independent Gaussian noise has standard deviations of 0.10 rad in elevation, 0.15 rad in bearing and 8 m in range. Both filters receive the same detection generated from truth and share a cold-start prior: P0 has standard deviations of 400 m and 30 m/s horizontally and 150 m and 10 m/s vertically, and the initial mean is drawn from N(truth, P0). This spread is wide enough relative to the 0.8–4.5 km ranges that the measurement linearisation matters while the filters converge. The default linear demo keeps its original prior. Each 50 ms truth step uses the filters' constant-velocity transition and independent Gaussian process noise with the same covariance. T-01 still resets its horizontal velocity to (-50, 85) m/s at 15 s. Stone Soup angle subtraction wraps the bearing innovation across the +/- pi boundary. NIS uses each filter's predicted measurement covariance.

The 25-track loop uses Stone Soup's default sigma points for the unscented filter. Live mode and other track counts use `alpha=1, kappa=0`, because with six states the defaults weight the centre point negatively and can give a target close to the radar a negative variance.

Seed 42 results for both filters (NEES, ANEES, NIS and position error) are in [Radar comparison results](https://github.com/MaxMil45/StoneSoup/blob/main/docs/performance.md#radar-comparison-results).
