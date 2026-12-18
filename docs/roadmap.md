# Roadmap

Written 2026-12-18 against `main` at `bf1b0a0` (v0.1.0 is the only release, so everything from #7 onward is unreleased).

Do the tasks in order, one branch and one PR each, the same way PRs #1 to #15 were done.

**Status (2026-12-18):** tasks 1 to 5 are done and merged (PRs #16 to #20). Tasks 6, 7 and 8 are done (PRs #21, #22 and #23). Task 9 is done (PR #24) with the design recorded below. Task 10 is done (PRs #25, #26 and #27), and PRs #21 to #27 are merged. Phases 4 to 6 (tasks 11 to 27) were added on 2026-12-18; task 11 is next.

## Rules for every task

- Branch from up-to-date `main`. Use the branch name given with the task.
- Don't change the wire formats (SS01, SSP1, SSR1, SSR2) or the pinned packet hashes in `tests/test_packets.py` unless the task says so. If a hash changes when it shouldn't, stop and work out why. Don't just update the hash.
- Before opening the PR, run everything below and make sure it passes:
  - `pytest` from the repo root (after `pip install -e ".[test]"`)
  - `npm run build` and `npm test` in `frontend`
  - `npm run smoke` in `frontend` (needs port 8765 free and Chrome installed)
- Keep the README accurate. It is precise and full of numbers. If behaviour changes, change the sentence that describes it, and don't add marketing language.
- Stay inside the task. If you find something else, add it to "Found along the way" at the bottom of this file.

---

## Phase 1: tests and safety net

### 1. (Done) Move the backend checks to pytest and cover `monitor.py` (`tests-pytest`)

Right now `backend/check.py` is one script that checks everything with plain asserts, and nothing tests `stonesoup_webgpu/monitor.py` directly apart from the ADS-B and comparison paths.

- Create `tests/` at the repo root and add `pytest` to a `[project.optional-dependencies] test` extra in `pyproject.toml`.
- Split the `check.py` functions into tests that keep the same assertions: `test_packets.py` (linear hashes, radar values to 5 cm, radar determinism and layout), `test_server.py` (origins, metadata, live shared clock), `test_compare.py`, `test_adsb.py`.
- Add `test_monitor.py`. Build small Stone Soup tracks by hand (no full simulation) and cover these:
  - a 4-D `[x, vx, y, vy]` state is padded to 6-D with zero altitude and unit vertical variance
  - a non-Gaussian state, or one without a timestamp, is skipped
  - coasting: with `coast=True`, a prediction after an update sets flag bit 1, repeats the previous scores and keeps the ANIS window; with `coast=False` the track is left out and its history resets
  - labels: `label(track)` wins, then metadata `label`/`name`/`callsign`, cut to 16 printable characters
  - truth association: exact timestamp only, the previous match is kept inside the gate, one-to-one assignment maximises count and then minimises distance, and an omitted track releases its match
  - more than 1,024 rows raises `ValueError` with "1,024" in the message
  - `MonitorHandle.stop()` and `wait()` re-raise a tracker exception
- Either make `backend/check.py` a thin wrapper that runs `pytest`, or delete it and update the README's CI and Verify sections. Change `.github/workflows/ci.yml` to run `pip install -e .[test]` and then `pytest`.

**Done when:** CI runs pytest, every old assertion still exists somewhere, and `test_monitor.py` has at least the cases above.

### 2. (Done) Frontend unit tests (`tests-vitest`)

`frame.ts`, `consistency.ts` and `history.ts` are pure functions with no tests.

- Add `vitest` as a dev dependency and an `npm test` script, and run it in CI after `npm run build`.
- `frame.test.ts`:
  - decode a hand-built SS01 frame
  - a paired EKF+UKF frame with truth (check the 7,032-byte size for 25 tracks)
  - a single frame with a truth suffix including NaN rows
  - SSP1 with different counts per side
  - SSR1 and SSR2 round trip through `saveSession`/`openSession`
  - rejection of over-limit sizes
  - also load the real `examples/turn.ssr` and `examples/compare.ssr` from disk and check the frame counts
- `consistency.test.ts`: compare `chiSquare` against scipy values, hardcoded with a comment saying how they were produced (for example the 95% bound for 3 DOF is 7.815 and the two-sided interval for 6 DOF is [1.237, 14.449]); check `nees` against a hand calculation; check that `interval(24)` gives the README's 7.463 upper limit.
- `history.test.ts`: the CSV columns in single, paired and compare modes, and that blanks appear where NEES isn't available.

**Done when:** `npm test` passes locally and in CI.

### 3. (Done) Run the Chrome smoke test in CI (`ci-smoke`)

`smoke.mjs` launches `channel: "chrome"` with SwiftShader. `ubuntu-latest` runners already have Google Chrome installed.

- Add a `smoke` job to `ci.yml` that sets up Python and Node, installs both, and runs `npm run smoke`. Upload `frontend/smoke.png` as a workflow artifact even when the job fails (`if: always()`).
- If WebGPU won't start on the runner, try the Chrome flags first (`--enable-unsafe-webgpu`, `--use-angle=swiftshader`, `--enable-features=Vulkan`). If it still doesn't work, mark the job `continue-on-error: true`, write down what failed in this file, and move on. Don't spend long on it.
- Update the README sentence "Chrome smoke remains a local check."

**Done when:** the smoke job either passes in CI or is marked continue-on-error with the reason written down.

### 4. (Done) Split `frontend/main.ts` (`split-main`)

`main.ts` is about 40 KB in one module. Do this as a pure refactor with no behaviour change, and only after tasks 2 and 3, so the smoke test can catch regressions.

- Suggested modules: `renderer.ts` (device, pipelines, buffers, draw), `camera.ts` (orbit, pan, zoom, fit view, follow), `connection.ts` (WebSocket, retry, `/metadata` polling), `playback.ts` (live buffer, review window, timeline, scrubbing), `inspector.ts` (HUD, plots, CSV and save buttons). `main.ts` should only wire them together.
- Don't rename DOM ids or CSS classes, and don't change visuals.
- Compare `smoke.png` before and after by eye. The production bundle size in the Vite output should stay roughly the same (within a few percent).

**Done when:** smoke and build pass, `main.ts` is under about 300 lines, and the diff is moves rather than rewrites.

---

## Phase 2: release

### 5. (Done) Publish v0.2.0 to PyPI (`release-0.2`)

`stonesoup-webgpu` isn't taken on PyPI yet (checked 2026-12-18). Right now the only install route is `pip install git+https://...`.

- Add `CHANGELOG.md`. Build the 0.2.0 entry from the merged PRs since v0.1.0: Jupyter, ground truth and NEES, empty scenes, share links, tracker comparison, performance, fit view, plot modes, `truth_gate`, ADS-B, labels, coasting and airspace markers.
- Bump `version` to `0.2.0` in `pyproject.toml`.
- In `.github/workflows/release.yml`, add a `pypa/gh-action-pypi-publish` step that uses trusted publishing (`permissions: id-token: write`, `environment: pypi`) after the wheel smoke test.
- Change the install lines in the README to `pip install stonesoup-webgpu`, and keep the git URL as the way to get unreleased changes.
- **The owner has to do two things:** set up the trusted publisher on pypi.org for repo `MaxMil45/StoneSoup`, workflow `release.yml` and environment `pypi`, and push the `v0.2.0` tag. Don't push tags yourself.

### 6. (Done) Trim the README (`docs-split`)

The README is about 30 KB and mixes the quickstart with byte-level specs.

- Move "SS01 binary format", "Local access and metadata" and "Comparison and recording formats" to `docs/formats.md`. Move "Producer API" and "External producers" to `docs/producers.md`. Move "Scaling", "Benchmark" and the radar results table to `docs/performance.md`.
- The README keeps the intro, the hosted viewer, quickstart, `monitor()`, comparison, Jupyter, ADS-B and "Review a track", and links to the docs files.
- Move text as it is. Don't rewrite it. Check that every anchor link still resolves.

---

## Phase 3: features

### 7. (Done) Particle filter support in `monitor()` (`particle-states`)

The monitor currently skips anything that isn't a `GaussianState`, so particle-filter trackers show nothing.

- For `ParticleState`, use its weighted `.mean` and `.covar` as the drawn Gaussian (moment matching). Pad 4-D to 6-D the same way as Gaussian states.
- NIS: if the update's hypothesis has a `measurement_prediction` with a covariance, use it as usual. Otherwise there's no NIS for that row. Add **flag bit 2 = "no score"**, with NIS, ANIS and bound written as NaN. The viewer shows "—" for those, draws no plot point and raises no alert. This is a backwards-compatible addition to SS01, since old viewers ignore unknown bits. Document it in the formats table.
- Add a test with a hand-built `ParticleStateUpdate`, and an example `examples/particle_tracker.py` modelled on `stonesoup_tracker.py`.

### 8. (Done) Order-independent transparency (`oit`)

The README admits that "intersecting volumes can show blending artifacts" because instances are sorted by centre depth.

- Use weighted blended OIT (McGuire and Bavoil): render into an accumulation target (rgba16float) and a revealage target (r8unorm), then composite. Keep the current sorted path behind a debug toggle (`?oit=0`) for comparison.
- Rerun `npm run benchmark` and update `benchmark-results.json` and the README numbers. If 1,024 instances get more than about 20% slower, say so in the PR.
- Add a smoke step that renders two overlapping tracks and checks that a pixel in the overlap has non-zero alpha, so the composite pass is known to run.

### 9. (Done) Scene-level tracking metrics (`scene-metrics`)

At the moment the viewer only scores matched tracks. Missed targets, false tracks and ID swaps don't appear anywhere, and the viewer can't work them out because unmatched truths are never sent.

Suggested design (confirm with the owner first):
- In `monitor()`, when `truths` is given, compute GOSPA per scan with Stone Soup's `GOSPAMetric` (cut-off c and order p configurable, defaults c = `truth_gate`, p = 1, alpha = 2). Also compute the missed-truth count, false-track count, and ID switches since the last scan.
- Carry them in an optional SS01 trailer, signalled by a header flag or a length check: for example ASCII `SM01` followed by 5 float32 values. Old viewers have to ignore it. Note that `decode` currently checks exact sizes, so this needs a version-tolerance change first.
- Viewer: add a **GOSPA** plot mode next to ANIS, NEES and Error, and show the counts in the inspector. CSV and SSR2 carry the values through.

**Decision (owner asked for the recommended option, 2026-12-18):** a length-detected trailer after the truth rows: ASCII `SM01` and five float32 values (GOSPA, localisation, missed, false, switches), only on single SS01 frames that have truth. The header has no spare field and a new magic would break every frame, while a trailer is only present when truths are given. Old viewers can't ignore it (their size check is exact), so `monitor(scene_metrics=False)` turns it off. The demo producer and its pinned hashes are unchanged.

### 10. (Done) Smaller items (pick up any time after Phase 1)

- **ADS-B ground reference (done):** when metadata has a lat/lon `origin`, draw a lat/lon graticule and an airport marker so the scene has a sense of scale. Don't add map tiles, because of tile usage policies and the "nothing is uploaded" promise.
- **Measurement DOF per track (done):** the bounds already come per row (`u16` DOF). Check whether `monitor()` really needs DOF fixed for the whole stream, and relax it if not, so ADS-B rows without altitude can use 2 DOF.
- **Recording size limit (done):** test a 1,600-frame, 1,024-track recording against the 32 MiB cap and the 128 MiB review budget, and record what actually happens.

---

## Phase 4: release and reach

Goal: anyone with a Stone Soup tracker can install the package and see their tracks, on any common browser, offline if needed, without Node.

### 11. Ship the release that was never published (`release-0.2-ship`)

`v0.2.0` was never tagged, so PyPI has no `stonesoup-webgpu` (checked 2026-12-18: 404) while the README says `pip install stonesoup-webgpu`.

- Fold the `[Unreleased]` CHANGELOG entries into `[0.2.0]` (nothing was published under 0.2.0, so one release is simpler than 0.2.0 plus 0.3.0) and set the date when the tag is pushed.
- Until it is on PyPI, make the README install line say the git URL works today and `pip install stonesoup-webgpu` once the release is out.
- Add a CI job that builds the wheel and sdist on every PR and runs the same import smoke as `release.yml`, so a broken package is found before tagging.
- **Owner:** create the trusted publisher on pypi.org (repo `MaxMil45/StoneSoup`, workflow `release.yml`, environment `pypi`) and the `pypi` environment on GitHub, then push `v0.2.0`. Don't push tags yourself.

**Done when:** `pip install stonesoup-webgpu` in a fresh venv gives 0.2.0 and `from stonesoup_webgpu import monitor` works.

### 12. Ship the viewer inside the wheel (`bundled-viewer`)

Today `monitor()` users need the hosted viewer (internet) or Node to build `frontend`. Air-gapped and locked-down machines, common for tracking work, can use neither.

- Build `frontend/dist` during the Python build and include it as package data. `monitor()` also serves it over HTTP on its port (same loopback-only binding and origin rules), and prints the local URL.
- Add a `stonesoup-webgpu` console script: `stonesoup-webgpu view FILE.ssr` serves the bundled viewer and opens the recording; `stonesoup-webgpu demo [--scenario radar]` runs the demo producer.
- The hosted viewer keeps working unchanged. Wheel size must be stated in the PR.

**Done when:** in a fresh venv with no network after install, `stonesoup-webgpu view examples/turn.ssr` shows the scene, and `monitor()` prints a URL that works offline. Tested in CI from the built wheel.

### 13. Browser support and a no-WebGPU fallback (`browser-reach`)

The viewer is WebGPU only. Check which browsers actually work today (Chrome, Edge, Firefox, Safari on desktop; Chrome Android; Safari iOS) and record the result as a table in the README.

- Replace any blank page with a clear message naming the browser feature that is missing and which browsers work.
- Add a Canvas 2D fallback view: top-down 2-sigma ellipses, truth, labels, timeline, inspector and plots, with no 3-D volumes. It is used automatically when WebGPU is unavailable and can be forced with `?renderer=2d`. Share decoding, playback and inspector code; only the drawing differs.
- Run the smoke test in the fallback mode too.

**Done when:** a recording opens and plays in a browser without WebGPU, and the README table is filled in from real checks, with the dates checked.

### 14. Touch, small screens and installable app (`mobile-pwa`)

- Touch: one-finger orbit, two-finger pan, pinch zoom, tap to select. The inspector collapses into a drawer below 700 px wide.
- Make the hosted viewer an installable PWA with a service worker that caches the app shell, so it opens offline after the first visit. Register a file handler for `.ssr` where supported.
- Smoke at a 390 x 844 viewport with touch emulation.

**Done when:** the radar sample can be opened, scrubbed and a track selected on a phone-sized viewport, and the viewer loads offline after one visit.

### 15. Accessibility (`a11y`)

- Every control reachable and usable by keyboard with visible focus. Keyboard shortcuts for play/pause, step, next/previous track, follow and fit view, listed in a help overlay (`?`).
- A track table view (id, label, NIS, ANIS, NEES, alert state) that screen readers can read and that is sortable, mirroring the canvas.
- Alerts are not colour-only: use shape or text too. Offer a colour-vision-safe palette and honour `prefers-reduced-motion` and `prefers-color-scheme`.
- Add an axe-core check to the smoke test with zero serious or critical violations.

**Done when:** a full review (open sample, play, select track, read its scores, save CSV) can be done with keyboard only, and the axe check passes in CI.

### 16. Notebook widget (`notebook-widget`)

`monitor(block=False)` in Jupyter needs a separate browser tab, and in Colab or remote JupyterHub the browser can't reach the kernel's loopback port.

- Add an `anywidget`-based widget that renders the viewer inside the output cell and receives frames over the widget comm, not a WebSocket, so it works in JupyterLab, VS Code and Colab.
- `handle.show()` on a `MonitorHandle` and `stonesoup_webgpu.show("file.ssr")` for recordings.
- Keep `anywidget` an optional extra (`pip install stonesoup-webgpu[notebook]`).

**Done when:** the example notebook runs top to bottom in JupyterLab and in Colab with the scene visible in the cell.

---

## Phase 5: technical quality

### 17. A forward-compatible format (`format-extensions`)

Tasks 7 and 9 showed the problem: old viewers reject any unexpected length or NaN, so every addition breaks them.

- Write `docs/formats.md` as a proper specification with byte offsets, test vectors (hex) and a compatibility policy.
- Define one extension mechanism for the future: after the fixed rows, zero or more blocks of `tag (4 ASCII bytes) + u32 length + payload`. Decoders skip unknown tags. Move SM01 onto it, keeping the current SM01 bytes decodable.
- Bump `format_version` in `/metadata` and make the viewer show a clear "newer format, update the viewer" notice instead of dropping frames silently.
- Add golden files: every recording format ever shipped (`turn.ssr`, `radar.ssr`, `compare.ssr`, plus small SM01 and no-score samples) must keep decoding in every future version, enforced by tests.

**Done when:** a viewer built from this PR decodes a frame carrying an unknown block without error, and all golden files pass in both pytest and vitest.

### 18. Static checks and test matrix (`quality-gates`)

- Python: `ruff` (lint and format) and `mypy` or `pyright` on `stonesoup_webgpu`. TypeScript: confirm `strict` is on and add ESLint. All run in CI.
- pytest on Python 3.11, 3.12 and 3.13, and on Linux, Windows and macOS. Test against the oldest supported and the latest Stone Soup release and pin the lower bound in `pyproject.toml`.
- Coverage reports for both test suites, with the numbers in the PR. Don't set a threshold that forces pointless tests.
- Property tests: `hypothesis` for the Python encoder (round trip through `unpack_frame`) and `fast-check` for `frame.ts` decoding of random and truncated buffers (must throw cleanly, never hang or allocate unbounded memory).

**Done when:** CI runs all of the above and it passes.

### 19. Visual and performance regression checks (`regressions`)

- Compare smoke screenshots against committed baselines with a tolerance (for example pixelmatch), so rendering changes show up in PRs. Upload the diff image as an artifact.
- Fail CI when the production bundle grows more than 10% without the PR saying why (record the size in a checked-in file).
- Add a decode benchmark (frames per second for 1,024-track frames) run under Node in CI. GPU timings on SwiftShader are too noisy to gate on, so keep those local.

**Done when:** a deliberate one-pixel-wide colour change in the shader makes the screenshot check fail.

### 20. Security and remote access (`remote-access`)

- Write `SECURITY.md` and a threat model note: what the loopback server accepts, the origin checks, and what a malicious recording can and can't do.
- Add an opt-in remote mode: `monitor(..., host="0.0.0.0", token=...)` that requires a random token in the URL, and refuses to start on a non-loopback address without one. Document it for running a tracker on a server and viewing it from a laptop.
- Add a Content-Security-Policy to the hosted viewer and the bundled server.

**Done when:** tests show a non-loopback bind without a token is refused and a wrong token is rejected.

### 21. Documentation site (`docs-site`)

- Publish the docs with MkDocs Material on GitHub Pages under `/docs/`, next to the viewer: getting started, tutorials (first tracker, comparison, ADS-B, reading consistency plots), the format spec, API reference generated from docstrings, and FAQ/troubleshooting (WebGPU not available, port busy, Colab).
- A short "What the colours and alerts mean" page aimed at people new to NIS/NEES.

**Done when:** the site builds in CI and every page in `docs/` is reachable from its navigation.

---

## Phase 6: features

### 22. Measurements, clutter and associations (`detections`)

The viewer shows tracks and truth but not the detections the tracker saw.

- Send the scan's detections (including clutter) in an extension block (task 17). Draw them as points, coloured by whether they were associated, with a line from each associated detection to its track. Toggle with **Detections**.
- `monitor()` takes the detections from the tracker's detector when it can, or a `detections=` callable.

### 23. Sensors (`sensors`)

- Optional sensor metadata (position, field of view, range) drawn as markers and translucent coverage volumes. Radar demo and ADS-B receiver location as examples.

### 24. Track lifecycle timeline (`lifecycle`)

- A timeline strip under the scrubber showing each track's lifetime, coasting gaps, alerts and the ID switches from SM01. Clicking a mark seeks there and selects the track.

### 25. Run report (`report`)

- `stonesoup-webgpu report FILE.ssr` writes a self-contained HTML report: ANEES/ANIS over time, GOSPA and its parts, per-track summary table, alert list, and a screenshot. Useful for attaching to issues and papers.

### 26. More than two trackers (`compare-n`)

- Generalise SSP1 comparison to up to four trackers fed the same scans, with a legend and per-tracker toggles. Needs a new message type through the extension mechanism.

### 27. Other producers (`producers`)

- A tiny standalone producer library with no Stone Soup dependency (Python, and a JavaScript/TypeScript one for browser or Node), so other tracking frameworks can stream to the viewer. An example ROS 2 node that subscribes to a tracks topic is a good demonstration.


---

## Found along the way

- Task 1: the brief says `label(track)` wins and metadata comes next. In `monitor.py` a `label` callable *replaces* the metadata lookup (returning None means no label). README matches the code, so the tests follow the code.
- Task 1: `backend/check.py` was deleted. The backend tests import the `backend/stream.py` shim, so it stays covered. Later references to `python backend/check.py` mean `pytest`.
- Task 3: on `ubuntu-latest` Chrome has no GPU and destroyed the WebGPU device ("WebGPU device lost (destroyed)") before the first frame. A probe of six browser setups found the fix: `--enable-features=Vulkan --use-vulkan=swiftshader --use-webgpu-adapter=swiftshader --disable-vulkan-surface`, which `smoke.mjs` adds when `CI` is set. Headed Chrome under `xvfb-run` also passed with those flags. Without them, headless Chrome, headed Chrome under `xvfb-run` and Playwright's Chromium all failed. The smoke job now gates merges.
- Task 3: the smoke test now waits up to 60 s for the first connection (the cold producer cache computes the loop on demand) and prints `#status`, `#state`, `#time`, `#notice` and `#count` on any failure.
- Task 4: `main.ts` is now 15 lines. The split is `dom.ts`, `state.ts` (shared mutable `state` object and the history buffer), `metadata.ts` (labels and source text), `camera.ts`, `scene.ts` (line and label building), `renderer.ts`, `connection.ts`, `session.ts`, `playback.ts` and `inspector.ts`. Module-level `let` variables that several modules touch became fields on `state` and `cam`, so those lines changed by prefix only. The production bundle grew from 30.85 kB to 32.90 kB (+6.7%, gzip 13.54 to 13.95 kB) because exported names and property prefixes don't minify. Smoke screenshots before and after are identical apart from the frame-time readout.
- Task 5: PyPI renders the README, where relative links are dead, so the README's links to `examples/` and `frontend/` files are now absolute GitHub URLs. Keep new README links absolute, including in task 6. In-page `#anchor` links only work on GitHub.
- Task 5: the roadmap's first changelog list wrongly included Jupyter and ground truth with NEES. Both were already in v0.1.0, so the 0.2.0 entry leaves them out.
- Task 5: the changelog is dated 2026-12-18. Change the date if the tag is pushed on another day.
- Task 6: the README is 20.7 KB, down from 30.4 KB. Moved word for word: SS01, local access and comparison formats to `docs/formats.md`; External producers and Producer API to `docs/producers.md`; Scaling, the radar results paragraphs with their table (under a new heading "Radar comparison results") and Benchmark to `docs/performance.md`. The only text edits are three cross references in External producers that now link to `docs/formats.md`, and a one-line pointer to the radar results in the README. Every internal link and anchor resolves (checked with a script). The README links to the docs files by absolute URL on `main`, so they only work once this is merged.
- Task 6: "Live mode", "State consistency", "Reproduce the warning", "CI" and "Verify" are still in the README. They are reference material too, so a later pass could trim them.
- Task 7: particle updates are scored from the predicted measurement's weighted mean and sample covariance (`ParticleUpdater.predict_measurement` samples measurement noise, so R is included). A singular sample covariance gives a no-score row for particle tracks, while a Gaussian track with a bad innovation still raises, as before. A degenerate particle cloud is drawn with the smallest diagonal jitter (1e-9, 1e-6 or 1e-3 of the largest variance) that keeps it positive definite in float32, because the viewer rejects a whole frame with a covariance it cannot factor.
- Task 7: flag bit 2 is not fully backwards compatible. Old viewers ignore the bit, but they throw on the NaN scores and drop the frame, so the formats page says to use matching versions. Only particle tracks without a usable measurement prediction produce such rows.
- Task 7: ANIS alerts are frequent on the example's 300-particle tracks because the sample covariance is noisy. More particles help.
- Task 8: the viewer no longer sorts instances when OIT is on (the default). `gaussian.wgsl` keeps `shade()` shared by the sorted `gaussian` and the `gaussianOit` entry points. The OIT weight uses `cam.forward.w` (the camera range, now uploaded in `uniforms[15]`) to normalise distance. The sorted path stays behind `?oit=0`. Benchmark (Intel gen-12lp, 1,024 instances): 6.1 ms sorted, 6.5 ms OIT median, about 7% slower, under the 20% threshold. Run-to-run noise on this machine is large (an earlier sorted run gave 4.0 ms at 1,024), so compare the two columns from one run. The smoke test checks the canvas centre pixel with two overlapping tracks in both modes.
- Task 9: GOSPA is computed in `monitor.py` with `linear_sum_assignment` rather than through Stone Soup's `GOSPAMetric`, because the trailer needs counts and that class reports missed and false costs in powers of c. A test checks the distance and parts against `GOSPAMetric.compute_gospa_metric`. ID switches use the monitor's own truth association (`truth_gate`, sticky links), so they agree with the truth overlay; missed and false counts use the GOSPA assignment and cut-off, which defaults to the same distance.
- Task 9: the old roadmap text said old viewers "have to ignore" the trailer. That isn't possible with the shipped decoder, which rejects any unexpected length. The docs and CHANGELOG say so and point to `scene_metrics=False`.
- Task 10: the ADS-B example sent no position before, so `origin` is new metadata (`{lat, lon, name?}`) and `monitor()` has a new `origin` argument. No wire format changed. The viewer converts lat/lon with the same WGS-84 ECEF to ENU formula as `examples/adsb_live.py` (`frontend/ground.ts`, tested against values from the Python function), but drops the up component, so the graticule lies in z = 0 while a real parallel 50 km out sits about 200 m below the tangent plane. The step is the smallest of 1, 2, 5 times a power of ten (0.001 to 10 degrees) with at most 10 intervals across the grid box, using the larger of the latitude and longitude spans. At LHR with a 50 km grid that is 0.2 degrees. Lines don't handle the antimeridian specially. The smoke test loads an SSR2 with an origin and checks for the airport label and coordinate labels. The bundle grew from 37.27 kB to 40.13 kB (gzip 15.48 to 16.67 kB). The graticule's labels use the collision grid below track labels and ignore the Labels toggle, so they stay when a busy scene turns track labels off.
- Task 10: the fixed-DOF restriction did exist. `monitor()` raised "monitor requires a fixed measurement dimension across all tracks" when a row's DOF differed from the first one seen, and `StoneSoupWebGPUStream` precomputed one bound table from a single `dof`. The wire format was already per row, and the viewer's plot line, `limit` and CSV already used each row's bound. The one viewer assumption was the instantaneous NIS limit, hardcoded to 7.8147 (3 DOF) in `inspector.ts`. It now uses `nisBound(row.dof)` in `consistency.ts`. A window that mixes DOFs is scored as sum(NIS)/n against chi-square(0.95, sum of the DOFs)/n. That is the exact test of the summed NIS, because independent chi-square variables add their degrees of freedom. A constant DOF gives the same numbers as before, and the pinned packet hashes did not change. A coasting row repeats the DOF of its last update. `plot_tracks` has a new optional `dofs` argument, and the stream's `dof` is now only the default. The old test that expected an error for mixed dimensions was replaced by per-row tests.
- Task 10: `examples/adsb_live.py` used to skip aircraft with no altitude. It now measures them on east and north only (2 DOF), and their altitude keeps its prior (0 m with a 1 km standard deviation) and coasts on the vertical velocity. So the drawn volume for such an aircraft is tall and its altitude is not a measurement. Aircraft on the ground are still skipped unless `--ground` is given. An aircraft that later reports altitude switches to 3 DOF on its own track.
- Task 10: recording limits at 1,024 tracks (tested in `frontend/limits.test.ts`, Chrome numbers measured by hand with a generated file). An SS01 frame is 16 + 128 × 1,024 = 131,088 bytes, 131,092 with its SSR length prefix, so 1,600 frames are 209,747,204 bytes (200 MiB), 6.3 times the 32 MiB (33,554,432 byte) cap. At most 255 frames fit (SSR1 33,428,464 bytes; 256 would be 33,559,556, 5,124 over). SSR2 adds 8 bytes plus the JSON, which still leaves room for 255. The two limits bound different things. 32 MiB (`frame.ts`, `session.ts`) is the size of a recording file, checked on the `File` before it is read, on open and on save. 128 MiB (`history.ts`) is an estimate of decoded memory (raw bytes + 512 + 1,024 per track row) for the live or detached review window only. The estimate is 1,180,176 bytes per single 1,024-track frame, so 113 frames are kept. Paired frames keep 56. Chrome with a live producer of 1,024 tracks: the slider stopped at 112 (113 frames) after 5 s and the heap peaked near 115 MB. Opening the 255-frame file took about 0.2 s and about 150 MB of heap (opened files are not budgeted), and the viewer paused at its first frame with 255 frames. The 256-frame and 1,600-frame files were each rejected whole, before reading, with the alert "Cannot open session. Error: 32 MiB maximum". Nothing is truncated or partly loaded. Save session of a 113-frame live window is 14.8 MB and opens again, and saving more than 255 frames of this size is refused with "Session exceeds 32 MiB. Reconnect in a fresh tab and save a shorter capture." No bug found, so no behaviour changed. The README and performance page now state the 255-frame consequence. The open alert does not say how many frames would fit, which could be improved.
