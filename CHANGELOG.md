# Changelog

All notable changes to this project are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow [Semantic Versioning](https://semver.org/). Before 1.0, minor versions may change behaviour.

## [Unreleased]

### Changed

- **Loopback-only servers:** `frame_server` and `serve_frames` now raise `ValueError` when `host` is not loopback (127.0.0.0/8, `::1`, or `localhost` resolving only to loopback). Before, any address was accepted, so `host="0.0.0.0"` exposed the stream to the network without authentication. `monitor()` has no `host` argument and stays on 127.0.0.1. Callers who need a remote viewer should forward the port, for example `ssh -L 8765:127.0.0.1:8765 user@remote`.
- **Host header check:** every request must carry exactly one `Host` header that is `localhost`, a 127.0.0.0/8 address or `[::1]` with an optional port from 1 to 65535, or it receives HTTP 403. The body says whether `Origin` or `Host` was refused. `localhost` is resolved once and the numeric addresses are bound, and a `%scope` suffix on a host is refused. This closes DNS rebinding, where a same-origin GET carries no `Origin`. Origin handling is unchanged, and clients without `Origin` still work.

- **Innovation and covariance validation:** NIS, state admission, particle jitter and viewer NEES all use the same unpivoted float64 Cholesky check: every entry must be finite and every pre-square-root pivot `d_k` must exceed `1e-12` of the whole matrix's largest diagonal entry (`max_i A_ii`). An indefinite or singular innovation covariance (such as residual `(2, 0)` with `diag(4, -4)` or a 3×3 matrix with a `1e6`-scaled leading block whose rounding leaves a spurious positive pivot) can no longer score as a valid NIS: Gaussian tracks raise `numpy.linalg.LinAlgError` or `ValueError`, and particle tracks get a row without a score. A Gaussian track whose state the viewer's decoder would reject (not finite as float32, or a position covariance failing the Cholesky check) now raises `ValueError` in `monitor()` instead of being sent; a state whose full 6×6 covariance fails that check (such as a singular velocity block or a singular full covariance with a valid position block) is still drawn, with NEES unavailable in both Python and TypeScript. A particle cloud whose mean is not finite as float32 is left out of the frame. The viewer factors the position covariance in float64 instead of float32, so it no longer rejects valid covariances such as the east/north block `[[0.11, 0.3], [0.3, 0.81818193]]`. The wire format and the packet hashes are unchanged.
- **Chi-square range:** the viewer's chi-square quantile now accepts 1 to 65,535 degrees of freedom, the producer's range, so the single-NIS bound no longer shows a dash above 6,144 DOF. The ANEES interval still uses 6 DOF per track.
- **GOSPA:** `gospa_order` is restricted to `[1, 10]` (Stone Soup users normally use `1` or `2`), refusing out-of-range orders with `ValueError`. Assignment computes `(min(d, c) / c) ** p` in float64 and solves once with `scipy.optimize.linear_sum_assignment`. With `p <= 10`, a cost only underflows when `d < c * 1e-30`, so any mis-ordering among such pairs changes localisation by under `c * 1e-30` and cannot change missed or false counts (all such pairs lie inside the cut-off). `gospa_cutoff` is limited to `1e30`, and a frame whose GOSPA would not fit in a float32 raises `ValueError` instead of failing while packing.
- **State, truth and scan time alignment:** `monitor()` now requires a track state's timestamp to match the scan timestamp (`state.timestamp == stamp`) before associating it with ground truth at `stamp`. Updates that fall between scans (`previous_scan < state.timestamp < stamp`, or `< stamp` on the first scan) are still emitted in the scan's frame (whose transmitted timestamp is the elapsed scan time) with their own NIS/ANIS, but get a NaN truth row (no cross-time NEES) and release any previous sticky match. Coasting predictions at `stamp` remain eligible, and delayed observations at or before the previous scan are skipped. Scan-level GOSPA (`SM01`) is emitted only when every emitted row in the scan is stamped at `stamp` and withheld on scans with any between-scan update instead of scoring across time. Backwards scan timestamps raise `ValueError`. Padding a 4-D state to 6-D now preserves `state.timestamp`. Wire formats and pinned packet hashes are unchanged.
- **No-score row validation:** `frontend/frame.ts` (and the test-only Python reader) now require all three score fields (`nis`, `avg`, `limit`) to be `NaN` whenever flag bit 2 is set, and finite whenever bit 2 is clear. Before, bit 2 permitted finite or infinite values in the three score slots. Added Hypothesis (`tests/test_codec_properties.py`) and fast-check (`frontend/codec.property.test.ts`) property tests for round-tripping, mutations, random buffers and truncations.
- **Bounded recording downloads and isolated file review:** `frontend/session.ts` now streams share-link and sample downloads through `readBoundedResponse` (in `frontend/recording.ts`), accepting up to exactly 32 MiB and cancelling the stream on the first excess byte (including chunked responses without `Content-Length`). Starting a newer file/sample load or clicking Cancel / Live aborts any in-flight download so a stale response cannot replace a newer review, and a failed load leaves the previous review intact. Live WebSocket decode errors in `frontend/connection.ts` now display the skipped frame count and decode error reason in `#notice` and clear it visibly as soon as a valid packet arrives.

### Added

- `stonesoup-webgpu-codec` (`codec/`, installable alone with numpy and scipy): `FrameEncoder.encode` and `pack_frame` write SS01 frames and `pack_recording` writes SSR2 files from plain arrays, with filter codes 0 generic, 1 EKF, 2 UKF and 3 particle and the optional metadata `filter_labels`. The main package ships the same module and `StoneSoupWebGPUStream` now subclasses `FrameEncoder`, so existing imports and the pinned packet hashes are unchanged. A named golden frame (`tests/fixtures/golden_frame.json`, `golden.ssr`) is generated by Python and read by the viewer; CI installs the codec in a venv without Stone Soup.
- Sensor markers: the viewer draws a triangle at each position in the optional metadata `sensors` list (`{"position_enu_m": [east, north, up], "name"?}`, up to 8) or, for older recordings, at `measurement_model.sensor_enu_m` (the radar demo's sensor at (2200, 400, 0) m), in both the WebGPU and Canvas views. Only the position is drawn: no range, orientation or field of view is invented, and coverage volumes wait for producers that measure them.
- Local HTTP viewer on the producer port, offline `stonesoup-webgpu view FILE.ssr`, SSH forwarding instructions and production Content Security Policy.
- Installable hosted viewer with an offline application shell and optional `show(path)` notebook recording widget.
- Pinned Canvas contour regression, bundle size limits and Node recording decode benchmark in CI.
- `SECURITY.md` with the reporting route and a threat model. `stonesoup_webgpu.stream.is_loopback_host(host)` is the bind check.
- Separate lint, formatting, static typing and coverage reporting in CI: `ruff check`, `ruff format --check` and `mypy` (`pip install -e ".[lint]"`) on `stonesoup_webgpu`, ESLint (`npm run lint`) on `frontend`, plus `pytest --cov=stonesoup_webgpu` and `npm run test:coverage` (`@vitest/coverage-v8`).
- Compatibility matrix in CI (`compat` job) testing Python 3.11 and 3.13 against `stonesoup==1.9` and latest `stonesoup>=1.9,<2` on Linux, plus representative Windows and macOS runs.
- Frozen legacy format specification, hex test vectors and golden recordings: expanded `docs/formats.md` with exact byte offsets, hex vectors, the 24-byte `TEST` length-ambiguity hazard and a compatibility policy; added `tests/fixtures/scene_metrics.ssr`, `tests/fixtures/no_score.ssr`, `tests/fixtures/legacy_vectors.json`, a test-only Python reader (`tests/legacy_reader.py` reusing `unpack_frame`) and cross-language golden tests in pytest and vitest.
- Extracted the renderer-independent `ViewerController` (`frontend/controller.ts`, tested with a stub renderer in `frontend/controller.test.ts`) from `frontend/renderer.ts` with no behaviour or DOM changes, preparing for the recording clock and Canvas 2D fallback.
- **Recording clock and playback speed:** `ViewerController` now advances replay by frame timestamp deltas (`stepIntervalMs`) instead of a fixed 50 ms step, with a footer speed selector (`0.25×` to `10×`), fallback cadence for repeated timestamps and loop resets, a 60 s cap on huge gaps, and zero drift across pause and resume. Plot and motion readouts show elapsed trail duration and flag lost frames (`seq` jumps) distinctly from missed detections (coasting), while arrow keys remain single-frame steps.
- **Keyboard control and accessibility:** added visible `:focus-visible` outlines, keyboard camera controls (`A`/`D` orbit, `W`/`S` pitch, `I`/`J`/`K`/`L` pan, `+`/`-` or `Q`/`E` zoom, `F` fit, `R` reset, `T` truth), a `?` shortcuts overlay, screen-reader plot text summaries (`#plotSummary` via `summarizePlot`), non-colour peak/alert cues (diamond markers and `⚠` metric prefix), a colour-vision-safe (`CVD`) Okabe-Ito palette toggle, `prefers-color-scheme: light` and `prefers-reduced-motion` support, and `axe-core` checks on the populated and empty views in `smoke.mjs`.
- **Canvas 2D fallback:** added a top-down Canvas 2D renderer (`frontend/canvas2d.ts`, `frontend/ellipse.ts`) drawing 2-sigma and 1-sigma east/north marginal ellipses including cross-covariance, truth, trails, velocity projection, grid/graticule and labels while sharing decoding, playback, inspector and CSV through `ViewerController`. Activates automatically on missing WebGPU adapter, rejected device, or live device loss (preserving the selected track ID and review state), or when forced via `?renderer=2d`. Tested in `frontend/canvas2d.test.ts` and `frontend/smoke.mjs`, with browser support matrix added to `README.md`.
- **Touch input and small-screen drawer:** replaced single-pointer drag state in `frontend/camera.ts` with `PointerTracker` (`frontend/pointer.ts`) supporting one-finger orbit, two-finger pan, pinch zoom, tap to select and pointer cancellation (`pointercancel` / `lostpointercapture`). Below 700 px wide (or 500 px tall for landscape phones), the inspector collapses into a slide-over drawer toggled by `#drawerBtn` with `aria-expanded`, focus management (`#closeDrawer` on open, return to `#drawerBtn` on close/`Escape`), and touch/axe smoke coverage at 390×844 portrait and 844×390 landscape.
- **Accessible sortable track table:** scoped the inspector's mean-state table selector to `#meanState tbody` and added a sortable track table (`#trackTable`, helpers in `frontend/tracksTable.ts`) showing ID, label, NIS, ANIS, NEES and alert state. Column headers expose `aria-sort`, rows reuse existing DOM elements and restore keyboard focus across live sorting without `aria-live` tick announcements, and selection mirrors the canvas and track picker.
- **Bundled viewer inside the wheel and sdist:** added `scripts/stage_viewer.py`, `stonesoup_webgpu.viewer_dir()` / `has_bundled_viewer()` (`stonesoup_webgpu/viewer.py`), `MANIFEST.in` and `[tool.setuptools.package-data]` so distribution builds stage the built Vite output into `stonesoup_webgpu/_viewer/` for both the sdist and wheel without breaking Git/editable installs or requiring Node to rebuild from an sdist. `frontend/vite.config.mjs` supports `STONESOUP_BUNDLE_SAMPLES` (defaulting to all samples for dev/Pages and `0` for wheel staging, omitting the 9,767,939 bytes of example `.ssr` recordings for a ~64.3 KiB wheel) and `frontend/session.ts` (`frontend/samples.ts`) keeps `#samples` consistent with whichever samples were bundled. CI `package` and `release.yml` now stage the viewer, report artifact sizes, and verify rebuilding a wheel from the sdist with Node stripped from `PATH`.

### Fixed

- Canvas labels containing markup now display literally. Grid iteration stays bounded at large coordinates and the ellipse calculation preserves narrow axes.
- Opening a recording URL no longer starts background live retries.

## [0.2.0] - date set when tagged

### Added

- **Measurement DOF per row:** `monitor()` no longer requires one measurement dimension for the whole stream. Each row carries the DOF of its own update, so for example ADS-B aircraft without altitude use 2 DOF beside 3-DOF aircraft. An ANIS window that spans a DOF change averages NIS as sum(NIS)/n against chi-square(0.95, sum of the DOFs)/n. `StoneSoupWebGPUStream.plot_tracks` takes an optional `dofs` mapping, and the inspector's NIS limit follows the row's DOF instead of always using 3. `examples/adsb_live.py` tracks aircraft with a position but no altitude as 2-DOF. Streams with a constant DOF produce the same bytes as before.
- **Ground reference:** metadata may carry a lat/lon `origin`. The viewer then draws a graticule (steps of 0.001 to 10 degrees chosen from the grid extent, labelled) and an origin marker on the ground plane, with no map tiles. `monitor(..., origin=(lat, lon, name))` sets it and `examples/adsb_live.py` does for its airport or position.
- **Scene metrics:** with ground truth, `monitor()` appends an SM01 trailer to each frame with GOSPA, its localisation part, missed truths, false tracks and ID switches. The viewer shows the counts, adds a **GOSPA** plot mode and adds four columns to the track CSV. Options: `scene_metrics`, `gospa_cutoff`, `gospa_order`. Older viewers reject frames with the trailer, so pass `scene_metrics=False` for them.
- **Order-independent transparency:** overlapping covariance volumes now blend with weighted blended OIT (accumulation and revealage layers plus a composite pass), so draw order no longer matters. `?oit=0` restores the sorted blending. The benchmark reports both paths.
- **Particle filters:** `monitor()` draws `ParticleState` tracks as their weighted mean and covariance and scores them from the predicted measurement's sample covariance. Example: `examples/particle_tracker.py`.
- **No-score rows:** SS01 flags bit 2 marks a row without a NIS (NaN scores). The viewer shows dashes, draws no plot point and raises no alert. Rows that never carry this bit are unchanged.
- **`truth_gate`:** the truth association gate in metres for `monitor(..., truths=...)` (default 200), reported as `truth_gate_m` in `/metadata`.
- **Compare two trackers:** `monitor(tracker_a, compare=tracker_b, ...)` feeds both trackers the same detections and shows them side by side. This uses the new SSP1 message and the matching `examples/compare_trackers.py` and `examples/compare.ssr`.
- **Share links:** `?recording=<url>` opens a recording served over HTTP or HTTPS with CORS. The Samples menu uses the same loader.
- **Track labels:** `label(track)` or track metadata (`label`, `name`, `callsign`) names tracks in the viewer. Labels travel in `/metadata` and in saved SSR2 sessions together with an optional `attribution`.
- **Coasting:** with `coast=True` (the default) a track that misses an update stays visible with its predicted covariance, drawn dim, without raising an ANIS alert. SS01 flags bit 1 marks these rows.
- **Live ADS-B example:** `examples/adsb_live.py` follows aircraft around an airport using adsb.lol data.
- **Viewer:** Fit view, a grid that scales with zoom, ANIS, NEES and Error plot modes, and a diamond marker with a heading tick for tracks too small to see at airspace scale.
- A scan that would encode more than 1,024 tracks for a tracker raises a `ValueError` naming the count and the limit.

### Fixed

- The viewer showed a frozen scene when a scan had no tracks. It now shows an empty scene.

### Changed

- **Performance:** each covariance is factored once when a frame is decoded instead of in every shader invocation, the viewer reuses its buffers and rebuilds the scene only when something changes, and the demo producer caches fixed matrices. The 25-track live tick with both filters went from about 22.4 ms to 13.6 ms (linear) and from about 47.6 ms to 37.3 ms (radar) on the author's machine. Wire bytes, recordings and CSV output are unchanged.
- The hosted viewer is deployed to GitHub Pages from a separate build job.

### Development

- Backend checks run under pytest (`pip install -e ".[test]"`, then `pytest`), with new unit tests for `monitor()`. `backend/check.py` is gone.
- The viewer has vitest unit tests (`npm test` in `frontend`), and CI runs the Chrome smoke test.
- `frontend/main.ts` is split into modules with no behaviour change.

### Wire formats

- SSP1 (two independent trackers) is new.
- SS01 flags bit 1 marks a coasting row and bit 2 marks a row without a NIS. A row that never sets either bit is encoded as before.
- Flag bit 2 rows carry NaN in the current NIS, average NIS and bound fields. Viewers older than 0.2.0 ignore the bit but reject the NaN scores and drop the frame, so use matching versions. In `monitor()`, only particle tracks without a usable predicted measurement produce such rows; `StoneSoupWebGPUStream.plot_tracks(unscored=...)` can mark any row.
- A single SS01 frame with ground truth now ends with a 24-byte SM01 scene-metrics trailer by default. Viewers older than 0.2.0 reject it as an invalid size. Pass `scene_metrics=False` to send frames without the trailer. That removes only the trailer: rows with flag bit 2 (NaN scores), empty scans and SSP1 frames still need a 0.2.0 viewer.
- SSR1 and SSR2 keep their layouts. SSR2 metadata gains optional `labels`, `compare_labels`, `attribution` and `origin` fields, and existing recordings still open.

## [0.1.0] - 2026-12-16

First release: the WebGPU viewer, the demo producer, the `monitor()` adapter for Stone Soup trackers with ground truth and NEES, Jupyter support (`block=False`) and the SS01 and SSR formats.

[Unreleased]: https://github.com/MaxMil45/StoneSoup/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/MaxMil45/StoneSoup/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/MaxMil45/StoneSoup/releases/tag/v0.1.0
