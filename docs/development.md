# How the project is checked and released

For setup and a first change see [CONTRIBUTING.md](https://github.com/MaxMil45/StoneSoup/blob/main/CONTRIBUTING.md).

## CI

On pull requests and pushes to `main`, GitHub Actions runs a `lint` job (`ruff check`, `ruff format --check`, `mypy stonesoup_webgpu`, `npm run lint` with ESLint, and `tsc --noEmit`) alongside a `verify` job that builds the viewer with Node 24, runs the frontend unit tests with coverage (`npm run test:coverage` in frontend: frame decoding, SSR sessions, chi-square and NEES maths, history and CSV, and the bundled sample recordings) and runs `pytest -n auto --cov=stonesoup_webgpu` on Python 3.11 (`pip install -e ".[test]"`). A `compat` matrix also runs `pytest` on minimum and latest supported Python (3.11 and 3.13) and Stone Soup (`1.9` and latest `<2`) on Linux, plus representative Windows and macOS runs. The tests cover both default linear packet hashes, radar values after 100 ticks (to 5 cm, since trig and LAPACK round differently across platforms), radar determinism and layout, browser origins, metadata, the live shared clock, ADS-B and two-tracker streams, and the tracker monitor's encoding (padding, coasting, labels, truth association, row limit and handle errors). A separate `smoke` job runs `npm run smoke` in the runner's Chrome, using SwiftShader's Vulkan backend for WebGPU because the runner has no GPU, and uploads the screenshot.

Pushes to `main` deploy the viewer to [GitHub Pages](https://maxmil45.github.io/StoneSoup/). To release, set `version` in pyproject.toml, then push a matching tag such as `v0.1.0`. The release workflow refuses a tag that doesn't match the version, builds the wheel and sdist, checks that the wheel imports in a clean venv, and attaches both files to a GitHub release. For a release with a DOI follow the [archive checklist](archival.md).

## Verify

For the Canvas 2D regression test, run `npx playwright-core install --only-shell chromium`, `npm run build` and `npm run visual` in frontend. The comparison isolates the radar canvas at frame 383. Review the PNGs in `visual-results/` before regenerating the baseline with `npm run visual -- --update`.

Run `npm run budget` in frontend after the hosted build. CI allows 10% growth over each reviewed `budget.json` baseline for gzip JS, gzip CSS and raw sample bytes. It reports the median of nine radar recording decodes after two warmups. Throughput is informational because runner speeds vary.

Stop the demo so port 8765 is free, then from frontend run `npm run smoke`. It type-checks and builds the viewer, starts temporary servers and drives an installed Chrome with SwiftShader through playback, alert navigation, the inspector, NEES display, CSV download, the introduction, hidden canvas recovery and visible rendering failures. It writes a local screenshot to frontend/smoke.png, excluded from version control.
