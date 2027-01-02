# stonesoup-webgpu

[![CI](https://github.com/MaxMil45/StoneSoup/actions/workflows/ci.yml/badge.svg)](https://github.com/MaxMil45/StoneSoup/actions/workflows/ci.yml) [![PyPI](https://img.shields.io/pypi/v/stonesoup-webgpu)](https://pypi.org/project/stonesoup-webgpu/)

**See when your tracker is sure of itself and wrong, live and in 3D, while it runs.**

[![Two trackers follow the same turning target. The first says it is within 5.8 m and is 38.1 m off, and an orange alert fires. The second says 11.1 m and is 6.3 m off.](https://raw.githubusercontent.com/MaxMil45/StoneSoup/main/docs/intro.webp)](https://maxmil45.github.io/StoneSoup/)

**[Open the live viewer](https://maxmil45.github.io/StoneSoup/)**. Nothing to install, and it starts with the moment above. It also has real aircraft over Heathrow and real ships in New York harbour.

## The idea

A tracker, such as the ones you build with [Stone Soup](https://github.com/dstl/Stone-Soup), estimates where something is from noisy measurements. It also says how sure it is: "within 6 metres of here". A plot of positions doesn't show whether to believe that. When a target does something the tracker doesn't expect, the estimate can drift away while the claim stays small.

This viewer draws the claim as a volume around each target, at its true size and shape, and tests it against every new measurement. If the measurements keep landing further out than the tracker says they should, the volume turns orange. That test needs no knowledge of the true position. If you have the true positions, from a simulation, it checks against those as well.

For those who know the terms: it streams tracks and their 3D covariances (20 scans per second by default), flags ANIS above its 95% chi-square bound, and with ground truth adds NEES, ANEES and GOSPA. On a high ANIS alert the live inspector can suggest a turn, a shared sensor offset, a sensor clock that is off or too little noise when the measurements support it. It compares two trackers on the same detections.

## Use it on your own tracker

<a id="monitor-your-own-stone-soup-tracker"></a>With Python 3.11 or newer:

```bash
pip install stonesoup-webgpu
```

Then pass your tracker, anything that yields `(time, tracks)`, and open the address it prints:

```python
from stonesoup_webgpu import monitor

monitor(tracker)
# or, with the true positions:       monitor(tracker, truths=ground_truth)
# or two trackers, same detections:  monitor(tracker_a, compare=tracker_b)
# or a run that is already over:     monitor(track), or a set or list of tracks
```

The last form fits a loop of your own that fills a `Track`, as in Stone Soup's first tutorials. The scans take a moment to pass at 20 a second. After the last one, Play shows the run again from its start.

States are `[x, vx, y, vy, z, vz]` or `[x, vx, y, vy]` in metres and m/s, Gaussian or particle. Everything stays on your computer. **Save session** or `record(tracker, "run.ssr")` writes a recording that anyone can open in a browser, and `show("run.ssr")`, `show(tracks)` or `show(fix)` replays it inside a notebook cell even after the kernel stops (`show(..., save="run.html")` or `stonesoup-webgpu export run.ssr` writes one standalone HTML file). `print(score(tracker))` says in one line whether the filter is overconfident. `stonesoup-webgpu score run.ssr --check` does the same for a recording and fails when it is, for use in CI. When there is an alert, `print(try_fix(tracker))` reruns the tracker on the same detections with the change that the alert suggests, and says whether that explains it. It needs a tracker with a `detector`, as Stone Soup's own have, and not a generator like the example below. [All the options](https://github.com/MaxMil45/StoneSoup/blob/main/docs/monitor.md), including Jupyter, remote machines and how the scores are computed.

![A simulated radar whose bearing is off by 10 degrees from the 14th scan. The inspector says not to trust the track, and the fix check below it says that taking off a bearing offset of -10.1 degrees explains the alert: alerts fall from 63.1% to 4.2%.](https://raw.githubusercontent.com/MaxMil45/StoneSoup/main/docs/fix.png)

*`try_fix` on a simulated radar that points 10 degrees off from its 14th scan. It finds the offset from the detections alone.*

### A complete example

The filter expects straight flight, and the target starts to turn after 10 s. The alert comes 1.8 s into the turn. Paste it into a file and run it, or take [quickstart.py](https://github.com/MaxMil45/StoneSoup/blob/main/examples/quickstart.py).

```python
from datetime import datetime, timedelta

import numpy as np
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import KalmanPredictor
from stonesoup.types.detection import Detection
from stonesoup.types.groundtruth import GroundTruthPath, GroundTruthState
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.state import GaussianState
from stonesoup.types.track import Track
from stonesoup.updater.kalman import KalmanUpdater

from stonesoup_webgpu import monitor

start, rng = datetime(2026, 1, 1), np.random.default_rng(1)
motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(0.05)] * 3)
sensor = LinearGaussian(ndim_state=6, mapping=[0, 2, 4], noise_covar=np.eye(3) * 25)
predictor, updater = KalmanPredictor(motion), KalmanUpdater(sensor)
truth = GroundTruthPath()


def tracker():  # A Stone Soup tracker works the same way: it yields (time, tracks).
    state = np.array([0.0, 40, 0, 0, 100, 0])  # east, its speed, north, its speed, up, its speed
    track = Track([GaussianState(state, np.diag([25, 1, 25, 1, 25, 1]), start)])
    for k in range(1, 401):
        time = start + timedelta(seconds=0.1 * k)
        angle = np.radians(max(0, min(k - 100, 150)))  # 10 degrees per second for 15 s
        state[[1, 3]] = 40 * np.cos(angle), 40 * np.sin(angle)
        state[[0, 2, 4]] += 0.1 * state[[1, 3, 5]]
        truth.append(GroundTruthState(state.copy(), timestamp=time))
        detection = Detection(state[[0, 2, 4]] + rng.normal(0, 5, 3), time, measurement_model=sensor)
        prediction = predictor.predict(track, timestamp=time)
        track.append(updater.update(SingleHypothesis(prediction, detection)))
        yield time, {track}


monitor(tracker(), truths=[truth], name="Quickstart")
```

The alert is a 95% test, so a correct filter also trips it briefly now and then, as this one does once before the turn. An alert that stays on is the one to look into.

![25 tracks from a simulated radar. Track T-01 turned, its filter is 899 m off and claims to be within 53 m, and the inspector says not to trust it.](https://raw.githubusercontent.com/MaxMil45/StoneSoup/main/docs/hero.png)

## How it differs from Stone Soup's own plotters

It adds to them and doesn't replace them. Compared with Stone Soup 1.9.1:

| | Stone Soup's plotters and metrics | This viewer |
|---|---|---|
| When | normally after the run | while the tracker runs, or from a recording |
| Uncertainty | ellipses in 2D, error bars in 3D | ellipsoids in 3D, ellipses in the top-down 2D view |
| Is the filter consistent? | no NIS or NEES metric included | NIS, ANIS and an alert, plus NEES and ANEES with truth |
| Performance metrics | GOSPA, OSPA, SIAP, CLEAR MOT, PCRB and more | GOSPA, missed and false tracks, ID switches |
| Particles | drawn one by one | drawn as their mean and covariance |
| Output | Matplotlib and Plotly figures you can style and publish | a browser view, recordings, CSV and an HTML report |
| State | any mapping of any state space | position and velocity in local metres, up to 1,024 tracks per scan |

For figures in a paper, density plots, polar plots or sensor fields of view, use Stone Soup's.

## Browser support

3D needs WebGPU. Without it the viewer switches to a top-down 2D view with the same inspector, timeline and plots (`?renderer=2d` forces it).

| Browser | System | Checked | Result |
|---|---|---|---|
| Chrome 159 | Windows 11 desktop, Intel graphics | 2026-12-22 | 3D and 2D both work |
| Edge 159 | Windows 11 desktop, Intel graphics | 2026-12-22 | 3D and 2D both work |
| Chrome | Ubuntu Linux, CI runner without a GPU | 2026-12-18 | 2D works. The 3D mode runs without errors, but its picture could not be captured |
| Firefox | Windows, macOS, Linux | Untested | |
| Safari | macOS, iOS | Untested | |
| Chrome | Android | Untested | |
| Edge | macOS | Untested | |

Phone and tablet layouts were checked at 360 × 640, 390 × 844, 844 × 390 and 820 × 1180 in desktop Chrome with touch emulation, not on a real device.

## Documentation

<a id="in-jupyter"></a><a id="live-mode"></a><a id="radar-comparison"></a><a id="state-consistency"></a><a id="review-a-track"></a><a id="run-locally"></a>

- [Guided examples](https://maxmil45.github.io/StoneSoup/docs/gallery.html): links to chosen moments in the recordings, [the sample recordings](https://github.com/MaxMil45/StoneSoup/blob/main/docs/samples.md) with their numbers, and [worked examples in a notebook](https://github.com/MaxMil45/StoneSoup/blob/main/examples/notebook.ipynb) using `show(tracks)` and `show(fix)` on real ships and aircraft.
- [Monitoring a Stone Soup tracker](https://github.com/MaxMil45/StoneSoup/blob/main/docs/monitor.md): every option, comparing two trackers, Jupyter, remote machines.
- [Using the viewer](https://github.com/MaxMil45/StoneSoup/blob/main/docs/viewer.md): controls, readouts, sharing a session as a link, offline use, how NEES and ANEES are computed.
- [Running the demos](https://github.com/MaxMil45/StoneSoup/blob/main/docs/demos.md): the bundled simulations, live mode, the radar comparison and live aircraft from ADS-B.
- [Viewer guides](https://maxmil45.github.io/StoneSoup/docs/) and the [Python API](https://maxmil45.github.io/StoneSoup/docs/api.html).
- [Wire and recording formats](https://github.com/MaxMil45/StoneSoup/blob/main/docs/formats.md), [writing a producer](https://github.com/MaxMil45/StoneSoup/blob/main/docs/producers.md) without Stone Soup, and [performance and results](https://github.com/MaxMil45/StoneSoup/blob/main/docs/performance.md).
- [Contributing](https://github.com/MaxMil45/StoneSoup/blob/main/CONTRIBUTING.md), [how the project is checked and released](https://github.com/MaxMil45/StoneSoup/blob/main/docs/development.md) and [security](https://github.com/MaxMil45/StoneSoup/blob/main/SECURITY.md).
- [Citation](https://github.com/MaxMil45/StoneSoup/blob/main/CITATION.cff). [Roadmap](https://github.com/MaxMil45/StoneSoup/blob/main/docs/roadmap.md): what is and isn't planned.

Released under the MIT license. It is an independent project, not part of Stone Soup.
