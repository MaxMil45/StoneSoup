"""Three targets speed up and slow down while one tracker uses the wrong clock for its detections.

The sensor delivers each scan about 200 ms after it measured it. Both trackers read the same detections,
which are scripted from a fixed seed (3 m position noise, no clutter), and both are a GNN tracker with the same
extended Kalman filter on a [x, vx, y, vy, z, vz] state and the same tuning (acceleration noise q = 6):

* Tracker A, "Arrival time (bug)", stamps each scan with the time it arrived. That is the usual mistake: the
  message has a measurement time in it, and the receiver's clock is easier to read.
* Tracker B, "Measurement time (fixed)", updates its tracks at the time the scan was measured and then
  predicts them forward to the scan's arrival time, so what it reports is the target's position now.

Truth and both trackers are compared at the arrival time, the clock the viewer shows. The three targets fly
straight at 30 m/s for 30 s (the first straight leg), then speed up to 200 m/s over 30 s while turning left at
1 degree per second, slow down to 30 m/s over 30 s while turning back, and fly straight again for 30 s.

What the bug does is easy to get wrong, so the script was written from measurements:

* A target at speed v moves 0.2 v in 200 ms (6 m at 30 m/s, 40 m at 200 m/s). A thinks that is where the
  target is now, so its track lags the truth by about that distance along the direction of travel. On a
  straight leg this is a small fixed lag. It grows with speed, so it is largest when a target has speeded up.
* A delay of exactly 200 ms on every scan changes nothing about the filter's own consistency: A is tracking the
  true path shifted by 0.2 s, which is as predictable as the true path. Its NIS (the innovation, measured in
  the filter's own uncertainty) stays the same as B's. Only the comparison with truth (NEES and position
  error) shows it. With JITTER = 0 the script reproduces that, and the tests state it.
* Real delivery times vary, so here each scan's delay is 200 ms plus a random amount of up to JITTER either
  way. A treats its timestamps as exact, so a scan that came 60 ms late looks like a target 60 ms ahead: a
  timing error of d seconds is a position error of v times d along the track, which is not in A's
  measurement noise. That error scales with speed, so it is small on straight legs at 30 m/s and large when a
  target has speeded up, and it makes A's NIS climb and its ANIS alerts fire. B corrects for the real
  measurement time, so it sees none of this.

Run `python examples/latency.py` to watch it, or `--record` to regenerate examples/latency.ssr. The file is
reproduced byte for byte on the platform that wrote it (Windows). Elsewhere LAPACK rounding changes low bits,
so the layout and the A-versus-B result are the same but not every byte. `build_recording()` returns the
file's bytes, and `analysis()` the numbers its story quotes.
"""

import argparse
import sys
from datetime import timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from crossing import SENSOR, START, Scripted  # noqa: E402
from stonesoup.dataassociator.neighbour import GNNWith2DAssignment  # noqa: E402
from stonesoup.deleter.time import UpdateTimeDeleter  # noqa: E402
from stonesoup.hypothesiser.distance import DistanceHypothesiser  # noqa: E402
from stonesoup.initiator.simple import MultiMeasurementInitiator  # noqa: E402
from stonesoup.measures import Mahalanobis  # noqa: E402
from stonesoup.models.transition.linear import (  # noqa: E402
    CombinedLinearGaussianTransitionModel,
    ConstantVelocity,
)
from stonesoup.predictor.kalman import ExtendedKalmanPredictor  # noqa: E402
from stonesoup.tracker.simple import MultiTargetTracker  # noqa: E402
from stonesoup.types.detection import Detection  # noqa: E402
from stonesoup.types.groundtruth import GroundTruthPath, GroundTruthState  # noqa: E402
from stonesoup.types.hypothesis import SingleHypothesis  # noqa: E402
from stonesoup.types.state import GaussianState  # noqa: E402
from stonesoup.types.track import Track  # noqa: E402
from stonesoup.types.update import GaussianStateUpdate  # noqa: E402
from stonesoup.updater.kalman import ExtendedKalmanUpdater  # noqa: E402
from stonesoup_webgpu.detections import MAX_DETECTIONS  # noqa: E402
from stonesoup_webgpu.monitor import _frames  # noqa: E402
from stonesoup_webgpu.reader import decode_message  # noqa: E402
from stonesoup_webgpu_codec import pack_recording  # noqa: E402

SEED = 21
STEP = 0.5  # seconds between measurements
STEPS = 240
NOISE = 3.0  # metres of position noise in each detection
DELAY = 0.2  # seconds from measurement to arrival
JITTER = 0.1  # each scan's delay varies by up to this many seconds either way
SLOW, FAST = 30.0, 200.0  # metres per second
TURN_RATE = 1.0  # degrees per second
STARTUP = 10.0  # seconds of the first straight leg left out of the straight-leg numbers (tracks are starting)
LEGS = (30.0, 60.0, 90.0)  # end of the first straight leg, the speed-up and the slow-down; the last leg ends at 120 s
GATE = 100.0  # truth gate and GOSPA cut-off in metres
Q = 6.0  # acceleration noise of both filters
NAMES = ["Arrival time (bug)", "Measurement time (fixed)"]
# (east, north) in metres and heading in degrees from east at t = 0: three targets fanned out.
STARTS = [(-1500.0, -2500.0, 60.0), (0.0, -3000.0, 90.0), (1500.0, -2500.0, 120.0)]
FINE = 0.001  # seconds, the step of the integration that gives the truth path


def profile():
    """Fine-grid time, speed and heading (radians) shared by all targets."""
    t = np.arange(0.0, LEGS[2] + 31.0, FINE)
    one, two, three = LEGS
    omega = np.radians(TURN_RATE)
    speed = np.interp(t, [0, one, two, three, three + 30.0], [SLOW, SLOW, FAST, SLOW, SLOW])
    rate = np.where((t >= one) & (t < two), omega, 0.0) - np.where((t >= two) & (t < three), omega, 0.0)
    heading = np.concatenate([[0.0], np.cumsum((rate[1:] + rate[:-1]) / 2 * FINE)])
    return t, speed, heading


def trajectory():
    """Interpolator from time to (east, north, speed, heading) offsets for a target at the origin facing east."""
    t, speed, heading = profile()
    vx, vy = speed * np.cos(heading), speed * np.sin(heading)
    east = np.concatenate([[0.0], np.cumsum((vx[1:] + vx[:-1]) / 2 * FINE)])
    north = np.concatenate([[0.0], np.cumsum((vy[1:] + vy[:-1]) / 2 * FINE)])

    def at(seconds):
        return tuple(np.interp(seconds, t, series) for series in (east, north, speed, heading))

    return at


def truth_state(start, at, seconds):
    """[x, vx, y, vy, z, vz] of a target that started at `start` after `seconds`."""
    turn = np.radians(start[2])
    east, north, speed, heading = at(seconds)
    c, s = np.cos(turn), np.sin(turn)
    x, y = start[0] + c * east - s * north, start[1] + s * east + c * north
    h = heading + turn
    return [x, speed * np.cos(h), y, speed * np.sin(h), 50.0, 0.0]


def scenario(seed=SEED, jitter=JITTER):
    """Truth paths and scans (arrival time, detections) where each detection carries its measurement time.

    A detection's own timestamp is the arrival time, which is what a receiver sees first. The time it was
    measured is in its metadata.
    """
    rng = np.random.default_rng(seed)
    delays = np.random.default_rng(seed + 1).uniform(-jitter, jitter, STEPS) + DELAY
    at = trajectory()
    paths = [GroundTruthPath() for _ in STARTS]
    scans = []
    for step in range(STEPS):
        measured = step * STEP
        arrival = measured + float(delays[step])
        stamp = START + timedelta(seconds=arrival)
        detections = set()
        for path, start in zip(paths, STARTS):
            path.append(GroundTruthState(truth_state(start, at, arrival), timestamp=stamp))
            truth = truth_state(start, at, measured)
            z = np.array([[truth[0]], [truth[2]], [50.0]]) + rng.normal(0, NOISE, (3, 1))
            detections.add(
                Detection(z, timestamp=stamp, measurement_model=SENSOR, metadata={"measured": measured})
            )
        scans.append((stamp, detections))
    return paths, scans


class MeasurementTime:
    """Tracker B: update at the measurement time, then report the estimate at the arrival time."""

    def __init__(self, tracker, predictor):
        self.tracker, self.predictor = tracker, predictor

    def update_tracker(self, time, detections):
        measured = {}
        for d in detections:
            stamp = START + timedelta(seconds=d.metadata["measured"])
            measured[Detection(d.state_vector, timestamp=stamp, measurement_model=d.measurement_model)] = d
        then = next(iter(measured)).timestamp if measured else time
        _, tracks = self.tracker.update_tracker(then, set(measured))
        out = set()
        for track in tracks:
            state = track.state
            if state.timestamp != then or not isinstance(state, GaussianStateUpdate):
                out.add(track)
                continue
            hypothesis = state.hypothesis
            now = self.predictor.predict(state, timestamp=time)
            reported = GaussianStateUpdate(
                now.state_vector,
                now.covar,
                SingleHypothesis(
                    hypothesis.prediction, measured[hypothesis.measurement], hypothesis.measurement_prediction
                ),
                timestamp=time,
            )
            out.add(Track([reported], id=track.id))
        return time, out


def build(scans, wrap=False):
    motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(Q) for _ in range(3)])
    prior = GaussianState([0, 0, 0, 0, 50, 0], np.diag([5000, 150, 5000, 150, 60, 5]) ** 2, timestamp=START)
    predictor, updater = ExtendedKalmanPredictor(motion), ExtendedKalmanUpdater(SENSOR)
    associator = GNNWith2DAssignment(DistanceHypothesiser(predictor, updater, Mahalanobis(), missed_distance=15.0))
    deleter = UpdateTimeDeleter(timedelta(seconds=5))
    initiator = MultiMeasurementInitiator(prior, deleter, associator, updater, measurement_model=SENSOR, min_points=3)
    tracker = MultiTargetTracker(initiator, deleter, Scripted(scans), associator, updater)
    return MeasurementTime(tracker, predictor) if wrap else tracker


def latency(seed=SEED, jitter=JITTER):
    """Return tracker A, the truth paths and tracker B on one scripted detector."""
    paths, scans = scenario(seed, jitter)
    a, b = build(scans), build([], wrap=True)
    return a, paths, b


def packets(jitter=JITTER):
    a, truth, b = latency(jitter=jitter)
    return [p for p, _, _ in _frames(a, truth, b, truth_gate=GATE, gospa=(GATE, 1.0), extensions=True, detections=True)]


def summary(frame, side):
    """One scan of one tracker: alerting tracks, mean NIS, and mean position error and NEES against truth."""
    part = (frame.pair or [frame])[side]
    rows = part.tracks
    nis = [r.nis for r in rows if not np.isnan(r.nis)]
    scored = [(r, t) for r, t in zip(rows, part.truth or []) if t is not None and not np.isnan(r.nees)]
    errors = [float(np.linalg.norm(np.array(r.mean[::2]) - np.array(t[::2]))) for r, t in scored]
    speeds = [float(np.hypot(t[1], t[3])) for _, t in scored]
    return {
        "alerts": sum(r.flags & 1 for r in rows),
        "tracks": len(rows),
        "scored": len(scored),
        "nis": float(np.mean(nis)) if nis else float("nan"),
        "error": float(np.mean(errors)) if errors else float("nan"),
        "nees": float(np.mean([r.nees for r, _ in scored])) if scored else float("nan"),
        "speed": float(np.mean(speeds)) if speeds else float("nan"),
    }


def phases():
    """Index ranges of the straight legs (after a start-up of STARTUP seconds) and of the manoeuvres."""
    first, speed_up, slow_down, last = LEGS[0], LEGS[1], LEGS[2], LEGS[2] + 30.0
    index = lambda seconds: int(round(seconds / STEP))  # noqa: E731
    return {
        "straight": [range(index(STARTUP), index(first)), range(index(slow_down + 10.0), index(last))],
        "manoeuvre": [range(index(first), index(slow_down))],
        "speed": index(speed_up),
    }


def analysis(frames):
    """The numbers the story quotes, all read from the decoded frames."""
    sums = {side: [summary(f, side) for f in frames] for side in (0, 1)}
    where = phases()

    def over(indices, side):
        rows = [sums[side][i] for r in indices for i in r if sums[side][i]["scored"]]
        every = [sums[side][i] for r in indices for i in r]
        return {
            "alerts": sum(s["alerts"] for s in every),
            "scans": len(rows),
            "nis": float(np.mean([s["nis"] for s in every if not np.isnan(s["nis"])])),
            "error": float(np.mean([s["error"] for s in rows])),
            "nees": float(np.mean([s["nees"] for s in rows])),
            "worst": max(s["error"] for s in rows),
        }

    out = {"sums": sums, "speed_up": where["speed"], "tracks": max(s["tracks"] for s in sums[0])}
    for side, key in enumerate("ab"):
        out[key] = {
            "straight": over(where["straight"], side),
            "manoeuvre": over(where["manoeuvre"], side),
            "alerts": sum(s["alerts"] for s in sums[side]),
        }
    start = where["manoeuvre"][0].start
    out["start"] = start
    out["first"] = next((i for i in range(start, len(frames)) if sums[0][i]["alerts"]), start)
    out["peak"] = max(
        (i for r in where["manoeuvre"] for i in r if sums[0][i]["scored"]), key=lambda i: sums[0][i]["error"]
    )
    out["gap"] = max(abs(out["a"]["straight"]["error"] - out["b"]["straight"]["error"]), 0.0)
    out["lag"] = DELAY * SLOW
    points = np.array([t[::2] for f in frames for t in (f.pair[0].truth or []) if t is not None])
    out["extent"] = float(max(np.ptp(points[:, 0]), np.ptp(points[:, 1])))
    return out


def story(frames):
    info = analysis(frames)
    t = [f.time for f in frames]
    a, b, first, peak = info["a"], info["b"], info["first"], info["peak"]
    scan = phases()["straight"][0][-1]
    sa, sb = info["sums"][0][first], info["sums"][1][first]
    pa, pb = info["sums"][0][peak], info["sums"][1][peak]
    return {
        "title": "Find the bug: late timestamps",
        "question": (
            "Both trackers read the same detections with the same filter. Why does the one stamped "
            "with arrival time go wrong only when the targets speed up?"
        ),
        "captions": [
            {
                "time": t[scan],
                "tracker": "a",
                "text": (
                    f"Straight legs at {SLOW:g} m/s: both look fine. A raises {a['straight']['alerts']} alerts and B "
                    f"{b['straight']['alerts']}, and their mean position errors, {a['straight']['error']:.1f} m and "
                    f"{b['straight']['error']:.1f} m, are {info['gap']:.1f} m apart. The delay moves a target "
                    f"{DELAY:g} s x {SLOW:g} m/s = {info['lag']:g} m."
                ),
            },
            {
                "time": t[info["start"]],
                "tracker": "a",
                "text": (
                    f"From {t[info['start']]:.1f} s the targets speed up to {FAST:g} m/s and turn. Each scan reaches the "
                    f"trackers about {DELAY * 1000:.0f} ms after it was measured. A stamps it with the time it arrived, so it "
                    "puts every target where it was a moment ago."
                ),
            },
            {
                "time": t[first],
                "tracker": "a",
                "text": (
                    f"At {t[first]:.1f} s tracker A first alerts: {sa['alerts']} of {sa['tracks']} tracks show amber ANIS. "
                    f"At {sa['speed']:.0f} m/s, {JITTER:g} s of timing error is {JITTER * sa['speed']:.0f} m, more than the "
                    f"{NOISE:g} m detection noise, so its measurements land outside what it predicted."
                ),
            },
            {
                "time": t[first],
                "tracker": "b",
                "text": (
                    f"The same scan on tracker B: {sb['alerts'] or 'none'} of {sb['tracks']} tracks alerting. B updates at the "
                    "time each scan was measured, so a late scan is not an error. A and B are the same filter."
                ),
            },
            {
                "time": t[peak],
                "tracker": "a",
                "text": (
                    f"At {pa['speed']:.0f} m/s A's tracks are {pa['error']:.0f} m from truth and B's {pb['error']:.0f} m, in a "
                    f"picture {info['extent'] / 1000:.0f} km across: the position view alone barely shows it. NEES, the error "
                    f"against truth in the filter's own terms, is {pa['nees']:.0f} for A and {pb['nees']:.0f} for B."
                ),
            },
            {
                "time": t[-1],
                "tracker": "a",
                "text": (
                    f"Over the recording A raised {a['alerts']} alerts and B {b['alerts']}. Stamping data with its arrival "
                    "time instead of its measurement time is a common fault in fielded systems. It stays hidden while "
                    "targets are slow and straight."
                ),
            },
        ],
    }


def build_recording():
    """Return the bytes of examples/latency.ssr."""
    raw = packets()
    frames = [decode_message(p) for p in raw]
    metadata = {
        "format_version": 2,
        "scenario": f"{NAMES[0]} vs {NAMES[1]}",
        "filters": NAMES,
        "comparison": "trackers",
        "seed": SEED,
        "rate_hz": round(1 / STEP),
        "frame_count": len(raw),
        "truth_gate_m": GATE,
        "gospa": {"cutoff_m": GATE, "order": 1, "alpha": 2},
        "detections": {"max_per_scan": MAX_DETECTIONS},
    }
    return pack_recording(raw, metadata, story=story(frames))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", action="store_true")
    if parser.parse_args().record:
        Path(__file__).with_name("latency.ssr").write_bytes(build_recording())
    else:
        from stonesoup_webgpu import monitor

        frames = [decode_message(p) for p in packets()]
        a, truth, b = latency()
        monitor(
            a, compare=b, truths=truth, name=NAMES[0], compare_name=NAMES[1], truth_gate=GATE,
            rate_hz=round(1 / STEP), extensions=True, detections=True, story=story(frames),
        )
