# Roadmap

Written 2026-12-18 against `main` at `bf1b0a0` (v0.1.0 is the only release, so everything from #7 onward is unreleased).

Do the tasks in order, one branch and one PR each, the same way PRs #1 to #15 were done.

**Status (2026-12-18):** tasks 1 to 5 are done and merged (PRs #16 to #20). Tasks 6, 7 and 8 are done (PRs #21, #22 and #23). Task 9 is done (PR #24) with the design recorded below. Task 10 is done (PRs #25, #26 and #27), and PRs #21 to #27 are merged. Phases 4 to 7 (tasks 11 onward) were drafted on 2026-12-18 and revised after an independent review by GPT-6.3 Astra, which rated the first draft 6.5/10. The revision was then re-checked (8.5/10) and corrected. Task 11 is done as a PR. Publishing 0.2.0 is tracked as task 11b: the PyPI publisher and GitHub environment are set up, and the changelog date, tag, verification and README install line remain. Task 12 is done (branch `contributor-guide`). Task 13 is done (branch `remote-access`). Task 14 is done (branch `numeric-contract`). Task 15 is done (branch `truth-time`). Task 16 is done (branch `quality-gates`). Task 17 is done (branch `compat-matrix`). Task 18 is done (branch `format-extensions`). Task 19 is done (branch `codec-properties`). Task 20 is done (branch `recording-input`). Task 21 is done (branch `browser-reach`). Task 22 is done (branch `recording-clock`). Task 23 is done (branch `a11y`). Task 24 is done (branch `canvas-fallback`). Task 25 is done (branch `mobile-pwa`). Task 26 is done (branch `accessible-tracks`). Task 27 is done (branch `bundled-viewer`). Task 28 is done (branch `local-viewer-cli`). Task 29 is done (branch `viewer-csp-tunnel`). Task 30 is done (branch `regressions`). Task 31 is done (branch `bundle-decode-budget`). Task 32 is done (branch `offline-shell`). Task 33 is done (branch `notebook-widget`). Task 34 is done. Task 35 is done. Task 36 is done. Task 37 is done. Task 38 is done. Task 39 is done. Task 40 is done. Task 41 is done. Task 42 is done. Task 43 is done. All 49 numbered tasks and 11b are merged and 0.2.0 is published (tag `v0.2.0`, 2026-12-19).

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

### 5. (Done) Prepare v0.2.0 for PyPI (`release-0.2`)

This task prepared the release (changelog, version, workflow, README). Nothing was published, and task 11 finishes the job.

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

## Phases 4 to 7: drafted and revised

Phases 4 to 7 were drafted on 2026-12-18 and revised after an independent review (GPT-6.3 Astra, 6.5/10 for the first draft). The review checked the remote tags, the PyPI JSON endpoint, the three bundled recordings and targeted Python and Node cases. It did not run the build, the browser matrix or the full test suites, so each task still has to run the standard checks.

Format rules for these phases:

- Phases 4 to 7 add no wire format on their own. Only task 40 (`extension-envelope`) authorises a new envelope, and it is the only task that may add a new outer magic. A later task may use an optional block only if its own text says so, and says which block.
- Every task keeps the existing formats (SS01, SSP1, SSR1, SSR2, SM01 where it is) and both pinned packet hashes in `tests/test_packets.py`. If a hash drifts, find out why. Don't repin it.
- Keep new README links absolute, as in the rules above.
- Ordering constraint: don't block offline viewing, notebooks, static sensors or scene-level lifecycle marks on the new wire format. Task 40 has to land before per-row state dimensions (task 41), detection blocks (tasks 47 and 48) or attributed ID switches. Tasks 43 and 44 need no new block, so they may land before task 40.
- Where a split task gives two branches, the first branch is the first PR and the second is the follow-up. Each is its own numbered task.

---

## Phase 4: release and correctness

Goal: the first install works, and the numbers the viewer shows are valid. A viewer that looks convincing while it shows invented truth, a score at the wrong time or a filter name the producer never supplied is worse than one that shows less.

### 11. (Done) Prepare and publish 0.2.0 (`release-0.2-ship`)

`v0.2.0` was never tagged, so PyPI has no `stonesoup-webgpu` (the PyPI JSON endpoint returns 404 on 2026-12-18) while the README says `pip install stonesoup-webgpu`. Only `v0.1.0` is tagged. `.github/workflows/release.yml` already checks the tag, smoke-tests the wheel and publishes in a separate PyPI job, so most of the machinery exists. Keep preparation, which an agent can do, apart from publication, which the owner has to do.

- Fold the `[Unreleased]` entries in `CHANGELOG.md` into `[0.2.0]` and set the date when the tag is pushed. Replace the contradictory "unchanged apart from coasting" with notes on flag bit 2, the NaN scores and SM01 compatibility. Disabling SM01 alone does not fix rows that have no score: NaN scores stay in the rows.
- Reuse the build and clean-import steps of `release.yml` in PR CI without publishing, so a broken package is found before tagging. CI installs the wheel and the sdist separately, outside the checkout, and verifies the imports and the version of each.
- Fix both install mentions in `README.md` and the "older than 0.3" wording in `docs/formats.md`. Until the release is out, the README says the git URL works today and `pip install stonesoup-webgpu` works once 0.2.0 is on PyPI.
- Mark task 5 as preparation, not publication, since nothing was published.
- **Owner:** after the PR is merged, confirm the date, publisher and tag, set up the trusted publisher on pypi.org (repo `MaxMil45/StoneSoup`, workflow `release.yml`, environment `pypi`) and the `pypi` environment on GitHub, then push `v0.2.0`. Don't push tags yourself. After publication, verify an exact `pip install stonesoup-webgpu==0.2.0` in a fresh venv before promoting that command in the README.

**Status:** the PR part is done. The owner steps (tag, publish, verify the exact PyPI install) are still open.

**Done when:** (PR) CI installs the wheel and the sdist separately outside the checkout and verifies imports and version, "older than 0.3" in the README and "before 0.3" in `docs/formats.md` are corrected, and the notes say that disabling SM01 leaves NaN scores intact. (Owner, after merge) the owner tags, publishes and verifies the exact PyPI install before promoting it: after publication, `pip install stonesoup-webgpu==0.2.0` in a fresh venv gives 0.2.0 and `from stonesoup_webgpu import monitor` works.

### 11b. (Done) Publish 0.2.0 (`publish-0.2`)

Task 11 prepared the release. This task tracks the publication steps until `pip install stonesoup-webgpu` works. Steps 1 and 2 need the owner's PyPI and GitHub logins. Only the owner pushes the tag.

- [x] 1. **Owner:** pending trusted publisher on pypi.org (project `stonesoup-webgpu`, owner `MaxMil45`, repository `StoneSoup`, workflow `release.yml`, environment `pypi`). Done 2026-12-18.
- [x] 2. **Owner:** `pypi` environment on GitHub (Settings → Environments), optionally with the owner as required reviewer and a `v*` tag rule. Done 2026-12-18.
- [x] 3. Set the date in `CHANGELOG.md`: change `## [0.2.0] - date set when tagged` to the day the tag is pushed. An agent can do this as a one-line PR, merged before step 4.
- [x] 4. **Owner:** push the tag from the latest `main` without touching the working tree: `git fetch origin`, then `git push origin origin/main:refs/tags/v0.2.0`. `release.yml` refuses a tag that disagrees with the version in `pyproject.toml` (0.2.0).
- [x] 5. **Owner:** watch the Release workflow in Actions. The `release` job builds, smoke-tests and creates the GitHub release; the `pypi` job publishes (approve it if a required reviewer is set). If `pypi` fails, fix the publisher settings and re-run only that job; don't re-tag.
- [x] 6. Verify in a fresh venv outside the checkout: `pip install stonesoup-webgpu==0.2.0`, then `python -c "from stonesoup_webgpu import monitor"`, and check https://pypi.org/project/stonesoup-webgpu/ renders the README with working links.
- [x] 7. After step 6, an agent changes the README install lines (and `CONTRIBUTING.md` if it mentions them) back to `pip install stonesoup-webgpu`, keeping the git URL as the way to get unreleased changes, and marks this task done.

**Done when:** `pip install stonesoup-webgpu` in a fresh venv installs 0.2.0, the GitHub release `v0.2.0` exists with the wheel and sdist attached, and the README's install line is the plain PyPI command.

### 12. (Done) Make a first contribution reproducible (`contributor-guide`)

A new contributor has to piece together the setup and the checks from the README and this file. This is cheap and removes friction for every later task, so it comes first.

- Add `CONTRIBUTING.md` with setup, branch and PR rules, the standard checks, the packet invariants (formats and pinned hashes) and a small example change.
- Add bug, feature and PR templates that ask for versions, renderer, a minimal reproduction and the expected behaviour. Explain how to leave out sensitive labels, locations and recordings.

**Done when:** a fresh checkout follows the guide through all standard checks, and a rendering issue can be filed using only a bundled sample.

### 13. (Done) Harden local access (`remote-access`)

`frame_server` and `serve_frames` in `stonesoup_webgpu/stream.py` accept arbitrary hosts and requests without an `Origin` header. The first draft proposed `monitor(..., host="0.0.0.0", token=...)` with a token in the URL. That misses the public server entry points and metadata: `frontend/connection.ts` discards query parameters when it polls `/metadata`, and the [OWASP WebSocket cheat sheet](https://cheatsheetseries.owasp.org/cheatsheets/WebSocket_Security_Cheat_Sheet.html) warns that tokens in query strings end up in logs. The public URL-token mode is dropped. Remote viewing is covered by SSH loopback forwarding instead (the Content-Security-Policy and forwarding documentation is task 29).

- Reject non-loopback binds in `frame_server` and `serve_frames`, which take a `host` argument. `monitor` has no host argument, so verify that it stays loopback-only. Refuse disallowed origins in all three, and say in the changelog and `docs/formats.md` what changes for existing callers.
- Write `SECURITY.md` and a threat model note: what the loopback server accepts, the origin checks, and what a malicious recording can and cannot do.
- Test allowed, denied and absent `Origin` for WebSocket and metadata requests through all three entry points, and that a disallowed bind and a disallowed origin fail with a clear message.

**Done when:** tests show a non-loopback bind is rejected by `frame_server` and `serve_frames`, `monitor` stays loopback-only, and allowed, denied and absent origins behave as specified for WebSocket and metadata requests through all three, and the pinned packet hashes are unchanged.

### 14. (Done) Validate covariance and innovation maths (`numeric-contract`)

Reproduced bug: with residual (2, 0) and innovation covariance diag(4, -4) the encoder reports NIS 1, which is a nominal score from an indefinite covariance. A second reproduced case is the east/north block [[0.11, 0.3], [0.3, 0.81818193]] with the other axes independent and unit variance: `_drawable` in `stonesoup_webgpu/monitor.py` accepted it without jitter, while `factor` in `frontend/frame.ts` rounded the second pivot to zero.

- Reject an indefinite innovation covariance before scoring. Preserve the documented Gaussian error path and the particle no-score path (flag bit 2).
- Factor the transmitted values in float64 and validate the rounded output, so the producer and the viewer agree on which covariances are valid.
- Check finite float32 conversion, near-singular cases, large GOSPA orders and the 6,144 DOF viewer ceiling in `frontend/consistency.ts` against the producer's 65,535 limit.

**Done when:** shared Python and TypeScript fixtures agree on validity and reference values within documented tolerances, an invalid innovation cannot earn a nominal score, and the pinned demo hashes pass.

### 15. (Done) Align state, truth and scan times (`truth-time`)

The encoder in `stonesoup_webgpu/monitor.py` looks up truth at the scan stamp, so an update that falls between scans can be scored against truth from a different time. Reproduced: a 0.5 s update inside a 1 s frame, with unmatched truth present at 0.5 s, gives a cross-time NEES.

- Specify what happens when an update falls between scans, and document the policy for delayed observations.
- Keep scan-level GOSPA on a common epoch. Either withhold incompatible comparisons or explicitly align states before scoring.
- Update the README to describe the timestamp that is actually transmitted.

**Done when:** tests with a moving truth, a delayed update, an exact update and a coast show no cross-time NEES and no misleading scene score.

### 16. (Done) Separate lint and typing (`quality-gates`)

Strict TypeScript (`frontend/tsconfig.json`) and the Stone Soup range `>=1.9,<2` (`pyproject.toml`) already exist, so this is smaller than the first draft. It is one PR for static checks only.

- Python: `ruff` (lint and format) and `mypy` or `pyright` on `stonesoup_webgpu`. TypeScript: add ESLint on top of the existing strict settings. All run in CI.
- Report coverage for both suites, with the numbers in the PR. Don't set a threshold that forces pointless tests.

**Done when:** CI runs the lint, type and coverage steps and passes.

### 17. (Done) Test the supported versions (`compat-matrix`)

- Run pytest on the supported minimum and latest Python and Stone Soup combinations on Linux, with representative Windows and macOS jobs. Pin the lower Stone Soup bound that the matrix proves.
- Keep the matrix small enough that it does not slow every PR. Say in the PR which combinations are not covered.

**Done when:** the matrix passes in CI and `pyproject.toml` states the lower bounds it was tested at.

### 18. (Done) Freeze the legacy vectors (`format-extensions`)

Tasks 7 and 9 showed the problem: old viewers reject any unexpected length or NaN. Reproduced: appending `TEST`, a little-endian length of 16 and 16 zero bytes to one bare SS01 row gives 24 bytes that `decodeSS01` in `frontend/frame.ts` accepts as truth, with a NEES of about 1.32e25. Optional truth, paired frames and SM01 already depend on the length, so the decoder has to be pinned before anything is added.

- Write `docs/formats.md` as a specification with byte offsets, hex test vectors and a compatibility policy. Include the length ambiguity above as a documented hazard.
- Add golden files: `turn.ssr`, `radar.ssr`, `compare.ssr` and small SM01 and no-score samples must keep decoding in every future version, enforced in pytest and in vitest (`frontend/frame.test.ts` already opens the three samples).
- Add a test-only Python reader for SSR1, SSR2, paired frames, SSP1 and their suffixes, reusing `unpack_frame` for bare rows, so the vectors are checked in both languages.
- No decoder behaviour or format changes here. This task freezes what exists. The envelope is task 40.

**Done when:** every golden file decodes to the expected fields in both pytest (through the test-only reader) and vitest, and the pinned packet hashes are unchanged.

### 19. (Done) Property tests for the codecs (`codec-properties`)

- `hypothesis` for the Python encoder: generate valid packets and round-trip them through `unpack_frame`. Mutate lengths, flags, DOFs and offsets.
- `fast-check` for `frame.ts` decoding of random and truncated buffers. Some truncations are legal legacy frames, so the tests assert either the expected semantics or a controlled rejection. They must never hang or allocate without bound.
- Cover bit 2 with finite scores, which `unpack` in `frontend/frame.ts` currently permits. This task fixes it: bit 2 requires three NaN scores, and scored rows require finite scores. A test that only exercises the current bug can pass, so the tests assert the corrected rule.

**Done when:** CI runs the property tests and they pass, bit 2 requires three NaNs, scored rows require finite scores, and valid legacy truncations decode as specified. If a pinned hash drifts, investigate it and don't repin.

### 20. (Done) Bound recording downloads and isolate file review (`recording-input`)

`frontend/session.ts` calls `response.blob()` on a share-link download before it checks the 32 MiB limit, so an oversized or endless response is read in full first.

- Count the bytes as they stream, accept exactly 32 MiB, cancel on the first excess byte, handle responses without a length, and let the user cancel or replace an in-flight load.
- Keep the previous review if a load fails. Show the number of skipped frames, and give a useful reason when live decode errors repeat.
- Keep the 1,600-frame and 64 KiB metadata limits.

**Done when:** a response of exactly 32 MiB loads, an oversized chunked response is cancelled on the first excess byte, a stale download cannot replace a newer file, and a bad live packet followed by a valid one recovers visibly.

---

## Phase 5: universal review

Goal: anyone with a recording or a tracker can review it on any common browser, with the keyboard, on a phone and offline, without Node. The order interleaves accessibility and playback correctness with the reach work on purpose.

### 21. (Done) Extract the viewer controller (`browser-reach`)

`frontend/renderer.ts` already reports a missing WebGPU adapter and device loss, but it also calls `connect()`, advances time and refreshes the inspector inside GPU startup. The Canvas fallback in task 24 cannot share that code until it is separate. This is a refactor with no visible change.

- Move connection start, time advance and inspector refresh out of `renderer.ts` into a renderer-independent controller. `main.ts` stays a wiring file.
- Test the controller with a stub renderer. The forced 2-D, absent adapter, rejected device and device-loss cases belong to task 24, which adds the fallback.
- Don't rename DOM ids or CSS classes.

**Done when:** `npm test`, the build and the smoke test pass, the controller runs with a stub renderer in a unit test, and the diff is mostly moves.

### 22. (Done) Use the recording clock (`recording-clock`)

`frontend/renderer.ts` advances replay by a fixed 50 ms per frame, so a 5 s ADS-B recording replays in 50 ms per step and a 1 s turn recording plays at the wrong speed.

- Replace the controller's fixed 50 ms step with timestamp deltas and an explicit speed control. Define the fallback for repeated times, gaps and loop resets.
- Make plot and trail labels show elapsed time. Keep single-step navigation frame-based, and distinguish lost frames from missed detections.

**Done when:** a fake clock advances 20 Hz, irregular and 5 s ADS-B fixtures correctly at 1x and 10x (the bundled turn recording already runs at 20 Hz, and at 1x two consecutive ADS-B frames stamped five seconds apart take five seconds), with no drift across pause and resume.

### 23. (Done) Keyboard control and accessible plots (`a11y`)

`frontend/playback.ts` already handles Space and the arrow keys, and `frontend/inspector.ts` already spells out HIGH ANIS. The remaining gaps are keyboard camera control, plots that mean nothing to a screen reader and colour-only cues.

- Every control is reachable by keyboard with visible focus. Add keyboard camera controls and a help overlay (`?`) that lists the shortcuts.
- Add a text summary for each plot and a non-colour cue for peaks and alerts (shape or text). Offer a colour-vision-safe palette and honour `prefers-reduced-motion` and `prefers-color-scheme`.
- Add an axe-core check to the smoke test and run it on the empty and populated views. The drawer state is checked in task 25.

**Done when:** a keyboard and screen-reader pass covers open, select, explain alert and export, and axe reports no serious or critical violations in the empty and populated views.

### 24. (Done) Add a Canvas 2D fallback (`canvas-fallback`)

The viewer is WebGPU only. Check which browsers work (Chrome, Edge, Firefox, Safari on desktop; Chrome Android; Safari on iOS) and record the result as a table in the README.

- Replace a blank page with a message naming the missing browser feature and the browsers that work.
- Draw a top-down fallback with 2-sigma ellipses, truth, labels, the timeline, the inspector and the plots, using the east/north marginal including the cross-covariance. It is used automatically when WebGPU is unavailable and can be forced with `?renderer=2d`. Decoding, playback and the inspector are shared through the task 21 controller.
- Run the smoke test in the fallback mode as well. Test forced Canvas (`?renderer=2d`), a missing adapter, a rejected device, and device loss with the selection preserved.

**Done when:** the forced, missing-adapter, rejected-device and device-loss cases pass with the selection preserved, both paths agree on a rotated-ellipse fixture, the selected ID, the scores and the CSV, and the README table lists the browser, OS, device, date and rendering path for each check, with untested combinations marked as untested.

### 25. (Done) Touch input and small screens (`mobile-pwa`)

`frontend/camera.ts` has a single drag state, so there is no multi-touch. Touch and installation have independent failure modes, so installation is a separate task (32).

- Replace the single drag state with pointer tracking that handles cancellation: one-finger orbit, two-finger pan, pinch zoom, tap to select.
- Collapse the inspector into a drawer below 700 px wide.
- Smoke at 390 x 844 with touch emulation, in portrait and landscape. Test tap, pinch, pan, drawer focus and scrubbing, and run axe on the drawer open and closed.

**Done when:** the radar sample can be opened, scrubbed and have a track selected on a phone-sized viewport in both orientations, and focus and axe checks pass with the drawer open and closed.

### 26. (Done) Track table (`accessible-tracks`)

The inspector's existing table lookup targets the first `tbody` in the page, so adding a second table would break it.

- Scope that selector first, then add a sortable track table (id, label, NIS, ANIS, NEES, alert state) that mirrors the canvas.
- Focus survives live sorting, and live updates do not announce on every tick.

**Done when:** the table is readable by keyboard and screen reader in live and review modes, focus survives live sorting, and axe passes with the table present.

### 27. (Done) Ship the viewer inside the wheel (`bundled-viewer`)

Today `monitor()` users need the hosted viewer (internet) or Node to build `frontend`. Air-gapped and locked-down machines, common for tracking work, can use neither. Building the frontend needs Node, so the build has to be staged so that Git and source installs don't break.

- Stage the Vite output with Node in distribution CI and ship it in both the sdist and the wheel. Test rebuilding from the sdist without Node, and keep a documented Git or editable-install path.
- `frontend/vite.config.mjs` copies every example recording (9,767,939 bytes before compression). Measure the wheel, state its size in the PR, and keep the Samples menu consistent with what is bundled.
- The hosted viewer keeps working unchanged.

**Done when:** the built wheel contains the viewer assets, a rebuild from the sdist works without Node, and the wheel size is stated.

### 28. (Done) Serve the viewer and view files from a CLI (`local-viewer-cli`)

- Serve the packaged assets over HTTP from `monitor()` on its port, with the same loopback and origin rules, and print the local URL. Serve only packaged assets and the explicitly selected file.
- Distinguish an HTTP GET from a WebSocket upgrade at `/`, use the actual bound port, and suppress the default live retries in file mode.
- Keep the existing demo command in `pyproject.toml`. Add `stonesoup-webgpu view FILE.ssr`.

**Done when:** a clean, offline install of the wheel opens a file from outside the checkout, runs the radar demo and connects to a non-default monitor port without external requests.

### 29. (Done) Document forwarding and test the CSP (`viewer-csp-tunnel`)

Follows task 13. The token mode was dropped there, so this documents the supported way to view a remote tracker.

- Document SSH loopback forwarding for a tracker on a server and a viewer on a laptop.
- Add a Content-Security-Policy to the hosted viewer and the bundled server, and test it against hosted samples, shared recordings, custom producers and local assets.

**Done when:** forwarded live and metadata requests work and the CSP tests pass for all four cases.

### 30. (Done) Make the visual check stable (`regressions`)

The first draft proposed a pixel comparison of the smoke screenshot. `frontend/smoke.mjs` captures a paused live stream with a changing buffer and a P95 readout, so that comparison is unstable as it stands.

- Use a fixed recording, frame, viewport, device pixel ratio and pinned browser. Mask the timing readout. Upload the expected, actual and diff images as an artifact.
- Compare with a tolerance (for example pixelmatch).

**Done when:** ten repeat captures pass, and removing a known contour makes the check fail.

### 31. (Done) Budget bundle size and decode speed (`bundle-decode-budget`)

- Budget gzip JS and CSS separately from the recordings, and require a reviewed baseline change above 10%.
- Add a decode benchmark under Node in CI and report the median decode throughput with the runtime and the fixture named. GPU timings stay local because SwiftShader is too noisy to gate on.

**Done when:** a change above the budget fails CI until the baseline is reviewed, and the benchmark reports a median with its runtime and fixture.

### 32. (Done) Installation and offline shell (`offline-shell`)

- Make the hosted viewer an installable PWA. Scope the service worker to the Pages project path, and exclude producer data, private files and shared URLs from the cache.
- Test an update while an old tab is open.
- File handling for `.ssr` is optional, where supported.

**Done when:** a cold offline reload opens a local file after one successful online install. Offline samples are promised only if they are actually cached.

### 33. (Done) Notebook recording widget (`notebook-widget`)

`MonitorHandle` in `stonesoup_webgpu/monitor.py` already embeds a hosted iframe, and its URL is tested in `tests/test_monitor.py`. Inline display exists, but not for recordings or without a reachable port.

- Add an optional `anywidget` widget (`pip install stonesoup-webgpu[notebook]`) and `stonesoup_webgpu.show("file.ssr")` for recordings. Keep the hosted iframe as a fallback.
- Package the widget assets locally, and scope DOM and state per instance.

**Done when:** two cells work independently with browser loopback blocked, and the actual JupyterLab, VS Code and Colab results are recorded. Any environment that was not tested is recorded explicitly as untested.

### 34. (Done) Live frames over the kernel (`notebook-live`)

In Colab or a remote JupyterHub the browser can't reach the kernel's loopback port.

- Send binary frames and metadata over the widget comm through a bounded queue, with `handle.show()` on a `MonitorHandle`.
- Rerunning a cell releases its subscribers, and stop and error propagate to the widget. Test queue overflow with a slow subscriber.

**Done when:** rerunning a cell releases subscribers, stop and error propagation survive, a slow subscriber overflows its bounded queue as specified, and the JupyterLab, VS Code and Colab outcomes are recorded, with untested environments marked as untested.

---

## Phase 6: science and adoption

Goal: the published numbers can be reproduced, the documentation is published with the viewer, and the project can be cited and introduced to Stone Soup users. This is also where the envelope lands.

### 35. (Done) Reproduce the published results (`reproduce-results`)

- Regenerate the radar table in `docs/performance.md` from transmitted values. Record the input digest, versions, seed, windows and the exclusion of T-01, and explain why the inspector's population differs.
- Check nominal coverage on independent seeded Gaussian runs with fixed tolerances. Keep time-correlated NEES and overlapping ANIS windows out of the independent-trial counts.

**Done when:** one command reproduces every rounded table entry or reports the differing cell, and a deliberately mis-scaled covariance fails the calibration check.

### 36. (Done) Publish the guides (`docs-site`)

`.github/workflows/pages.yml` uploads only `frontend/dist`, so docs can't be published next to the viewer yet. Fix the stale docstrings and deployment paths first: "fixed measurement dimension" in `stonesoup_webgpu/monitor.py` (wrong since task 10), and the checkout-only import and "minimum one row" statement in `docs/producers.md`.

- Build one Pages artifact with the viewer and the guides under `/StoneSoup/docs/`. Tutorials: first tracker, comparison, ADS-B, reading consistency plots. A short page on what the colours and alerts mean for readers new to NIS and NEES, and troubleshooting (WebGPU unavailable, port busy, Colab).

**Done when:** a project-prefix link check reaches the viewer, samples and guides, and the quickstarts run from an installed wheel.

### 37. (Done) Publish the API reference (`docs-api`)

- Generate the API reference from docstrings and add it to the same Pages artifact.

**Done when:** the project-prefix link check also reaches the API pages, and every public name in `stonesoup_webgpu/__init__.py` has a reference entry.

### 38. (Done) Make releases citable (`citation`)

- Add `CITATION.cff` with confirmed authorship, repository, licence and release metadata, validated in CI.
- Give the owner a Zenodo archival checklist that distinguishes the project DOI from each release DOI. Include only verified identifiers.

**Done when:** the citation metadata validates against the release tag, and the checklist includes a DOI resolution check before any badge is published.

### 39. (Done) Prepare a Stone Soup integration example (`stonesoup-tutorial`)

- Write a short tutorial using public APIs, a seeded tracker, an offline recording and optional live monitoring. Keep the viewer dependencies optional for upstream readers.
- Run it against the supported Stone Soup versions, and prepare an upstream documentation proposal for the owner to review.

**Done when:** the tutorial runs from installed packages without checkout imports, closes cleanly and reproduces a documented score. Upstream acceptance is outside this PR.

### 40. (Done) Add the opt-in extension envelope (`extension-envelope`)

Tasks 43 and 44 do not depend on it and may land before it. This is the only task in Phases 4 to 7 that authorises a new envelope. It builds on the frozen vectors in task 18, and it is deliberately not placed in front of offline viewing, notebooks, static sensors or scene-level lifecycle marks.

- Use a distinct outer magic and version, then a length-delimited, unchanged legacy message and bounded tagged blocks (4 ASCII bytes, `u32` length, payload). Don't extend the bare SS01 length. Keep SM01 where it is. Metadata stays optional, and SSR1 has none.
- Define the rules for duplicate tags, an unknown required block, truncation and size limits. Python `unpack_frame` in `stonesoup_webgpu/stream.py` reads bare SS01 only, so both languages need the new reader.
- Specify how required tags are signalled. Only opt-in streams advertise the new version, so existing producers and viewers see no change. Validate every length before any payload allocation. The current root extraction in the viewer assumes bare SSP1 offsets, so an envelope around one complete SSP1 has to keep the root A-only feed and both sides on `/compare`.
- Bump `format_version` in `/metadata`, and show a visible "newer format, update the viewer" notice instead of dropping frames silently.

**Done when:** both languages agree on the expected decoded fields, including empty cases and an envelope around one complete SSP1 (the root feed stays A-only and `/compare` keeps both sides), unknown optional data survives a re-save byte for byte, malformed lengths fail before any allocation, unsupported versions produce a visible notice, and all golden files from task 18 still pass.

### 41. (Done) Make consistency references dimension-aware (`state-dof`)

- This task authorises a per-side, per-row block in the task 40 envelope. It carries the original estimate dimension and the matched truth dimension (truth is padded too), and the covariance regularisation. Keep the measurement DOF separate. Never infer padding from a zero altitude.
- Withhold NEES when the estimate and truth dimensions do not match. Test the plot and the inspector in this task.
- Use the original state subspace for NEES when truth has matching dimensions. For N independent valid matches, use the summed state DOF for the chi-square limits, divided by N. Identify the illustrative legacy assumptions, the gating bias and regularised particle scores.
- Share the calculation between the plot, the inspector and the report. Keep the documented unavailable-ensemble rule for invalid covariances.

**Done when:** SciPy fixtures for 4-D, 6-D, mixed, unmatched, dimension-mismatch and singular cases agree across the plot and the inspector, and one 4-D plus one 6-D match uses 10 DOF divided by two for the bounds.

### 42. (Done) Run report (`report`)

- Add a browser-exported offline HTML report that reuses the viewer's calculations and the task 41 tests. It contains consistency plots, scene components, track summaries and alerts. Compute scene summaries directly from the frames, show missing data explicitly, escape labels, and include a deterministic SVG overview. The track CSV in `frontend/history.ts` omits empty scans and localisation, so the report must not copy it.
- Defer the `stonesoup-webgpu report` CLI to a separate PR, after the browser report is shown to match. Don't require a browser install for a screenshot.

**Done when:** the report opens with networking disabled and agrees with the inspector on single, paired, SSP1 and empty SM01 fixtures.

---

## Phase 7: diagnostics and interoperability

Goal: show what the tracker saw and where, and let other frameworks produce data. Everything here is optional and independent of the earlier phases except where a task says it needs task 40.

### 43. (Done) Track lifecycle and scene events (`lifecycle`)

`frontend/history.ts` already supports peaks. SM01 carries only an ID-switch count, so a switch can be shown but not attributed to a track.

- Draw a timeline strip under the scrubber for track lifetimes, coasting gaps and alert peaks. Show ID switches on a separate scene lane that seeks to the scan without selecting a track.
- Don't offer switch attribution until an explicit event block exists (task 40 and a later task that authorises that block). This task needs no new block and may land before task 40.

**Done when:** keyboard and pointer navigation handle coasting, omitted tracks, dropped sequences, loop resets and identical IDs on different trackers.

### 44. (Done) Sensors from measured geometry (`sensors`)

Radar metadata in `stonesoup_webgpu/demo.py` places the radar at (2200, 400, 0) m. `examples/adsb_live.py` supplies only a query centre, not a receiver position or a coverage model, so label it as a query centre.

- Draw optional sensor markers from metadata (position first). Show a field of view or range volume only where the producer supplies those values. Keep this PR to markers and defer coverage volumes until measured geometry exists. It needs no new block and may land before task 40.

**Done when:** the existing radar recording places the marker correctly in both views, and a missing range, orientation or field of view produces no invented coverage.

### 45. (Done) A small Python producer codec (`producers`)

`stonesoup_webgpu/stream.py` already avoids Stone Soup imports, but package initialisation imports the monitor eagerly, so a Stone Soup-free install can't import it. The default filter type 1 (EKF) is wrong for generic and particle producers.

- Provide an installable codec that doesn't require Stone Soup, so the main package's mandatory Stone Soup dependency is not needed to produce frames. Accept plain arrays and scores. Keep existing imports working, and share the test vectors and a named golden frame with task 46.
- Add explicit metadata for the filter type, so generic and particle producers don't claim to be an EKF.

**Done when:** in a clean environment without Stone Soup the codec generates the named golden frame, the inspector shows the generic and particle filter labels, the viewer opens it, and the existing imports and pinned hashes are unchanged.

### 46. (Done) A TypeScript producer (`producer-ts`)

- A small library for browsers (a recording writer or a transport adapter) and for Node (a WebSocket server), using the shared vectors and the same named golden frame as task 45.

**Done when:** Python and browser TypeScript emit the same named golden frame byte for byte, the frame replays through the Node server, and the browser opens the recording.

### 47. (Done) Capture detections once (`detections`)

The viewer shows tracks and truth but not what the tracker saw. `_scans` in `stonesoup_webgpu/monitor.py` sees detections directly only in comparison mode, and a detector must never be iterated twice.

- Accept an explicit scan snapshot, or tap the existing iteration.
- Define a bounded optional block with scan-local IDs, the ENU projection, unavailable coordinates and per-tracker links. This task authorises the detection block in the task 40 envelope, and supplies the seeded crossing fixture that tasks 48 and 49 reuse. An unassigned detection does not prove clutter.

**Done when:** on the seeded crossing both decoders recover identical points, unavailable positions and distinct A/B links, the detector is read once per scan, and with the option off the bytes are unchanged.

### 48. (Done) Overlay detections (`detection-overlay`)

- Render the task 47 fixture. Draw detections as points, coloured by whether each was associated, with a line from each associated detection to its track. Toggle with **Detections**.

**Done when:** a seeded crossing replays identical points and different A/B links in both renderers, with one detector read per scan and no change when disabled.

### 49. (Done) Guided examples gallery (`example-gallery`)

- Link stable recording, tracker and time selections for the turn, the radar convergence and the two-tracker comparison, with a short explanation and the expected numbers.
- Reuse the task 47 fixture for the gallery, and add to it a small deterministic crossing with clutter, a miss and reacquisition. Let the reader step through the associations and see where GOSPA and the track alerts disagree. Include an accessible event list.

**Done when:** every link opens at the documented frame in both renderers, keyboard navigation reaches the events, and CI checks the quoted values from the recordings.

---

## Phase 8: real-world scenarios

Written 2026-12-19. Goal: a viewer who knows nothing about tracking should see, within a minute, a tracker go wrong, the viewer show it, and a fix make it go right. Every bundled sample today is synthetic. In `turn.ssr`, tracker A and B are an EKF and a UKF on a linear model and agree at every frame. None of the samples is framed as a problem someone would recognise.

Rules for this phase, on top of the rules above:

- No wire format changes. Scenario text and ground geometry go in the SSR2 metadata JSON and live `/metadata` (the same way `origin` and `sensors` work). Old viewers ignore unknown metadata keys, so no new SSX1 block is needed.
- `turn.ssr`, `radar.ssr`, `compare.ssr`, `crossing.ssr`, `demo.py` and the pinned hashes stay unchanged. New scenarios are new files.
- Each new sample stays at or under 2 MiB. The SSR2 metadata stays under the 65,536-byte limit. Each is regenerated by a script in `examples/` or `scripts/`. Synthetic ones are seeded and byte-reproducible; real ones are recorded once and committed.
- Each scenario has A as the broken or naive tracker and B as the fix, so pressing **A**/**B** shows the difference. Each gets a section in `docs/gallery.md` generated by `scripts/make_gallery.py` (CI checks it) and an entry in the **Samples** menu, plus a story (task 50) whose numbers come from the recording.
- Write captions plainly. Say what the reader should look at and what it means. No marketing language.

### 50. (Done) Scenario stories and plain-English readouts (`story`)

- Define an optional `story` metadata object: `title` (at most 80 characters), `question` (at most 200), and `captions`, a list of at most 16 `{ "time": seconds, "text": at most 280 characters, "tracker": "a"|"b" optional, "track": id optional }` sorted by time. Validate in Python and TypeScript, and drop invalid entries without failing the recording. `monitor()` and the recording writers accept `story=`. Document it in `docs/formats.md` next to `origin` and `sensors`.
- When a recording or live session with a story loads, show the title and question in a dismissible card. Show the caption for the current time near the scrubber, with previous/next buttons that seek to each caption's time (and pick the tracker and track if given). Mark the caption times on the lifecycle strip. It's DOM only, so it works in both renderers. Make it keyboard and screen-reader accessible (task 23 rules).
- Add plain-English readouts beside the existing numbers, keeping the numbers: HIGH ANIS shows "overconfident: measurements fall outside the predicted uncertainty", NEES above the upper bound shows "error larger than the filter believes", below the lower bound shows "conservative: uncertainty larger than the error", coasting shows "no measurement: predicting". Use the same bounds the inspector already uses (`frontend/consistency.ts`), so the words and the numbers can't disagree.

**Done when:** a fixture with a story shows the card, steps through the captions with the keyboard in both renderers, and seeks to the right frame, tracker and track. Invalid stories are dropped with no error. The readouts match the existing alert and bound logic in unit tests. A recording without a story looks exactly as before.

### 51. (Done) Ground overlays and a scale bar (`overlays`)

- Define an optional `overlays` metadata list (at most 32 entries, 4,096 points in total): `{ "name": optional, "kind": "runway"|"coast"|"road"|"boundary"|"line", "points": [[lat, lon], ...] }` (needs a valid `origin`), or `"points_enu_m": [[east, north], ...]`. Validate both languages and skip invalid entries. Convert lat/lon with the existing `frontend/ground.ts` projection.
- Draw them as lines on the ground plane in WebGPU and Canvas 2D, styled by kind and sitting under the tracks. Add a small distance scale bar that follows the camera zoom in both views.
- Document in `docs/formats.md`. `monitor()` accepts `overlays=`.

**Done when:** a fixture with lat/lon and ENU overlays draws the same lines in both renderers (checked in unit tests on the projected vertices and in the smoke test). Invalid entries are skipped. The scale bar shows a correct round distance at two zoom levels.

### 52. (Done) A turn the model doesn't expect (`manoeuvre`)

- New seeded comparison `examples/manoeuvre.py` writing `examples/manoeuvre.ssr`: a few targets fly straight and then make a sustained coordinated turn. Tracker A uses a nearly constant-velocity model. Tracker B uses a model that allows for the turn (a constant-turn or IMM model if the supported Stone Soup versions have it, otherwise a manoeuvre-adapted process noise, explained in the docstring). Both read the same detections, with truth and SM01.
- B's alerts during the turn must be clearly fewer than A's, and B's mean NEES must stay nearer its bounds. Captions point at the turn start, A's alert, the same moment on B, and the recovery. Make it the first item in **Samples**.

**Done when:** the script reproduces the file byte for byte, the gallery numbers are CI-checked, and the story's numbers match the recording.

### 53. (Done) Find the bug: late timestamps (`latency-bug`)

- New seeded comparison `examples/latency.py` writing `examples/latency.ssr`. The sensor delivers each detection 200 ms after it was measured. Tracker A stamps detections with arrival time (the bug). Tracker B uses the measurement time. Same detections, same filter otherwise, with truth and SM01. Targets include straight legs and manoeuvres, so the error shows when they speed up or turn.
- The story shows the core point: on straight legs both look fine; once targets manoeuvre, A's NIS goes amber and its tracks lag the truth while B stays quiet. The captions say this is a common fault in fielded systems and that the position view alone barely shows it.

**Done when:** the script reproduces the file byte for byte, A's alert count over the recording is several times B's, the gallery numbers are CI-checked, and on straight legs the two trackers' mean position error stays within a stated margin (quoted from the recording).

### 54. (Done) GPS dropout: predicting blind (`gps-dropout`)

- New seeded comparison `examples/dropout.py` writing `examples/dropout.ssr`: a ground vehicle on a road (drawn with a task 51 overlay, ENU) passes through a 15 s measurement gap (a tunnel) and turns inside it. Tracker A deletes tracks after a short coast and starts a new ID afterwards (an ID switch in SM01). Tracker B coasts with growing covariance and reacquires the same ID.
- Captions explain coasting, why the uncertainty grows, and the ID switch.

**Done when:** the script reproduces the file byte for byte, A shows the ID switch and B doesn't, B's covariance during the gap grows monotonically (tested), and the gallery numbers are CI-checked.

### 55. (Done) Real aircraft on approach (`adsb-sample`)

- Record about 3 to 5 minutes of real arrivals with `examples/adsb_live.py --record` (adsb.lol, ODbL) at one busy airport. Extend the script, if needed, to run two trackers on the same polls: A as it is today and B with a turn-tolerant model or process noise. Commit the result as `examples/approach.ssr` with `attribution`, `origin`, runway overlays from published runway threshold coordinates (cite the source in the script), and a story. No truth, so the story is about NIS, coasting and gaps.
- The file is recorded once. Document how to re-record it and that the numbers come from that capture. Keep callsigns as broadcast. Credit adsb.lol in the viewer (the existing attribution field) and in `docs/gallery.md`.
- If the feed can't be reached, stop and note it in "Found along the way" without committing a substitute.

**Done when:** the file opens in both renderers with runways drawn under the traffic, the attribution shows, the gallery numbers are CI-checked against it, and the re-record steps are written down.

### 56. (Done) Real ships in a harbour (`ais-sample`)

- From one day of US AIS data (NOAA / BOEM MarineCadastre, public domain), cut 10 to 20 minutes of traffic in one harbour. Write `scripts/make_ais.py`, which reads the downloaded file (its path is an argument, never committed) and writes `examples/harbour.ssr`. Track the positions with A (constant velocity, tuned for aircraft-like speeds) and B (tuned for slow ships that stop and turn), with a coast or harbour overlay and a story. Commit only the small extracted input (CSV under `examples/data/`, with the source and licence noted) so the recording can be reproduced without the large download.
- If the source can't be downloaded in a reasonable size or time, stop and note it in "Found along the way".

**Done when:** `scripts/make_ais.py` reproduces the file from the committed extract, the file opens in both renderers with the overlay, and the gallery numbers are CI-checked.

---

## Deferred (not committed)

These are not part of the numbered sequence and need a demonstrated need first.

### Four trackers (`compare-n`)

Selection in `frontend/inspector.ts` is boolean, and the history cost in `frontend/history.ts` counts two sides. An optional block cannot redefine SSP1. The work is a new protocol, memory budget and UI without a four-way use case.

Revive when someone has a real four-tracker example and wants it in the viewer. Then split it into indexed selection, a separately specified message and the UI. **Done when:** four unequal sets, including an empty side, replay under the memory budget with independent labels, IDs, metrics and CSV, and the existing two-way recordings still pass.

### Also deferred

- Direct public binding or URL tokens: query tokens appear in logs, and `/metadata` polling drops them. Use SSH forwarding (task 29).
- A ROS 2 node: nobody has specified the message type, the coordinate frame or the covariance mapping.
- A report CLI that depends on a screenshot: it would force a browser install. The browser report (task 42) comes first.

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
- Roadmap review (2026-12-18): an independent review found five bugs in shipped code. `decodeSS01` accepts a bare SS01 row followed by `TEST`, a length and 16 zero bytes as truth, giving NEES of about 1.32e25 (task 18 freezes the vectors, task 40 adds an unambiguous envelope). An indefinite innovation covariance such as diag(4, -4) scores NIS 1, and some east/north blocks are accepted by `_drawable` but rounded to singular in `factor` (task 14). A truth row is looked up at the scan stamp, so an update between scans is scored across time (task 15). Replay advances a fixed 50 ms per step regardless of timestamps (task 22), and `session.ts` reads a whole share-link download before the 32 MiB check (task 20).
- Task 11: `CHANGELOG.md` now has an empty `[Unreleased]` and one `[0.2.0]` entry headed `date set when tagged` (the owner replaces it with the tag date). It was already dated 2026-12-18 in the file, and the old wording "unchanged apart from coasting" is replaced by notes on flag bits 1 and 2, NaN scores, the SM01 trailer and optional metadata. The notes say that `scene_metrics=False` removes the trailer only, so rows with flag bit 2 still hold NaN scores and need a 0.2.0 viewer. The README and `docs/formats.md` said "older than 0.3" and "before 0.3". SM01 and bit 2 ship in 0.2.0, so both now say 0.2.0. The README install lines now give the git URL as the working route today and say `pip install stonesoup-webgpu` works once 0.2.0 is on PyPI; the owner reverts that after verifying the exact PyPI install. CI has a new `package` job: `python -m build`, then the wheel and the sdist are each installed into their own fresh venv under `$RUNNER_TEMP` (outside the checkout), and `python -I` run from there checks `import stonesoup_webgpu`, `from stonesoup_webgpu import monitor, StoneSoupWebGPUStream`, that the module path is in site-packages, and that `importlib.metadata` reports pyproject's version. Run locally with the same script on Windows, both gave `import ok 0.2.0`. The package has no `__version__` attribute, so the installed metadata is the version source. `release.yml` is unchanged. Owner: with 0.2.0 tagged, the `pypi` job needs the trusted publisher (repo `MaxMil45/StoneSoup`, workflow `release.yml`, environment `pypi`).
- Task 12: `CONTRIBUTING.md` and `.github` templates (bug report, rendering issue, feature request, a config that turns blank issues off, and a pull request template) are new. The guide was followed from a fresh clone on Windows with Python 3.11 and Node 26 in a new `.venv`: `pip install -e ".[test]"` and `npm ci` worked, `pytest` gave 64 passed, `npm run build` passed, `npm test` gave 118 passed in 5 files and `npm run smoke` exited 0. Two gaps were found by doing it. `smoke.mjs` runs the first `python` on PATH unless `backend/.venv` exists, so outside an activated virtual environment it stops with "Producer exited", and the guide says to run it in the activated shell. A root `.venv/` showed up as untracked, so `.gitignore` now lists it. The example change (renaming a Samples label) was also run: the build passed, the dev server served the new label and `samples/turn.ssr` (3,518,004 bytes), and `tests/test_packets.py` passed. A rendering issue can use only a bundled sample, since the rendering form has a dropdown of the three samples plus time and track. The forms ask for a GPU description from `chrome://gpu` because the viewer shows no renderer name itself. Not tested here: GitHub's rendering of the issue forms, which only shows once the files are on the default branch.
- Task 13: the origin check already covered the three entry points (`monitor()` and `serve_frames` both go through `frame_server`), so the new work is the bind check, a Host check, `SECURITY.md` and `tests/test_access.py` (52 cases). A loopback bind is a literal address in 127.0.0.0/8 or `::1` (also `::ffff:` mapped 127/8; a `%scope` suffix is refused), or the name `localhost` when `getaddrinfo` returns only loopback addresses, so a hosts file that points `localhost` at a LAN address is refused. Everything else is refused, even a name that resolves to 127.0.0.1: `""`, `0.0.0.0`, `::`, `[::1]` (brackets), `127.1` and `0x7f.0.0.1` (not literal addresses to `ipaddress`). This is a compatibility change for `host=`, listed in the CHANGELOG, `docs/formats.md` and `docs/producers.md`. The Host check is beyond the task text: a page on a rebound DNS name makes a same-origin GET of `/metadata`, which sends no `Origin`, so the origin check alone let it read the metadata. (Browsers always send `Origin` on a WebSocket handshake, RFC 6455 section 4.1, so the socket was already covered.) After review the check requires exactly one `Host` header whose whole value is a loopback host (`localhost` with an optional single trailing dot, a 127.0.0.0/8 literal or `[::1]` in any spelling, such as `[0:0:0:0:0:0:0:1]`) with an optional port from 1 to 65535; a missing, repeated or malformed one (for example `[::1]suffix`) gets 403. `localhost` is resolved once and the server binds the validated numeric addresses, and `%scope` suffixes are refused. The 403 body names `Origin` or `Host`. `monitor()` is shown loopback-only by the missing `host` argument (a `TypeError`), the server's actual socket address in `frame_server`, and a spy that checks `monitor` passes no `host`. The `ValueError` for a bad bind is raised when `frame_server` is called, before anything listens. The pinned packet hashes are unchanged. Not done: the remote-forwarding guide (task 29), and the owner has to enable private vulnerability reporting on the repository for the advisory link in `SECURITY.md` to work.
- Task 14: both reproduced cases failed first. Residual (2, 0) with covariance diag(4, -4) gave NIS 1.0 in the encoded row, because `np.linalg.solve` has no positivity test. The east/north block [[0.11, 0.3], [0.3, 0.81818193]] (with the other axes unit variance) passed `_drawable`, whose float32 Cholesky in LAPACK accepts it, while `factor` in `frame.ts` got a second pivot of exactly 0 after `fround` at each step (the true value after rounding the inputs is 4.43e-8 under the root, so L22 = 2.1e-4). The contract is now one rule implemented identically in Python (`_cholesky`, `_factor_position`, `_nees_available`, `_innovation_score`) and TypeScript (`cholesky` and `nees` in `consistency.ts`, `factor` in `frame.ts`): run the same unpivoted scalar float64 Cholesky loop and reject unless every entry is finite and every pre-square-root pivot `d_k` satisfies `d_k > PIVOT_RATIO * max_i A_ii`, where `max_i A_ii` is the largest diagonal entry of the whole matrix (not of the current row). With `PIVOT_RATIO = 1e-12` (just above `n * eps * cond` for `n <= 6` and well-conditioned inputs, while leaving four orders of magnitude of margin for valid covariances up to `cond ~ 1e8` such as the east/north block at `4.4e-8`, and accepting well-conditioned scales from `1e-30` to `1e30` and ENU means at `1e6` m), spurious rounding pivots are rejected — including `[[2, 2], [2, 2 - 2e-16]]`, rank-one float32 position blocks, R1's two `1e6`-scaled 3×3 indefinite/singular cases (`7.8e-18` and `1.1e-16` of `max_i A_ii`), and the singular `k=4013` 6×6 state (`6.3e-17` of `max_i A_ii`), where Python and TypeScript now agree bit-for-bit that the position block is drawable while NEES is unavailable. A final review found that rescaling R1's third coordinate (`[[1000001, 1e6, 1e3], [1e6, 1e6, 0], [1e3, 0, 999999.9999]]`, determinant about -100, and the exactly singular version) left a spurious last pivot above the limit, so both implementations also require `A / max_i A_ii - PIVOT_RATIO * I` to factor with positive pivots before factoring `A` itself; both cases are in the shared fixtures. The decoder only needs finite float32 values and a valid position block, so Gaussian admission in `monitor()` follows that (raising `ValueError` otherwise), while a singular velocity block is drawn with NEES shown as a dash. Particle jitter in `_drawable` scales from the padded 6×6 matrix so a degenerate 4-D cloud stays drawable and NEES-valid. A non-finite residual is checked before solving (Gaussian `ValueError`, particle no score), an invalid innovation covariance raises `LinAlgError` for Gaussian and gives flag bit 2 (no score) for particle, and a particle mean is checked after float32 conversion (omitting the row if non-finite). Tolerances in `tests/fixtures/numeric_contract.json`, read by `tests/test_numeric_contract.py` and `frontend/numeric.test.ts`: factor 1e-9, NIS 1e-6 relative, chi-square 1e-8. The viewer's chi-square ceiling was raised from 6,144 to 65,535 DOF (`nisBound(dof)` matches the uint16 wire range to ~1e-10 in ~3 ms; `interval` keeps 6n). GOSPA: `monitor()` and `_gospa` refuse `gospa_order` outside `[1, 10]` with `ValueError` (Stone Soup users normally use `p = 1` or `2`). Assignment computes `(min(d, c) / c) ** p` in float64 and solves once with `linear_sum_assignment` (no tiered/Bellman-Ford refinement, so a 1,024×1,024 random scan at `p = 10` runs in ~13 ms). With `p <= 10`, a cost only underflows when `d < c * 1e-30`, so any mis-ordering among such pairs changes localisation by under `c * 1e-30` and cannot change missed or false counts (all such pairs lie inside the cut-off). Among assignments with equal total distance, ties can still change the localisation and missed and false counts. `gospa_cutoff` is limited to `1e30` (when scene metrics are on) and the encoder raises `ValueError` before packing if distance or localisation exceeds float32 max. The pinned packet hashes passed unchanged.
- Task 15: `_Encoder.encode` in `stonesoup_webgpu/monitor.py` had two timestamp bugs: 4-D state padding constructed a new `GaussianState` without `timestamp=state.timestamp`, and `_truth_rows` / `scene` scored every emitted row against truths at the scan stamp even when an update fell between scans (`state.timestamp < stamp`). Both are fixed without changing wire formats: 4-D padding preserves `state.timestamp`; `_truth_rows` matches only emitted tracks whose `state.timestamp == stamp` (exact updates and coasting predictions), leaving between-scan updates with NaN truth rows (no cross-time NEES) and releasing their sticky match; and the `SM01` trailer is emitted only when every emitted track in the scan is at `stamp` (withheld on scans containing a between-scan update so GOSPA stays on a common epoch without falsely counting active off-stamp tracks as missed, and leaving `self.owners` untouched until the next scored scan). The viewer already accepts frames with and without `SM01` (including per-side in `SSP1`), leaving gaps in the GOSPA plot and blanks in CSV. Backwards scan timestamps (`stamp < previous`) now raise `ValueError`. The README and `monitor()` docstring previously said updates were "drawn at their own update time"; they now describe the transmitted scan timestamp (elapsed seconds from the first scan), the between-scan policy (no extrapolation, NIS/ANIS scored, truth/GOSPA withheld) and the delayed-observation policy (`state.timestamp <= previous` skipped). The pinned packet hashes passed unchanged.
- Task 16: CI now has a separate `lint` job running `ruff check stonesoup_webgpu tests`, `ruff format --check stonesoup_webgpu`, `mypy stonesoup_webgpu` (with `check_untyped_defs = true`), `npm run lint` (ESLint flat config in `frontend/eslint.config.mjs`) and `tsc --noEmit`. `[project.optional-dependencies]` adds `pytest-cov>=5` to `test` and a `lint` extra (`ruff>=0.8`, `mypy>=1.13`), and `verify` reports coverage for both suites without thresholds: Python `stonesoup_webgpu` is 84% total (`__init__.py` 100%, `stream.py` 97%, `monitor.py` 94%, `demo.py` 60%), and frontend Vitest v8 coverage across the unit-tested modules is 98.71% statements / 97.92% branches / 99.72% lines. ESLint caught three unused imports (`row` in `frame.test.ts`, `nees` in `numeric.test.ts`, `slider` in `renderer.ts`) and `mypy` / `ruff` needed only minor type annotations and loop-binding fixes, with pinned packet hashes unchanged.
- Task 17: added a 5-cell `compat` matrix job to `.github/workflows/ci.yml`: Linux with Python 3.11 + `stonesoup==1.9`, Python 3.13 + `stonesoup==1.9`, Python 3.13 + `stonesoup>=1.9,<2` (together with `verify`'s Linux + Python 3.11 + latest Stone Soup, covering all four min/latest corners), plus representative `windows-latest` and `macos-latest` runs on Python 3.13 + latest Stone Soup. `pyproject.toml` documents the tested lower bounds (`requires-python >= 3.11`, `stonesoup >= 1.9`). The first `macos-latest` (Apple Silicon arm64) run caught a real platform difference: Apple Accelerate BLAS/LAPACK + ARM64 FMA rounds UKF/EKF linear-algebra operations differently in float32 LSBs than x86_64 OpenBLAS, so `test_linear_packet_hashes` produced a different SHA-256 on macOS arm64 while all 217 other tests (including `test_radar_values_after_100_ticks`) passed. Both pinned hashes remain unchanged and strictly enforced on Linux and Windows x86_64; `test_linear_packet_hashes` is skipped on macOS arm64, and a new `test_linear_values_and_determinism` checks the linear stream's values (ticks 100 and 383 / 19.15 s) and determinism across all platforms. Not covered by the matrix: Python 3.12, Python 3.14, min Python or min Stone Soup on Windows/macOS, and exact lower bounds of NumPy/SciPy/websockets.
- Task 18: froze all legacy wire and recording formats with no decoder or format changes. `docs/formats.md` now specifies exact byte offsets, hex test vectors, the 24-byte `TEST` + `u32(16)` + 16-zero length-ambiguity hazard (which decodes as truth with NEES `1.3174e25` on a 1-row bare SS01 frame) and the compatibility policy. Added `tests/fixtures/scene_metrics.ssr`, `tests/fixtures/no_score.ssr`, `tests/fixtures/legacy_vectors.json`, the test-only Python reader `tests/legacy_reader.py` (reusing `unpack_frame` for bare rows) and cross-language verification in `tests/test_legacy_vectors.py` and `frontend/frame.test.ts` covering all five golden recordings (`turn.ssr`, `radar.ssr`, `compare.ssr`, `scene_metrics.ssr`, `no_score.ssr`) and all hex vectors. Pinned packet hashes are unchanged.
- Task 19: added Hypothesis property tests (`tests/test_codec_properties.py`) for `StoneSoupWebGPUStream.plot_tracks` / `unpack_frame` round-trips and mutations (lengths, flags, DOFs, magic offsets) and fast-check property tests (`frontend/codec.property.test.ts`) for random buffers, container truncations (verifying legal legacy truncations like `SS01+truth+SM01 -> SS01+truth -> SS01`, paired `->` bare EKF, multi-frame `SSR1 ->` first-frame `SSR1`), and the bit-2 score invariant. Fixed `unpack` in `frontend/frame.ts` (and mirrored in `tests/legacy_reader.py`): flag bit 2 now strictly requires all three score fields to be `NaN`, and scored rows require all three to be finite. Pinned packet hashes are unchanged.
- Task 20: replaced `response.blob()` in `frontend/session.ts` with streaming byte-counted reads (`readBoundedResponse` in `frontend/recording.ts`) that accept exactly 32 MiB (`33,554,432` bytes), cancel on the first excess byte (for both declared `Content-Length` and chunked responses without a length), and respect `AbortSignal`. `SessionLoadGuard` aborts any in-flight download when a newer file, sample, Cancel click or Live click takes over so a stale download cannot replace a newer review, and decodes completely before mutating state so failed loads keep the previous review intact. `LiveDecodeTracker` in `frontend/connection.ts` surfaces skipped live frame counts and decode failure reasons in `#notice` and clears the notice visibly when a valid packet arrives. Tested in `frontend/recording.test.ts`; 1,600-frame and 64 KiB metadata limits and pinned packet hashes are unchanged.
- Task 21: moved connection startup, playback time advancement, HUD/status/perf/peaks updates, ended-track notices and inspector refresh out of `frontend/renderer.ts` into a renderer-independent `ViewerController` (`frontend/controller.ts`). `frontend/renderer.ts` now exports `createWebGPURenderer(): Promise<ViewerRenderer>`, and `frontend/main.ts` stays a small wiring file. No DOM ids, CSS classes or visuals changed; `frontend/controller.test.ts` exercises `ViewerController` with a stub renderer without WebGPU or DOM globals.
- Task 22: replaced `ViewerController`'s fixed 50 ms playback step with `stepIntervalMs` driven by consecutive frame timestamps and `state.speed` (`#speed` selector in `<footer>`, `0.25×` to `10×`). Repeated timestamps and loop resets (`next.seq <= cur.seq` or `delta <= 0`) fall back to `1000 / rate_hz` (or 50 ms); gaps over 60 s clamp to 60 s; pausing preserves the fractional accumulator (`acc`) while external cursor seeks reset it, preventing drift across pause and resume. `#motion` and `#plotKey` report elapsed trail/plot time and distinguish lost frames (`lostFramesBefore` sequence jumps) from missed detections (coasting bit 1). Fake-clock unit tests in `frontend/controller.test.ts` cover 20 Hz, 5 s ADS-B and irregular fixtures at 1× and 10× plus pause/resume and fallbacks.
- Task 23: added keyboard camera controls (`A`/`D` orbit, `W`/`S` pitch, `I`/`J`/`K`/`L` pan, `+`/`-` or `Q`/`E` zoom, `F` fit, `R` reset, `T` truth), a `?` shortcuts modal (`#shortcuts`), `:focus-visible` outlines, screen-reader plot text summaries (`frontend/a11y.ts` `summarizePlot` -> `#plotSummary`), non-colour cues (diamond peak markers in timeline and plot SVG, `⚠` prefix on metrics above bound), an Okabe-Ito colour-vision-safe palette toggle (`#palette`), and `prefers-color-scheme: light` / `prefers-reduced-motion` CSS rules. `frontend/smoke.mjs` now runs `axe-core` on both populated and empty views (0 serious/critical violations) alongside a keyboard pass.
- Task 24: added a top-down Canvas 2D renderer (`frontend/canvas2d.ts`, pure East/North marginal `ellipse2d` in `frontend/ellipse.ts`) sharing decoding, playback, inspector, plots and CSV through `ViewerController`. `frontend/dom.ts` supports `replaceCanvas()` + `onCanvasChange()` so live WebGPU device loss swaps onto a fresh `<canvas>` without losing `state.selected` or history (`ViewerController.setRenderer`). Forced `?renderer=2d`, missing adapter, rejected device, and live device loss (preserving selection) plus rotated-ellipse agreement (`xx=100, xy=60, yy=64`) are verified in `frontend/canvas2d.test.ts` and `frontend/smoke.mjs`. Added the browser support table to `README.md` with untested browser/OS combinations explicitly marked as untested.
- Task 25: replaced single-drag state in `frontend/camera.ts` with `PointerTracker` (`frontend/pointer.ts`, unit-tested in `frontend/pointer.test.ts`) handling one-finger orbit, two-finger pan, pinch zoom, tap to select and `pointercancel`/`lostpointercapture`. Collapsed `<aside id="inspector">` into a full-height slide-over drawer at `@media (max-width: 700px), (max-height: 500px)` with `#drawerBtn` (`aria-expanded`, `aria-controls="inspector"`), sticky `.drawer-head` with `#closeDrawer`, and focus management (opening focuses `#closeDrawer`; closing via button or `Escape` returns focus to `#drawerBtn`). Added 390×844 portrait and 844×390 landscape touch-emulated smoke checks in `frontend/smoke.mjs` opening `radar.ssr`, scrubbing, pinching/panning/tapping, selecting tracks and running `axe-core` with drawer closed and open in both orientations (0 serious/critical violations).
- Task 26: scoped the inspector's existing table lookup to `#meanState tbody` and added a sortable track table (`#trackTable`, pure sorting/formatting in `frontend/tracksTable.ts`, unit-tested in `frontend/tracksTable.test.ts`) with columns for ID, label, NIS, ANIS, NEES and alert state (`⚠ HIGH ANIS` / `◌ COASTING` / `○ NO SCORE` / `● NOMINAL`). Rows reconcile existing `<tr>` nodes keyed by track ID and restore focus to the focused `.track-select` button if DOM reordering moves it during live sorting; neither `#trackTable` nor `#trackTableBody` uses `aria-live`, so live ticks do not announce continuously. `axe-core` caught a WCAG 2.5.3 `label-content-name-mismatch` on row buttons whose `aria-label` ended in `(ID 1)` instead of containing standalone `1`; starting `aria-label` with `${row.id} — select track ${row.label}` resolved it with 0 violations across desktop and mobile views.
- Task 27: staged the Vite production output inside `stonesoup_webgpu/_viewer/` (gitignored) via `scripts/stage_viewer.py`, `MANIFEST.in`, `include-package-data = false` + `[tool.setuptools.package-data]` in `pyproject.toml`, and `stonesoup_webgpu.viewer_dir()` / `has_bundled_viewer()` in `stonesoup_webgpu/viewer.py`. Added `STONESOUP_BUNDLE_SAMPLES` support in `frontend/vite.config.mjs` (defaulting to all 3 samples for dev/Pages, and `0` in `scripts/stage_viewer.py`) and `__BUNDLED_SAMPLES__` filtering in `frontend/session.ts` (`frontend/samples.ts`), hiding `#samples` when no `.ssr` recordings are bundled so the wheel omits the 9,767,939 bytes of example recordings while the hosted viewer stays unchanged. Measured distribution sizes: `stonesoup_webgpu-0.2.0-py3-none-any.whl` is 65,832 bytes (64.3 KiB, containing 3 viewer files totaling 79,286 bytes uncompressed) and `stonesoup_webgpu-0.2.0.tar.gz` is 100,079 bytes (97.7 KiB). Verified locally and in CI `package` job that rebuilding a wheel from the sdist with Node stripped from `PATH` produces the same 65,832-byte wheel with viewer assets intact, and that unstaged Git/editable builds still succeed cleanly without `_viewer/`.
- Tasks 44-49: stacked PRs must merge bottom-up, each into `main`, after retargeting the next to `main`. Merging the top first (as for tasks 28-43) lands later commits on branches that were already merged, so they never reach `main` and a catch-up PR is needed.
- Task 47: a tracker's detector can't be iterated twice, so a single tracker's detector is wrapped in a pass-through tap while `monitor(..., detections=True)` runs. Some custom trackers may not expose `detector`, and then the option raises `TypeError`.
- Task 49: `examples/crossing.py` first claimed a 12 m closest approach at 10 s. The targets actually pass 10 m apart at 5 s, so the docstring and the gallery now compute the numbers from the scenario.
- Task 11b: the `pypi` environment's `v*` rule was a branch policy, which never matches a tag push, so the first `pypi` job was refused before it started. A `v*` tag policy was added and only that job re-run. The 0.2.0 page on PyPI shows the README as tagged: it still says the PyPI install works "once 0.2.0 is on PyPI" and two relative links under the title are dead. Both are fixed on `main` and reach PyPI with the next release.
- Task 11b: the lint job's citation check compared `CITATION.cff` to the latest tag, which made it impossible to cite the version being released. It now accepts the latest tag or the version in `pyproject.toml`.
- Task 50: a story is validated the same way in `normalize_story` (in the codec package, which has no Stone Soup dependency, so `monitor()` and `pack_recording()` share it) and `parseStory` (`frontend/story.ts`). `tests/fixtures/story_cases.json` holds the cases both test files run. A story with no valid title is dropped as a whole, a bad question becomes empty, and a bad or out-of-order caption is dropped, so a typo costs one caption and not the recording. The TypeScript `packRecording` gained no `story` argument: `smoke.mjs` transpiles `producer/codec.ts` on its own, so it cannot import the validator. A TypeScript producer puts `story` in the metadata itself and the viewer validates it. A caption seeks to the first frame at or after its time (found by binary search), and the current caption, previous/next and the strip marks all use those frame indices, so they cannot disagree. Scenario scripts for tasks 51 to 56 pass the story as `pack_recording(packets, metadata, story={...})` or put `normalize_story(story)` in the metadata dict they write, as `examples/adsb_live.py` does for `origin`, and take caption times from the recording's frame times. Caption marks sit on the existing lifetime strip (no new lane), and the `[` and `]` keys were added to the shortcuts list. The plain-English readouts are `stateWords` and `neesWords` in `consistency.ts`, shown in a new `#plain` line. Coasting wins over an alert as in the state line, and an unscored row has no words. The bundle grew from 30,003 to 31,172 gzip bytes of JavaScript (baseline unchanged, within the 10% allowance) and CSS from 3,148 to 3,352.
- Task 51: the schema is in `docs/formats.md` ("Local access and metadata"), the validators are `normalize_overlays(overlays, origin)` in `codec/stonesoup_webgpu_codec/__init__.py` and `parseOverlays(raw, origin)` in `frontend/overlays.ts`, run against `tests/fixtures/overlay_cases.json`. `pack_recording(packets, metadata, overlays=)` validates lat/lon points against `metadata["origin"]`, so pass `origin` in the same metadata dict; `monitor()` validates against its `origin=`. Both keep the points as given (lat/lon stay lat/lon), and `overlayLines` projects them with `ground.ts`'s `enu`. A `kind` and exactly one of `points` / `points_enu_m` with at least 2 points are required, ENU magnitude is capped at 1e7 m, and a name is optional. Caps: the first 32 valid entries, and an entry that would pass 4,096 points in total is skipped (later, smaller ones can still fit). For task 54 use `points_enu_m` with `kind: "road"`; for task 55 use `points` with `kind: "runway"` and the airport `origin`; for task 56 `kind: "coast"` (all points count towards the 4,096, so simplify a real coastline first).
- Task 51: a name is drawn at the line's first point, so put a runway's name on its first threshold and make sure that point is on screen. The scale bar is in the legend (`#scale`) and is computed at the camera target: pixels per metre is `focal / range` in the 3D view and `min(w, h) / (1.15 * range)` in Canvas 2D. In WebGPU a line wider than 2 px (runways) is drawn as two parallel lines 0.16 of a grid step apart because the line pass has a fixed 1 px width. WebGPU overlay lines are rebuilt with the grid, so a zoom that changes the grid step re-projects them. Boundaries are solid, not dashed. The smoke pixel check compares a recording with and without overlays instead of looking for a colour, because the page follows the OS light/dark setting. Bundle: JS 32,058 B and CSS 3,370 B gzip against limits 33,003 and 3,462, so about 0.9 kB of JS and 90 B of CSS are left. The smoke test's mobile tap-to-select step (`extent` unchanged after the tap) failed once in about five runs on this machine and passed on rerun; it does not load overlays.
- Task 52: `examples/manoeuvre.py` (seed 11, 180 scans at 0.5 s, 207,885 bytes) has three targets at 100 m/s turning left at 3 degrees per second from 30 s to 60 s. B is not an IMM or a constant-turn filter: `monitor()` accepts only `GaussianState` and `ParticleState` tracks of 4 or 6 dimensions, so a turn-rate state (5 or 7 dimensions) and Stone Soup's `GaussianMixture` cannot be sent, and a known turn rate would give B the answer. B is the same EKF with acceleration noise 25 instead of 0.05, which also leaves its NEES below the lower bound on straight legs. Numbers over 30 s to 60 s: A has 132 alerting track-scans and B 20; mean NEES 1873 for A and 4.9 for B; the mean NEES is inside its 95% interval in 2 of 58 scored scans for A and 58 of 61 for B. A first alerts at 33.5 s (1 of 3 tracks, NEES 1167 against an upper bound of 10.5), where B has none and 8.9, but A's NEES leaves its bounds at 30.5 s, three seconds before its first alert. B is not silent in the turn (it alerts on 20 track-scans, for example at 36.5 s) and A raises one alert at 21.5 s to 22 s before the turn, while the tracks are still starting up. At 42.5 s none of A's tracks match a truth (it has lost or restarted them), and its last alert is 20.5 s after the turn ends (80.5 s), so the recovery caption says "last alert", not "recovered". Story numbers are computed by `analysis()` in the script from the decoded frames, and `tests/test_manoeuvre.py` checks the A-versus-B claim and the story. The byte-for-byte check runs on Windows only: on the first push Linux and macOS regenerated different bytes from frame 100 (about 50 s), where A has lost its tracks, because LAPACK rounding differs and that changes which detections A uses. Elsewhere the test checks the layout, the metadata and the claim. The raw sample baseline in `budget.json` is now 10,013,189 bytes.
- Task 53: `examples/latency.py` (seed 21, 240 scans about 0.5 s apart, 279,416 bytes): three targets fly straight at 30 m/s for 30 s, speed up to 200 m/s over 30 s while turning left at 1 degree per second, slow down to 30 m/s while turning back, and fly straight for 30 s. Both trackers are one EKF (acceleration noise 6, 3 m detection noise) on the same detections. A stamps each scan with its arrival time. B is a small wrapper (`MeasurementTime`) that updates at the measurement time kept in each detection's metadata and then predicts its tracks to the arrival time, because the monitor scores truth and SM01 only for states stamped at the scan time. Truth and both trackers are compared at the arrival time. **A constant 200 ms delay alone does not make A alert**: A tracks the true path shifted by 0.2 s, which is as predictable as the true path, so with `packets(jitter=0.0)` A's and B's mean NIS in the manoeuvres are both 3.15 and neither alerts. Only the comparison with truth shows it (mean position error 24.5 m against 13.1 m, mean NEES 63 against 13). The scenario therefore adds up to 100 ms of uniform jitter to each scan's delay (200 ms plus or minus 100 ms, one value per scan), which A reads as real motion: a timing error d is a position error of v times d, so it grows with speed. The roadmap text says exactly 200 ms. This deviation is stated in the docstring, the gallery and the CHANGELOG. Numbers: over the whole recording A has 107 alerting track-scans and B 0 (all in the 30 s to 90 s manoeuvres; none on the straight legs); manoeuvre mean NIS 3.89 for A and 3.15 for B (B is stressed by the speed-up too, but stays under its alert threshold); mean position error 24.4 m and 13.0 m, mean NEES 61 and 13, worst scan-mean error 56 m for A (under 1% of the 9 km picture). On the straight legs (after a 10 s start-up) A's mean position error is 6.1 m and B's 2.8 m, 3.3 m apart, inside the 6 m the delay moves a target at 30 m/s, and the test checks that. A first alerts at 46.0 s with 1 of 3 tracks, at 121 m/s. A's alerts need speed: in two sweeps of settings (48 in all), speeds of 150 m/s or less gave A 0 to 14 alerts, and a lower process noise (2) made B alert as much as A in the manoeuvres. Tuning is why the speed is 200 m/s and the process noise 6. The byte-for-byte check runs on Windows only and other platforms check the layout, the metadata and the claim (the test for the claim with no jitter runs everywhere). The raw sample baseline in `budget.json` is now 10,292,605 bytes.
- Task 54: `examples/dropout.py` (seed 31, 112 scans 0.5 s apart, 79,133 bytes): two vehicles at 15 m/s on one road (the second 8 s behind), GNSS-like detections with 4 m noise per axis, a 225 m tunnel (exactly 15 s with no detection, an empty scan each time) in which the road runs 75 m straight, turns left through 90 degrees (radius 60 m) and runs straight again. The road is three overlays: `road` before the tunnel, `line` ("Tunnel: no signal") for the tunnel, `road` after it, all `points_enu_m`. Both trackers are one EKF (constant velocity, acceleration noise 8, GNN, Mahalanobis gate 15) and differ only in the deleter: A `UpdateTimeDeleter(3 s)`, B `UpdateTimeDeleter(30 s)`. `monitor()` only shows a coasting track when called with `coast=True` (the coast flag is bit 1, value 2; bit 0 is the ANIS alert), which `_frames` leaves off by default, so `packets()` passes it. A deletes at 23.5 s (the first scan more than 3 s after the last detection at 20.0 s) and starts T-03 at 36.0 s after 3 detections (T-04 at 44.0 s for the second vehicle), so SM01 counts 2 ID switches for A and 0 for B. B's position uncertainty (one standard deviation) for the first vehicle grows on all 29 scans of the gap from 4.1 m to 102 m and is 4.0 m again on the first scan with a detection. The turn leaves the vehicle 106 m (138 m for the second vehicle) from B's straight-line prediction at the end of the gap, and the truth is inside B's 95% ellipse on every scan (worst Mahalanobis squared 3.0 against 5.99). The truth gate is 200 m, not 100 m, because with 100 m B's track loses its truth match in the last seconds of the gap. The test checks that covariance growth, containment, the ID switches and each story number. The byte-for-byte check runs on Windows only. The raw sample baseline in `budget.json` is now 10,371,738 bytes.
- Task 55: `examples/approach.py` rebuilds `examples/approach.ssr` (672,931 bytes, 50 frames) from `examples/data/approach_capture.json` (the only network code, `--capture`, is a function the tests never call, and a test replaces `adsb_live.urlopen` with a failure while it rebuilds). The capture is 50 real adsb.lol polls of `/v2/point/51.47/-0.4543/30` at LHR from 13:11:07 UTC on 2026-12-19 (a Saturday, wind from the west: arrivals fly heading 270 onto 27L and 27R), 4 min 35 s from first to last poll, 71 distinct callsigns, trimmed to the 13 fields `scans()` reads, with ground aircraft dropped and the ODbL note inside the file. It was recorded twice, not once: the first attempt got HTTP 429 at poll 19 at the default 5 s interval and the old `--record` discarded everything, so nothing from it was kept. The second run got two more 429s. `feed()` retries after 10 s and answers a failed poll with an empty stand-in, so the capture keeps only real responses: the polls are 5 s apart except for two 20 s gaps (before frames 10 and 31), which the trackers predict across. Those gaps are real data, and the first scan after each is the clearest NIS jump in the recording (A has 13 and 16 alerting tracks of 49 against B's 1 and 4, mean NIS 17.2 and 22.7 against 1.3 and 2.2). `adsb_live.scans` gained a `process_noise` argument (default unchanged) and `Polled` in `approach.py` wraps it as the `update_tracker` interface `monitor()`'s comparison needs. A test checks that A's rows equal `adsb_live`'s own single-tracker rows on the same polls.
- Task 55: **B does change NIS and alerts in the turns, but it is not turn-specific.** A is q = (1, 1, 0.2) and B (25, 25, 0.2); q = 25 allows about 11 m/s of velocity drift over a poll against A's 2.2, for a 3 degree-per-second turn at 72 m/s that needs about 19 m/s. Below 6,000 ft, over the 155 track-scans (23 aircraft) where the heading of A's velocity changes at 1 degree per second or more (the first two scans of a track and the first scan after a gap left out), A alerts on 125 (mean NIS 47.3) and B on 49 (5.0). Of the 16 track-scans (6 aircraft) whose turn ends within 20 degrees of 270, A alerts on 10 (NIS 18.3) and B on 6 (4.3): a small sample, and the alert count falls much less than the NIS because ANIS is a window. The same filter also helps in straight flight (793 track-scans): mean NIS 2.9 for A against 1.4 for B, alerts 214 against 43, and B's position uncertainty 1.2 times A's. So the story says B is looser everywhere and a looser filter hides errors, and does not claim a turn detector. A alerts on 27% of straight track-scans too (not investigated further; the ANIS window carrying an earlier turn or startup and the 12 m altitude noise are the likely causes). The horizontal-only q was chosen over raising all three axes: in a first pass on this capture, (16, 16, 1) cut the turn alerts about as far as (25, 25, 0.2) but also pushed the straight-flight mean NIS to about 0.8. Horizontal q from 4 to 40 with vertical q from 0.2 to 3 were tried, and 25 follows the physical argument above, not a search for the best number.
- Task 55: the runways are `kind: "runway"` overlays with two `[lat, lon]` points each, from OurAirports `runways.csv` (public domain, retrieved 2026-12-19, EGLL): 27L/09R (51.464957, -0.434048) to (51.46478, -0.486808) and 27R/09L (51.477681, -0.433227) to (51.47749, -0.489439), the 27 end first so the name is drawn at the end the traffic arrives over. Against the origin (the airport reference point, 51.47, -0.4543) they are 3,666 m (27L) and 3,905 m (27R) long, within 1 degree of east-west and about 1.4 km apart, and a test checks that every aircraft in the capture that is below 350 ft and faster than 90 kn and lies between a runway's ends is within 20 m of a centreline (the offsets seen are at most 6 m). Only 2 runways, so the 4,096-point and 32-entry caps are not an issue. The attribution is the existing metadata field "Data: adsb.lol (ODbL)" and `origin` is `{lat, lon, name: "LHR"}`. Frame times are the polls' own, so playback follows the 20 s gaps. The raw sample baseline in `budget.json` is now 11,044,669 bytes. The byte-for-byte check runs on Windows only, as for the other scenarios.
- Task 56: `examples/harbour.py` rebuilds `examples/harbour.ssr` (1,537,507 bytes, 40 frames, 30 s apart) from `examples/data/harbour_ais.csv` (1,529 reports, 193 ships, 112 KB) and `examples/data/harbour_coast.json` (25 `coast` lines, 1,298 points, 30 KB), cut by `scripts/make_ais.py` from NOAA/BOEM MarineCadastre `AIS_2024_09_11.zip` (363 MB zipped, 992 MB unzipped, downloaded in about 1 minute; the 2024 daily files are about 300 to 600 MB and the 2025 directory did not exist). The window is the Upper Bay of New York and New Jersey (40.60 to 40.72 N, 74.12 to 73.98 W), 14:15 to 14:35 UTC (10:15 local) on Wednesday 11 September 2024, chosen after counting reports per hour in four harbours (New York/New Jersey, Los Angeles/Long Beach, Seattle, Houston): New York had the most ships under way (about 80 in 20 minutes) with a box small enough for 2 MiB. The public file is already thinned to about one report a minute: the median gap between a ship's reports is 88 s (the longest 15 min), so a 30 s scan leaves 74% of track-scans (4,312 of 5,841) coasting, the same ones for both trackers, and the sample is mostly about gaps. A ship's MMSI names its track, so there is no data association. Both trackers are one constant-velocity Kalman filter with 2 m position noise (the spread of 42 stopped ships' positions has a median of 1.3 m and a 90th percentile of 4.2 m), a prior velocity from the broadcast speed and course, and deletion after 5 minutes (10 minutes made coasting tracks of departed ships draw circles several km across). They differ only in q: A 0.01 (0.8 m/s of velocity change over a 60 s gap, as for an aircraft) and B 0.2 (3.5 m/s). B's q is the one where the mean NIS of the ships that changed speed or course came near its 2 degrees of freedom; 0.1 left it at 3.9 and 0.3 at 1.3. The groups come from the speed and course each ship broadcast in two consecutive reports (stopped, steady, or changed by 2 knots or 15 degrees), which describes what the ship did without being truth. Changed speed or course (485 track-scans, 82 ships): A alerts on 281 and B on 47, mean NIS 37.2 and 2.0. Stopped or got under way (59): A 41, B 7. Stopped ships (690): A 59, B 3. Steady (151): mean NIS 9.9 for A and 0.51 for B, with 4.2 times the position uncertainty, so B is looser everywhere. The ANIS alert counts on stopped ships are an artefact of the alert window and the first updates. A new track's first update has NIS near 0 (the prior is 1 km wide) and is left out of every group. Natural Earth's 10 m coastline put berthed ships on land (it has a vertex every few kilometres here), so the shoreline is the US Census TIGER/Line AREAWATER polygons of eight counties (public domain): water polygons are cut at county lines, so an edge two polygons share is dropped and the rest joined, simplified to 8 m, and the 25 longest lines kept (the 32-entry and 4,096-point caps are not close). 87% of the 108 ships that never moved lie within 100 m of a drawn line and 2 of 381 reports at 5 knots or more are within 10 m of one. The metadata is 44 KB of the 64 KB limit. NYPD 318's 3.5 minute silence gives A NIS 84 and B 9.5, and the largest stop is URBAN JOURNEY (15.7 to 0.0 knots in 66 s): A NIS 145 with its alert on, B 7.5 (still over the 5.99 limit) with its alert off. The raw sample baseline in `budget.json` is now 12,582,176 bytes. The byte-for-byte check runs on Windows only. The download was deleted after the cut.
