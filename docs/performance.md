# Performance and results

Scaling, benchmark and radar results. Setup instructions are in [Running the demos](https://github.com/MaxMil45/StoneSoup/blob/main/docs/demos.md).

## Scaling

Run `python backend/stream.py --tracks 400` with the backend environment active, `.\start.ps1 -Tracks 400` or `./start.sh linear 400`. Both scenarios support 1 through 1,024 tracks. The default 25 retains its original random sequence and in-memory warm-up. Other counts use independent seeded streams per ID and up to 12 worker processes. T-01 still turns at 15 s.

Playback waits for all 800 ticks. Check the console or GET /metadata for `status` (computing or ready), `completed_tracks` and `track_count`. The producer verifies the size and SHA-256 digest of `backend/.cache/<scenario>-<tracks>-42-<source>.bin` before reuse, where `<source>` hashes stream.py so editing the simulation recomputes. Delete the cache folder to recompute after upgrading Stone Soup or numpy. A 1,024-track loop uses about 219 MiB on disk and in memory. On a Windows machine with 20 logical CPUs the first linear run took 71.4 s for 400 tracks and 175.6 s for 1,024.

The viewer draws every track and labels the selection. Each live or detached review window holds up to 1,600 frames or an estimated 128 MiB including decoded objects (at 1,024 tracks, 113 single frames or 56 paired frames). Two windows can coexist. Actual browser heap usage varies. Recordings retain the 32 MiB limit, which a recording of single 1,024-track frames reaches after 255 frames (131,092 bytes each), so such a window is never a full 1,600 frames. The review budget applies to the live and detached windows, not to a file you open: 255 such frames used about 150 MB of heap in Chrome. A live window at the budget stays far below the file limit (113 frames are 14.8 MB), so Save session on it always produces a file the viewer opens. Save session reports an oversized capture before allocating the download.

## Radar comparison results

Run `python scripts/check_radar.py` after installing the test dependencies. The script reads `examples/radar.ssr` (SHA-256 `265faf3e8db3c7fd60df8ae5eb09506a0e32626aa86b5b47176039066ee08fa8`), prints runtime versions and checks each rounded cell. Verified on Python 3.13.5, Stone Soup 1.9.1, NumPy 2.5.5 and SciPy 1.18.1. Windows are half-open at 0, 5, 15 and 40 seconds. The inspector includes T-01, whose manoeuvre violates the nominal model. Separate calibration uses 20,000 independent Gaussian residuals per dimension with seed 42 and a fixed 0.008 coverage tolerance. Neither consecutive radar states nor overlapping innovation windows count as independent trials.

Seed 42 produced these results for the 24 non-turning tracks from the transmitted float32 values over all 800 ticks. The ANEES columns give the fraction of ticks above the two-sided 95% upper limit for 24 tracks, 7.463. A consistent filter exceeds it about 2.5% of the time.

| Filter | NEES, 0–5 s | NEES, 5–15 s | NEES, all | ANEES above limit, 0–5 s | ANEES above limit, all | NIS | Position error, 0–5 s |
|---|---:|---:|---:|---:|---:|---:|---:|
| EKF | 24.05 | 8.32 | 8.83 | 100% | 25.8% | 3.043 | 86.9 m |
| UKF | 6.80 | 5.63 | 5.93 | 27.0% | 3.4% | 3.008 | 75.1 m |

The EKF linearises the range-bearing model at a prior that can be hundreds of metres wrong. It becomes overconfident during convergence and remains slightly overconfident afterwards. The UKF stays close to the 6-DOF expectation. NIS barely separates the two, which shows why state consistency needs truth. In the inspector, the all-track ANEES at 1 s is 55.1 for the EKF and 9.1 for the UKF against [4.72, 7.43]. After 15 s T-01's turn dominates both filters' all-track ANEES.

## Benchmark

From frontend run `npm run benchmark` with Chrome installed. The script requests a high-performance adapter, reports the actual adapter, and writes [benchmark-results.json](https://github.com/MaxMil45/StoneSoup/blob/main/frontend/benchmark-results.json). It renders 25, 100, 400 and 1,024 synthetic instances at 1280 × 720 using the production Gaussian shader. The CPU computes the Cholesky factor before timing, as the viewer does when decoding a frame. Each case uses ten warmups and 100 timed submissions. Wall time covers state upload, encoding, offscreen draw and queue completion. It excludes the grid, browser presentation, HUD, simulation and socket. The results give `median_ms` and `p95_ms` for the sorted blend and `oit_median_ms` and `oit_p95_ms` for the order-independent path (accumulation and revealage pass plus composite). On the Intel gen-12lp run in the file, 1,024 instances took 6.5 ms (OIT) against 6.1 ms (sorted) at the median, about 7% more; at 25 to 400 instances the two stayed within about 1 ms. These timings measure neither isolated GPU execution nor end-to-end FPS.

## Producer cost

`monitor()` encodes each scan in the tracker's thread. Median time per scan with 3D states and a NIS for every track, no truth (Python 3.13, Windows 11 desktop, 2026-12-24): 10 ms for 100 tracks, 32 ms for 400 and 77 ms for 1,024. At 20 scans per second there are 50 ms for the tracker and the encoder together, so past a few hundred tracks lower `rate_hz` or use `record()`, which has no pacing.
