# Contributing

This page takes a fresh checkout through setup, the standard checks and a first change. The commands were run from a fresh clone on Windows with Python 3.11 before they were written down.

## Setup

You need Python 3.11 or newer, Node 24 or newer, git and Chrome (the smoke test drives an installed Chrome). Clone the repository, then install both halves from its root.

macOS or Linux:

```sh
git clone https://github.com/MaxMil45/StoneSoup.git
cd StoneSoup
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[test]"
(cd frontend && npm ci)
```

Windows (PowerShell):

```powershell
git clone https://github.com/MaxMil45/StoneSoup.git
cd StoneSoup
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[test]"
cd frontend; npm ci; cd ..
```

`pip install -e ".[test]"` installs Stone Soup, SciPy, websockets, NumPy and pytest, so the first install takes a few minutes. The `start` scripts ([Running the demos](docs/demos.md)) create their own `backend/.venv`, which you don't need for development.

Editable and Git installs do not require Node unless you work on `frontend/` or want the bundled static viewer assets staged locally. To build and stage the viewer into `stonesoup_webgpu/_viewer/` (gitignored, and included automatically in distribution builds via `python -m build`), run `python scripts/stage_viewer.py`. That builds with `STONESOUP_BUNDLE_SAMPLES=0` so the 12.0 MiB of example `.ssr` files stay out of the wheel; pass `--samples=all` if you want to test bundling samples locally, or `--clean` to remove the staged directory.

## Standard checks

Run all four before you open a pull request. CI runs the same ones.

| Where | Command | What it covers |
|---|---|---|
| repository root | `pytest` | the producer, the monitor, the wire formats and the pinned packet hashes (`-n auto` runs them on every core, as CI does, and `--cov=stonesoup_webgpu` reports coverage) |
| repository root | `ruff check stonesoup_webgpu tests`, `ruff format --check stonesoup_webgpu`, `mypy stonesoup_webgpu` | Python lint, formatting and static type checks (after `pip install -e ".[test,lint]"`) |
| `frontend` | `npm run lint` | ESLint on top of strict TypeScript |
| `frontend` | `npm run build` | `tsc --noEmit`, then the production bundle |
| `frontend` | `npm test` | frame decoding, sessions, consistency maths, history and the bundled samples (`npm run test:coverage` reports coverage) |
| `frontend` | `npm run smoke` | builds, starts a producer and a static server, then drives Chrome through playback, the inspector, CSV export and rendering failures |

`npm run smoke` starts the producer with `backend/.venv/Scripts/python.exe` or `backend/.venv/bin/python` if either exists (the `start` scripts create them), and otherwise with the first `python` on your PATH. Without `backend/.venv`, run it in the shell where your virtual environment is active, or it stops with "Producer exited". It needs port 8765 free (stop any running demo) and an installed Chrome. It writes `frontend/smoke.png`, which git ignores. On a machine with no GPU, set `CI=1` first so that it uses SwiftShader (`CI=1 npm run smoke`, or `$env:CI=1` in PowerShell).

## Branches and pull requests

- Branch from up-to-date `main`, one branch and one pull request per change, with a short kebab-case branch name.
- Write commit messages as plain imperative sentences, such as `Fix the NIS bound for mixed DOF`.
- Stay inside the change. If you find something else, open an issue. [docs/roadmap.md](docs/roadmap.md) lists what is not planned, and why.
- Keep the README short, and it and `docs/` accurate and precise. When behaviour changes, change the sentence that describes it, and add a line to `[Unreleased]` in `CHANGELOG.md`. Links in the README must be absolute GitHub URLs, because PyPI renders the README and relative links are dead there.
- Fill in the pull request template with the checks you ran.

## Packet invariants

The four wire and recording formats (SS01, SSP1, SSR1 and SSR2, described in [docs/formats.md](docs/formats.md)) and the two pinned SHA-256 hashes in `test_linear_packet_hashes` in `tests/test_packets.py` are fixed. Don't change a format, and don't edit a hash to make a test pass, unless the change is about the format itself and the issue says so. If a hash moves when you didn't mean to touch the packets, something upstream of the encoder changed, such as the order of random draws. Find out why instead of repinning. The radar stream is pinned by value rather than by hash, to 5 cm, because trig and LAPACK round differently across platforms.

## A first change

This change touches the viewer only, and needs no new test.

1. Create a branch: `git checkout -b rename-turn-sample`.
2. In `frontend/index.html`, change the label of `<option value="turn.ssr">` from `Linear · unmodelled turn` to `Linear · turn at 15 s`.
3. Run `npm run build` in `frontend`. It should end with `built in` and no TypeScript errors, which also confirms that the edit is still valid HTML for the bundler.
4. Run `npm run dev -- --host 127.0.0.1` in `frontend`, open the address it prints in Chrome or Edge, and check that **Samples** lists the new label and opens the recording.
5. Run `pytest` from the root. It should pass without touching `tests/test_packets.py`, which confirms that the packet hashes are unchanged.
6. Run the rest of the standard checks, commit with `git commit -am "Rename the turn sample"` and open a pull request against `main`.

If you only wanted to follow the steps, restore the edited file and delete the branch, running these one at a time (Windows PowerShell 5.1 does not accept `&&`):

```sh
git checkout -- frontend/index.html
git checkout main
git branch -D rename-turn-sample
```

If you submit this as a real change, also update the sample's name in `docs/samples.md` and in `.github/ISSUE_TEMPLATE/rendering_issue.yml`.

## Reporting a problem

Use the issue forms on GitHub. A rendering problem can be reported with only a bundled sample: say which sample and at what time, and paste the hosted-viewer link. Leave out anything sensitive. Recordings you made from real data can contain labels, locations (the `origin` field) and scenario names, so don't attach one unless you have checked it. Replace labels with track numbers, and reproduce with a bundled sample or `examples/producer.py` when you can.
