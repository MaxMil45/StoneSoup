# Monitoring a Stone Soup tracker

Everything `monitor()` does with your tracker: installing, scores, truth, comparing two trackers, remote machines and Jupyter. The short version is in the [README](https://github.com/MaxMil45/StoneSoup/blob/main/README.md#use-it-on-your-own-tracker).

## Monitor your own Stone Soup tracker

Install with Python 3.11 or newer:

```bash
pip install stonesoup-webgpu
```

For unreleased changes, install the current `main` with `pip install git+https://github.com/MaxMil45/StoneSoup`.

With a staged or installed viewer, open the printed loopback URL for the demo or monitor. Run `stonesoup-webgpu view FILE.ssr` to open a recording offline. It serves a snapshot on a temporary loopback port until Ctrl+C. Use `--no-browser` to print the URL only or `--port 9000` to choose a port. The file viewer makes no live connection. Unstaged monitors retain the hosted viewer link.

For a remote producer with bundled assets on port 8765, run `ssh -N -L 127.0.0.1:9876:127.0.0.1:8765 user@server` on the laptop and open `http://127.0.0.1:9876/`. Leave SSH running. The viewer uses that same forwarded port for WebSocket frames and HTTP metadata. Keep both ends on loopback. The production CSP restricts scripts to the viewer origin and permits HTTP(S) recordings and WS(S) producers subject to browser origin and mixed-content rules.

Install the hosted viewer from the browser menu where supported. Once the service worker has installed, reopen the project root offline and use **Open** for a local recording. Only the application shell is precached. Samples and shared links require a connection. Close all viewer tabs to activate a waiting update. The bundled Python server does not install a worker.

Published wheels and source distributions (`sdist`) bundle the built static viewer assets (`index.html`, JS and CSS, about 45 KiB compressed inside the wheel) under `stonesoup_webgpu._viewer` (`stonesoup_webgpu.viewer_dir()`), so rebuilding from an sdist needs no Node. To keep the wheel small, the 12.0 MiB of example `.ssr` recordings are omitted from the bundled wheel and its **Samples** menu is hidden accordingly; the hosted viewer at https://maxmil45.github.io/StoneSoup/ keeps all the samples. From a Git checkout or editable install (`pip install -e .`), run `python scripts/stage_viewer.py` (requires Node 24+) if you want to populate `stonesoup_webgpu/_viewer` locally.

Pass an existing Stone Soup tracker (anything yielding `(time, tracks)`, such as `MultiTargetTracker`) to the monitor, then open the [hosted viewer](https://maxmil45.github.io/StoneSoup/) or a local one:

```python
from stonesoup_webgpu import monitor

tracker = MultiTargetTracker(initiator=..., deleter=..., detector=...,
                             data_associator=..., updater=...)
monitor(tracker, name="My tracker")  # streams ws://127.0.0.1:8765
```

If the run is already over, pass its tracks instead: one `Track`, or a set or list of them such as `tracker.tracks`. `record()` and `score()` take them too. Collect the tracks yourself if some were deleted on the way, because `tracker.tracks` has only those that are left.

```python
monitor(track, truths=truth)  # one Track and its GroundTruthPath
```

For a complete runnable example with clutter, GNN association, initiation and deletion, run `python examples/stonesoup_tracker.py` from the repository.

- **Feed:** the tracker runs in a worker thread. All viewers share one live feed, paced at `rate_hz` (default 20), and frame time follows the tracker's timestamps.
- **NIS:** NIS needs an update from a single detection with a measurement prediction, such as nearest-neighbour or GNN association gives. It is computed from the innovation and its predicted covariance, using Stone Soup's angle arithmetic and an unpivoted float64 Cholesky factor of that covariance. A residual or covariance that is not finite, a covariance that is not symmetric, or one that is singular to working precision (any pre-square-root Cholesky pivot at or below `1e-12` of the matrix's largest diagonal entry) has no valid score, so the track is drawn without one (with a warning for a Gaussian track). The viewer draws a Gaussian track whose state is finite as float32 and whose east, north and up position covariance passes the same Cholesky test, so `monitor()` leaves any other state out (see below). A state whose full 6×6 covariance fails that test (such as a singular velocity block) is still drawn, with NEES unavailable and shown as a dash.
- **PDA and JPDA:** an update blended from several association hypotheses is drawn without a score, because no single innovation of it is chi-square distributed. The inspector shows dashes, no NIS alert fires, and NEES still works with truth. A scan with only the missed-detection hypothesis coasts. The **Detections** overlay doesn't link detections to these tracks.
- **Other states:** square-root Gaussian states work like Gaussian ones. Ensemble, information, Gaussian mixture and other states are left out with a warning.
- **Particle filters:** a `ParticleState` is drawn as the Gaussian with the same weighted mean and covariance. Its NIS uses the predicted measurement's mean and sample covariance, which Stone Soup's `ParticleUpdater` computes with measurement noise included. With a few particles that covariance is noisy and can raise ANIS alerts that a Kalman filter would not. An update with no predicted measurement, or one whose sample covariance is singular, is drawn without a score: the inspector shows dashes, the plot has a gap, no alert fires and the ANIS window is untouched. A cloud with a degenerate covariance is drawn with the smallest diagonal jitter that keeps the whole 6x6 matrix positive definite after rounding to float32, judged by the same test as the viewer's. A cloud whose mean is not finite as float32 is left out of the frame. Run `python examples/particle_tracker.py` for a complete example.
- **Timing:** each SS01 frame carries one transmitted timestamp: the scan's elapsed seconds from the first scan (scan timestamps must not move backwards). Updates after the previous scan and up to and including the current scan (or up to the first scan) are emitted in that scan's frame with their state, covariance and NIS/ANIS from `state.timestamp`, without extrapolating to the scan time. When a track had several updates since the previous scan, the row shows the newest and all of them (up to ten) enter the ANIS window. Consecutive scans may share a timestamp, as when several sensors report at once: each one's updates are scored, and a track the later scan did not touch coasts through it. Otherwise, delayed observations whose `state.timestamp` is at or before the previous scan, future states (`state.timestamp > stamp`) and untimestamped states are skipped.
- **Missed detections:** with `coast=True` (default), a current Gaussian prediction after an update keeps the track visible and preserves the ANIS window. The inspector dims the last NIS and ANIS, the plot leaves a gap and no alert fires. Missing states and `coast=False` omit missed tracks and reset their history.
- **Labels:** pass `label(track)` returning a string or None. By default the monitor checks track metadata for `label`, `name`, then `callsign`. Labels are limited to 16 printable characters. The viewer refreshes `/metadata` every two seconds and merges `labels` and `compare_labels` (tracker B), keyed by decimal track ID. Each map holds up to 2,048 recent entries within a 30,000-byte budget. Save session includes these maps and optional `attribution` in SSR2.
- **Measurement dimension:** each row's DOF is the measurement dimension (`ndim_meas`) of its own update, so tracks, and one track over time, can mix 2-, 3- or other-dimensional measurements. ANIS averages up to ten consecutive scores as sum(NIS)/n. Its 95% upper bound is χ²(d, 0.95)/n, where d is the sum of the DOFs of those n updates, since a sum of independent chi-square values is chi-square with the summed DOF. With a constant DOF this is χ²(n × DOF, 0.95)/n. A coasting row repeats the DOF of its last update. The inspector's NIS limit uses the row's own DOF.
- **Likely cause:** after a high ANIS alert, the inspector looks for a turn, a shared sensor offset, a sensor clock that is off or noise set too low. It uses the same ten updates, with no ground truth or changes to the tracker. It needs consecutive, on-time Gaussian updates with Stone Soup `LinearGaussian` position measurements mapped to `[0, 2]` or `[0, 2, 4]`, or with radar measurements (next item). Only horizontal misses are analysed. A gap, coast, unsupported update or repeated timestamp breaks the evidence.
- **Evidence and limits:** a turn needs a change of course at steady speed and growing misses that rotate and stay on the same side. A sensor offset needs at least three alerting tracks on different courses with a similar persistent shift starting together. Give their detections the same `metadata["sensor_id"]` (a string or integer). The ID stays on the producer. A single track can absorb a constant bias, and common motion can mimic an offset. Broad scatter after whitening with little mean or lag-one correlation suggests too little noise. A large process noise error can look like a turn. Ten updates cannot reliably separate process from measurement noise, and this upper-only alert cannot diagnose too much noise. Otherwise the cause is unclear. `extensions=False` disables diagnosis. Run `python scripts/check_diagnosis.py` for seeded trials.
- **Clock offset:** timestamps that are late or early by a constant time put every target behind or ahead on its own path, further the faster it goes. A position offset is the same for all of them. The inspector names the clock when at least three alerting tracks with the same `sensor_id` start to miss in the same scan and one time error fits them at least twice as well as one shift on the ground, one push to the side or, for a radar, a bearing or range offset. Targets on one course at one speed can't tell a clock from an offset, and the cause is then unclear. So is a clock that was off from the start: with one sensor it raises no alert, and two sensors that disagree don't show which one is wrong. In simulated runs with settings that were not used to choose the limits, the clock was named in 65 of 192 radar trials with several targets and a clock 6 or 8 standard deviations off, and never in the 1,664 radar trials with another fault or none.
- **Radar causes:** updates with `CartesianToBearingRange` or `CartesianToElevationBearingRange` can also name a constant bearing offset or a constant range offset. This needs at least three alerting tracks with the same `sensor_id` whose misses start in the same scan, and the offset must fit them at least twice as well as one shift on the ground, one manoeuvre by all targets or one clock error. Tracks that all lie in one direction often can't tell these apart, and the cause is then unclear. An offset that was there from the start moves every track with it and raises no alert. Both offsets at once, range rate, a tilted radar and a predicted bearing error above 11 degrees (a target close to the radar) are not read. A track whose ten updates come from several sensors is unclear, because two sensors that disagree don't show which one is wrong. In simulated runs with settings that were not used to choose the limits, a wrong cause was named in 5 of 1,920 trials. Small offsets and gentle turns mostly stay unclear. Run `python scripts/check_radar_diagnosis.py` for the table.
- **Tracks without a score:** a track that has no measurement prediction yet (as `SimpleMeasurementInitiator` starts them) or never has one (PHD filters, filters of your own that yield plain Gaussian states) is drawn without a score and counts in GOSPA and as a false track.
- **Tracks that can't be drawn:** a track with a covariance that is not positive definite or not finite, or past the first 1,024 of a scan, is left out. The run goes on, Python warns once, the viewer says how many are missing, and such a scan has no GOSPA. `strict=True` raises an error instead.
- **Detections the track did not take:** when a track coasts, the viewer says how many standard deviations the closest detection was from the prediction, if that is at most 20. Above 3 the gate probably turned it away, which is how a tracker with a tight gate loses a turning target without ever raising an alert. A detection used by a track that already existed is left out, and one that started a new track is not. The monitor reads `tracker.detector` for this, so a plain generator has no such message.
- **Too cautious:** a full window whose ANIS is below the 1% point of its chi-square distribution reads "Too cautious". The noise settings are probably too high.
- **State order:** `[x, vx, y, vy, z, vz]` in local ENU metres and m/s. For another layout pass `position_mapping`, the state indices of x, y (and z): `(0, 3)` for a constant-acceleration `[x, vx, ax, y, vy, ay]`, `(0, 2)` for a constant-turn `[x, vx, y, vy, w]`. `velocity_mapping` defaults to the index after each position. The mapping also applies to both trackers and to truth with enough components. A state whose measurement model shows another layout is refused with the mapping to pass. Four-dimensional `[x, vx, y, vy]` states are drawn with zero altitude and unit vertical variance.
- **Track IDs:** Stone Soup track IDs map to stable integer IDs for the session.
- **Endpoints:** With one tracker, `/` and `/compare` receive the same single-filter frames.
- **Ground truth:** pass `monitor(tracker, truths=truth)` with the same ground-truth simulator used by the detector. The monitor reads its current paths without advancing it. One `GroundTruthPath`, a collection of them or a callable `truths(timestamp)` returning paths also works. Use the same state order and dimensions as the tracker.
- **Association:** only exact scan-timestamp matches qualify: both the track state and the ground-truth state must be stamped at the scan time (`state.timestamp == stamp`). An update that fell between scans (`state.timestamp < stamp`) is still drawn with its NIS/ANIS, but is left unmatched (no truth row and no cross-time NEES) and releases any previous match. Consecutive on-stamp rows keep their previous path within the association gate (default 200 m, with a warning when the targets are closer together than that). Set `truth_gate` to a positive, finite distance in metres for both trackers. The monitor reports it as `truth_gate_m` in `/metadata`. Remaining on-stamp tracks and paths are matched one-to-one within that gate, maximizing match count then minimizing total Euclidean position distance. Coasting predictions are stamped at the scan time and retain eligibility. An omitted or off-stamp track releases its match.
- **Scene metrics:** with `truths`, each scan whose emitted tracks are all stamped at the scan time (including empty scans) also reports GOSPA (alpha 2, cut-off `gospa_cutoff` metres, default `truth_gate`, order `gospa_order` in `[1, 10]`, default `1`; Stone Soup users normally use `1` or `2`; `gospa_cutoff` at most `1e30`, and a frame whose GOSPA would not fit in a float32 raises an error) over 3-D positions, plus missed truths, false tracks and ID switches. If any emitted track in a scan falls between scans, the `SM01` trailer is withheld for that scan instead of scoring across time or dropping active tracks from the estimate set, leaving a gap in the **GOSPA** plot and blank scene columns in CSV. Assignment solves `(min(d, c) / c)^p` once in float64; for `p <= 10`, a cost only underflows when `d < c * 1e-30`, so any mis-ordering among such pairs changes localisation by under `c * 1e-30` and cannot change missed or false counts (all such pairs lie inside the cut-off). When two assignments tie on total distance, the localisation and missed and false counts can differ between them. An ID switch is a truth linked to a different track than the last track it was linked to on a scored scan. The inspector shows the counts, the **GOSPA** plot mode draws the last 100 scans and the track CSV adds the four values. Pass `scene_metrics=False` to leave out the trailer. That removes only the trailer: viewers older than 0.2.0 still reject rows that carry no NIS (flag bit 2, NaN scores), empty scans and SSP1 frames, so use a 0.2.0 viewer for those. The monitor reports the settings as `gospa` in `/metadata`.
- **NEES:** matched tracks gain a truth overlay and NEES. ANEES and its 95% interval use the matched count. Association and gating can bias scores. A 2D track (`[x, vx, y, vy]`) is scored on its four components against 4-dimensional limits. For this the monitor wraps scans that have a 2D state or truth in the [SSX1 envelope](https://github.com/MaxMil45/StoneSoup/blob/main/docs/formats.md#ssx1-opt-in-envelope). A track and truth of different dimensions have no NEES. `extensions=False` always sends bare frames, and the limits are then 6-dimensional for every track, which is wrong for 2D ones.
- **Origins:** browser access is limited to loopback origins and the hosted viewer at `https://maxmil45.github.io`. Pass `allow_origins=("https://your-viewer.example",)` to permit another one. The producer listens on loopback only. To view it from another machine, forward the port over SSH. See the [security notes](https://github.com/MaxMil45/StoneSoup/blob/main/SECURITY.md).
- **Chrome:** the hosted page reaches your local producer at `127.0.0.1`, so Chrome and Edge may ask once for permission to access devices on your local network. Opened through the printed link (which has a `?producer=` address) it connects, and asks, at once. Opened without parameters it waits for **Connect tracker** in the header if the browser would ask.

Scans with no tracks appear as an empty scene. A scan with more than 1,024 tracks shows the 1,024 oldest.

By default, `monitor` blocks until the tracker finishes. From a terminal it then keeps the viewer available until Ctrl+C, so a short simulation can still be looked at. `linger=False` ends with the tracker, and `linger=True` stays open in a script or with `block=False` too. When you pass finished tracks it stays open by default everywhere, until Ctrl+C or `handle.stop()`, because their scans are over before a page can open. When a run has finished, **Play** at its last scan starts it again. A viewer that opens late first gets the scans so far (the last 1,600, within 32 MiB). When a new run starts on the same port, the viewer drops the old one, so save a session you want to keep.

### Record, score and replay without a viewer

```python
from stonesoup_webgpu import monitor, monte_carlo, record, score

record(tracker, "run.ssr", truths=truth)      # writes run.ssr, and run-2.ssr after 1,600 scans or 32 MiB
print(score(tracker, truths=truth))           # NIS with a verdict, per track and sensor, and the truth metrics
monitor(tracks)                               # tracks from a run that is already over
monitor(tracks_a, compare=tracks_b)
print(monte_carlo(lambda seed: make_tracker(seed), runs=50))
```

A tracker can be read once, so make a new one for each call. All of them take the options of `monitor()` that describe the run, such as `compare`, `truth_gate` and `position_mapping`. `monitor(record="run.ssr")` writes the recording beside the live view.

- **Score:** `score()` divides the summed NIS by the summed DOF, so 1 is right, above the 95% range is "overconfident" and below it "too cautious". Over a long run the range is narrow, so look at the ratio as well as the verdict. `score(tracker).nis.verdict` works in a test. Give detections a `metadata["sensor_id"]` to see each sensor's own ratio in `score.sensors`. With `compare` it returns two scores.
- **Score a recording:** `score("run.ssr")` and `stonesoup-webgpu score run.ssr` judge a saved run without the tracker. With `--check` the command exits with 1 when a run is overconfident or has nothing to score, so a CI job can record a run and fail on it. A file that can't be read, or that is incomplete, exits with 2. Several files, such as the parts of a long run, are each scored on their own. A recording keeps the newest update of each track in a scan, as 32-bit numbers, and no `sensor_id`, so a score can differ slightly from that of the live run and has no rows by sensor.
- **Monte Carlo:** `make(seed)` returns a tracker or `(tracker, truths)`, with noise that depends on the seed. `anis` and `anees` have a row per scan time (seconds, ratio, low, high), and about 95% of the rows should be in their range. The NEES of one run gets no range, because its errors are correlated in time.
- **Finished tracks:** `monitor()`, `record()` and `score()` wrap them in a `Replay`, which you can also make yourself with `Replay(tracks)`. Finished tracks can only be compared with other finished tracks, because they keep no scans for a second tracker. Every distinct time in the tracks is a scan. A track is shown from its first state to its last, and is left out of scans at which it has no state. `monitor()` and `record()` send the detections from each track's `Update` states in the `dets` block by default unless you pass `detections=False` or `extensions=False`.

### Try the fix

`try_fix()` makes the change that an alert's likely cause suggests, reruns the tracker on the same detections and says whether that explains the alert.

```python
from stonesoup_webgpu import monitor, show, try_fix

fix = try_fix(tracker, truths=truth, name="Harbour radar")
print(fix)
show(fix, truths=truth)  # notebook comparison, or show(fix, truths=truth, save="fix.html")
# Or live in a browser:
before, after = fix.replays
monitor(before, compare=after, truths=truth, name="Before", compare_name="After", fix=fix)
```

```text
Harbour radar, likely cause 'bearing': this fix explains it
  With this change to the bearing offset the misses match the claims, and it fits better than the others: -10.1 deg (95% -10.8 to -9.45) from scan 14. An alert is left on 2 of these 35 scans.
  How often this check is right was measured on simulated data only.
  Whole run          before                after
  NIS/DOF            6.54 overconfident    1.05 consistent
  Alerts             63.1%                 4.2%
  Position error     729 m                 38.7 m
  NEES/dimension     199.80                0.90
  GOSPA              2175 m                123.3 m
  Claimed position uncertainty: 38.6 m before, 39.3 m after (one standard deviation, over the 168 track-scans where both runs used the same detection).
  Position error on those with truth: 729 m before, 38.7 m after.
  Scans 7 to 41 of sensor one, every other one, not used for the sizes:
  no change          gain      0.0  NIS/DOF   8.30
  bearing offset     gain    494.3  NIS/DOF   1.03  -10.1 deg (95% -10.8 to -9.45) from scan 14
  measurement noise  gain    340.9  NIS/DOF   1.18  x8.59 (rough range 6.73 to 11)
  process noise      gain    336.4  NIS/DOF   2.52  x7.15e+03 (rough range 4.1e+03 to 1.25e+04)
  range offset       gain      4.0  NIS/DOF   8.24  +25.5 m (95% -26.9 to +78) from scan 14
  shared offset      gain      4.9  NIS/DOF   8.23  east +47.9 m (95% -26.8 to +123), north +46.3 m (95% -33.2 to +126) from scan 14
  clock offset       gain      8.8  NIS/DOF   8.17  -1.07 s (95% -1.91 to -0.222) from scan 14
  all noise          gain    351.5  NIS/DOF   1.19  x6.95 (rough range 5.52 to 8.75)
```

With `cause="noise"` the same run also ends at a NIS/DOF of 1.05. But the position error is still 646 m, while the claimed uncertainty went from 38.6 m to 90 m, and the verdict is "it only hides it".

- **What it needs:** a new tracker with a `detector`, as for `compare`, that can be copied and yields once per scan. A plain generator has no `detector`, so put your loop in a small class. The detector is read once and its scans are kept. The tracker itself never runs and your detections are not changed.
- **The change:** a turn gets more process noise, noise set too low gets more measurement noise, and a bearing, range or shared offset is taken off that sensor's detections from the scan where it starts. A clock offset is taken off the timestamps of copies of its scans, which are then read in their new order. The rerun that is scored has the noise factor over the whole run. A turn model is not tried, because it needs another state layout.
- **The size:** it is the most likely one for every other scan of the stretch with the alert, with a 95% range. Without a clear best size the result says so. The fit of an offset takes up to 20 steps, and measures its slopes again before it stops. If it has not settled by then, or goes round the same few places because detections change tracks, there is no size.
- **The range of a noise factor:** once the verdict is settled, a confirmed noise factor gets a new size and range from further reruns, with the factor from each possible first bad scan on. The range holds every factor that some first bad scan makes likely enough. It says "about 95%" for measurement noise and "about 88%" for process noise, which is how often it held the true factor in simulated runs. The scores and `fix.replays` stay those of the rerun with the first size over the whole run (`fix.change.rerun`). Every other noise factor, of a rival or of a change that is not confirmed, has a "rough range" that is probably too narrow. So has every noise factor beside a second sensor. This takes about 2 s for a small run and stops after 150 reruns or 20 s. Then, or when the detections don't allow it, the result says "range unavailable" with the reason, and `low` and `high` are NaN.
- **The claimed uncertainty:** `print(fix)` gives the position uncertainty that each run claims, as one standard deviation in metres, over the track-scans where both used the same detection, and the position error of those with truth. Height counts only for a tracker that estimates it. A run can claim more uncertainty without coming closer. `fix.matched` has the numbers.
- **The verdict:** the scans in between judge the change. `gain` is how much better they are predicted than without it, as a log likelihood ratio, so a filter that only claims more uncertainty scores less than one that is right. "This fix explains it" needs a gain of 5 over no change and over every other change, "all noise" (the same estimates with more uncertainty) included. A larger measurement noise may tie with "all noise". The misses of the scans that judge must match what the tracker claims, no miss may be far too large, and one miss must not help to predict the next. The viewer's alert looks at up to ten updates of one track, so a short one can be left. The reason then says on how many scans. With truth, the position error may not grow by more than 20% on that stretch.
- **A clock offset:** its size is in seconds, and positive when the timestamps are later than the measurements. Its fit starts at no offset, and where one that has not settled stops can differ between computers. It measures its slopes by moving the clock a third of the time between scans, or less where scans would change places. It is always compared with the shared offset that would do the same to targets on one course at one speed, and the other way round. When both fit, as for one target at constant velocity, the answer is "can't tell". The scores and replays carry each corrected state to the time of its scan at its own velocity, so both runs meet the same truth. Beside other sensors the size is relative, and it can be their clocks that are off. With truth, a clock that is not confirmed on the sensor where the alert starts is tried on the others too, and must then also lower the position error. A sensor whose scans also hold detections of another sensor is not tried.
- **"It only hides it"** means that the misses then match the claims but another change fits better, or the misses still have a pattern. Otherwise the answer is **"can't tell"**, with the reason.
- **Another cause:** without `cause` the one that the viewer names most often is tried. When there is an alert and the viewer names none, or the one it names is not confirmed, every change is tried. The result then says "found by trying each change, not named by the viewer", and `fix.searched` is true. One change must pass alone and lead no change and every other change by 20, not 5. A clock or shared offset that only the viewer names needs that lead too.
- **A smaller lead:** a lead of 5 to 20 is enough when the halves of the scans agree. The size is then fitted once more on the scans that judged, and judged on those that it was fitted on. The change must pass both ways, lead by at least 5 each way, and lead by 30 on the two together. This helps when a fault is short or small, or when its first scan is one of those that the size is fitted on.
- **A clock or a shared offset?** Both are "can't tell" when one can copy more than half of what the other does to the targets, as in a formation, also when you ask about one of them. Without a `cause`, so is a clock offset beside other sensors without truth, because the scans can't tell whose clock is off.
- **When nothing is tried:** without an alert nothing is rerun. Pass "turn", "offset", "bearing", "range", "clock" or "noise" to try a guess of your own, also when the viewer calls the cause unclear.
- **Limits:** only these changes are compared. For another fault the answer should be "can't tell", but one of these can still fit it. A clock that drifts or a delay that varies is not tried. One factor covers all of a sensor's noise, so it does not separate bearing from range noise. A tracker with a gate that loses its target leaves little to judge, and PDA, JPDA and other updates without a score leave nothing. It reruns the tracker about 20 to 40 times (about 110 in a run where every change was tried on both halves, and 360 with a second sensor and truth), and as many times again for the range of a confirmed noise factor.
- **In the viewer:** pass a finished result as `monitor(..., fix=fix)` or `record(..., fix=fix)` to show the cause tested, verdict, size with its range and alert rate before and after beside the likely cause in the inspector. `monitor()` never runs `try_fix()` itself. It is stored as an optional `fix` field in SSR2 metadata, so old sessions still open and older viewers ignore it. For a noise factor the inspector also says what its range rests on, or why there is none. In a session from an older version it says that the range is too narrow.
- **How often it is right:** this is simulated data only. The table is a fifth batch of 440 runs, with seeds and settings that were not used to choose any limit. It was run once, after the rules were fixed, with this version and with the one before it on the same laptop. There are two different questions, and the second is the one you meet in practice.

    | | Before | Now |
    |---|---|---|
    | **You ask about the right change** (`cause=` is what is really wrong): confirmed | 282 of 340 (83%) | 285 of 340 (84%) |
    | **You ask about a wrong change** (every other `cause=`): confirmed | 5 of 1,904 | 0 of 1,900 |
    | **No `cause`**, and one change is right: that one confirmed | 238 of 340 (70%) | 261 of 340 (77%) |
    | The same without truth | 224 of 340 (66%) | 243 of 340 (71%) |
    | **No `cause`**: a wrong change confirmed, with or without truth | 0 of 440 | 0 of 440 |

    "Before" is with the longer offset fits, but without a second look at the other half of the scans, a search after a cause that fails, and the other sensors' clocks. No run that was right without a `cause` was lost. In the other 79 runs it found no cause in 70, named one that was not confirmed in 6 and had no alert in 3. By fault, without a `cause`:

    | Fault | Before | Now |
    |---|---|---|
    | Turn, or process noise set too low | 78 of 100 | 84 of 100 |
    | Measurement noise set too low | 55 of 60 | 55 of 60 |
    | Shared offset | 32 of 60 | 34 of 60 |
    | Bearing offset | 12 of 20 | 13 of 20 |
    | Range offset | 3 of 20 | 6 of 20 |
    | Clock offset | 58 of 80 | 69 of 80 |

    Range offsets, small shared offsets, one target with a shared offset and slow turns are missed most.
- **The first two batches:** without a `cause` it now confirms 542 of 680 instead of 508, and still never a wrong one in 880 runs. Asked about the right change it confirms 594 of 680, and 4 of 3,800 wrong ones instead of 11 of 3,811. These runs were used to choose the lead of 30, so they say less than the fifth batch.
- **What none wrong means:** none in 1,320 runs of these three batches still allows a rate of about 1 in 440. The faults here all start at the same scan, are constant and come one at a time, and most settings have known tracks without false detections. Real data can have faults that none of this covers.
- **Clock offsets:** in the fifth batch the right one was confirmed in 73 of 80 runs when asked, always with the right sign, with a median error of 2.5%. The 95% range held the true size in 70 of the 73.
- **The time without a `cause`:** in the fifth batch a call took 7.6 s on average on a busy laptop with ten at once, against 7.0 s before, and half took under 5 s. The longest took 109 s, against 82 s. Two sensors with truth take longest.
- **Older figures:** a version before the longer offset fits had 1,760 runs in the first four batches on Ubuntu 24.04. Asked about the right change it confirmed 1,165 of 1,318, and 15 of 7,249 wrong ones. Without a `cause` it confirmed 1,003 of 1,360, and nothing wrong. Windows Server 2025 gave 1,166, 18, 1,004 and none: a few runs are so close to a limit that rounding decides them. This version has not been run on those two systems with all batches.
- **The order of detections:** when several tracks first alert on the same scan, `try_fix()` takes the window of up to ten updates that reaches furthest back. This keeps the most history in scans. If windows begin together, it takes the earliest proposed offset start, then breaks any remaining sensor tie by label. It makes that choice before scoring any change. Within a scan it orders detections by sensor and measurement for the calculations. Before this rule the order could decide a verdict: one early-clock run was confirmed in only 7 of 12 random orders. It is now "can't tell" in all 12, which is why Ubuntu confirmed 579 of 669 in the first two batches and not the 580 measured before. No wrong confirmation was added. This assumes the tracker makes the same associations when given the same detections in a different order.
- **For noise factors** the range was checked on other simulated runs, with seeds that were not used to choose the method. It held the true factor in 236 of 250 confirmed runs for measurement noise (94%) and 115 of 131 for process noise (88%). The rough range of the same runs held it in 188 (75%) and 95 (73%). On faults of other sizes and starts it was 104 of 113 and 74 of 84, and lowest for a process noise 400 times too low (22 of 27). Not tested: real data, several sensors, clutter that is not spread evenly, a fault that ends before the alert does, and a turn, which has no true factor.
- **Run it yourself:** `python scripts/check_fixes.py` takes a quick look. `python scripts/check_fixes.py 5` gives the tables of the first batch (seeds from 700000, about 7 minutes with 10 processes), `--batch second`, `third`, `fourth` or `fifth` another one (seeds from 800000, 900000, 1000000 and 1100000), `--batch both` the first two and `--batch all` all five. The versions used here are in `scripts/check_fixes.txt`, for Python 3.11.9. The **Fix tables** workflow runs all five batches on Ubuntu and Windows with them. The script judges the verdicts and has only rough ranges for noise factors.

### Compare two trackers

```python
monitor(tracker_a, compare=tracker_b, name="Nominal", compare_name="High Q", truths=truth)
```

The monitor iterates `tracker_a.detector` once and calls both trackers' `update_tracker(time, detections)` with the same set each scan. It ignores `tracker_b.detector`. Both trackers must treat detections as read-only and return the scan timestamp. Each has independent IDs, innovation history and truth matches. Equal numeric IDs need not refer to the same target.

The root feed carries tracker A. Open `/compare` (the viewer default) for both. The inspector compares track and alert counts, plus matched counts, ANEES with its 95% interval and mean position error when truth is available. Select a tracker to switch the scene, history and CSV, which has one `nees` column in this mode. Metadata reports `comparison: "trackers"` and lists `filters`, `active_tracks` and `total_tracks_created` in A, B order.

Run `python examples/compare_trackers.py` or choose **Samples → Two trackers · process noise** to open [compare.ssr](https://github.com/MaxMil45/StoneSoup/blob/main/examples/compare.ssr). Both trackers use GNN assignment. High Q assumes more process noise and requires five hits for confirmation instead of three. Run `python examples/compare_trackers.py --record` to regenerate the 240-scan sample with seed 42.

Use **Save HTML report** in the inspector to download a standalone snapshot of the current history. Scan indices start at zero. Alert rows count scans above the transmitted limit. Missing data stays explicit, including scans without scene metrics. The plots use scan order and require no network access.

### In Jupyter

To replay a saved recording inside a notebook cell, no extra package, server or network access is needed (in a source checkout run `python scripts/stage_viewer.py` first):

```python
from stonesoup_webgpu import show
show("radar.ssr")
```

You can also pass:

- a finished `MonitorHandle` that was started with `record="run.ssr"` (`handle = monitor(tracker, block=False, record="run.ssr"); handle.wait(); show(handle)`);
- finished tracks directly: a `Track`, a set or list of them such as `tracker.tracks`, or a `Replay`, with `record()` options such as `truths=`, `name=`, `compare=`, `position_mapping=` and `label=` (`show(tracks, truths=truth)`);
- a `Fix` returned by `try_fix()` (`show(fix, truths=truth)`), shown as a **Before** vs **After** comparison with the verdict and reason. If no change was made, `show(fix)` warns and shows only the original run without inventing a second one.

Live or unfinished trackers are refused without running them: use `monitor(tracker)` to watch live, `record(tracker, "run.ssr")` to save first, or pass `tracker.tracks`. Each call returns a self-contained sandboxed iframe (`sandbox="allow-scripts allow-downloads"`, no `allow-same-origin`) with the bundled viewer and base64-encoded recording, so it keeps working after the kernel stops and when the notebook is reopened. Two players in one notebook have separate nonces, origins and storage. Without WebGPU the viewer switches to the 2D view from above automatically.

To share a replay as one HTML file that opens with a double click (no server, no network, up to the full 32 MiB recording limit):

```python
show("radar.ssr", save="radar.html")
```

or from the command line:

```bash
stonesoup-webgpu export radar.ssr -o radar.html
```

Without `-o`, `export` writes next to the input with `.html`. It refuses to overwrite an existing file unless you pass `-f` or `--force`.

**Size limits:** `show()` warns above 2 MiB of recording data (about 2.8 MiB as HTML) and refuses above 8 MiB (`max_bytes=...` overrides it), pointing to `save=` and `stonesoup-webgpu export` so a notebook does not grow unexpectedly. Measured standalone HTML sizes for the sample recordings:

| Recording | `.ssr` size | Standalone `.html` |
|---|---|---|
| `crossing.ssr` | 36.5 KB | 220.7 KB |
| `dropout.ssr` | 77.3 KB | 275.1 KB |
| `manoeuvre.ssr` | 203.0 KB | 442.7 KB |
| `latency.ssr` | 272.9 KB | 535.9 KB |
| `compare.ssr` | 606.1 KB | 980.1 KB |
| `approach.ssr` | 657.5 KB | 1,048.7 KB |
| `harbour.ssr` | 1,501.5 KB | 2,174.0 KB |
| `turn.ssr` | 3,435.6 KB | 4,752.8 KB |
| `radar.ssr` | 5,497.4 KB | 7,501.9 KB |

Without the bundled viewer assets, `show()` falls back to the hosted page and never embeds private recording data. Damaged, empty, cut-off or over-limit recordings raise `ValueError`.

| Environment | Self-contained `show()` status |
|---|---|
| Local Chromium `file://` (900×500, 1280×800, two sandboxed iframes) | Opened and passed with zero network requests: play, pause, scrub, track select, 2D fallback, isolated players, damaged payload notice. |
| JupyterLab | Checked from docs only (renders trusted HTML outputs via `rendermime`; untrusted notebooks sanitize HTML/scripts with DOMPurify). |
| Classic Notebook | Checked from docs only (renders HTML/JS outputs when the notebook is trusted; sanitizes when untrusted). |
| VS Code notebooks | Checked from docs only (runs outputs inside isolated webview iframes gated by Workspace Trust). |
| Colab | Untested |

The previous `anywidget`-based `show()` was tested in JupyterLab 4.7.0 with anywidget 0.11.0 on Windows in Chromium; `handle.show()` below still uses `anywidget` for live streaming.

For live monitoring, use the handle below. Its `hosted_url` remains available when the embedded local viewer cannot be displayed.

Run the [example notebook](https://github.com/MaxMil45/StoneSoup/blob/main/examples/notebook.ipynb) with a local kernel.
With `pip install "stonesoup-webgpu[notebook]"` and bundled assets, display `handle.show()` for live binary frames through the kernel. One view per handle is supported. Rerunning replaces the comm. Slow views retain the newest two scans, then display stop or error after draining. JupyterLab 4.7.0 with anywidget 0.11.0 on Windows passed live delivery, replacement (the prior comm closed) and stop notification in Chromium with only the Jupyter server reachable. VS Code and Colab are untested.

Display the handle to see the viewer. If the browser blocks the embed, use the **Open viewer** link.
In a later cell, call `handle.stop()` to release the port (a scan in progress has `timeout=2.0` seconds to finish) or `handle.wait()` to wait for completion.
Both methods re-raise tracker errors.

```python
handle = monitor(tracker, truths=truth, block=False)
handle
```
