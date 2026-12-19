"""Three targets fly straight, then make a sustained turn that one tracker's model does not expect.

Each target flies at 100 m/s for 30 s, turns left at 3 degrees per second for 30 s (a 90 degree turn at a
constant speed, which needs about 5.2 m/s^2 of sideways acceleration) and then flies straight again. The
detector is scripted from a fixed seed, so both trackers read the same detections: 8 m position noise and no
clutter. Both trackers are a GNN tracker with an extended Kalman filter on a [x, vx, y, vy, z, vz] state:

* Tracker A, "Constant velocity", assumes targets hold their velocity (acceleration noise q = 0.05). In the
  straight legs that is right. In the turn it is overconfident: its uncertainty stays small while the targets
  move away from its prediction, so it raises ANIS alerts and its NEES (error against truth measured in the
  tracker's own uncertainty) climbs far above its upper bound.
* Tracker B, "Turn-aware", is the same filter with the acceleration noise raised to q = 25, which allows
  for the targets changing velocity. Its predicted uncertainty grows enough to cover a turn, so it raises
  no ANIS alerts and its mean NEES stays near its bounds.

B is not an IMM or a constant-turn filter, for two reasons. The viewer's wire format carries one Gaussian
per track with a [x, vx, y, vy] or [x, vx, y, vy, z, vz] state, so a constant-turn state with a turn-rate
term (5 or 7 dimensions) and an IMM's Gaussian mixture cannot be sent through `monitor()`. And a constant-turn
filter with a known turn rate would be told the answer. B instead keeps the linear model and adapts the
process noise, which is the usual cheap way to follow a manoeuvre, at the price of a looser estimate in the
straight legs (B's NEES sits below its lower bound there).

Run `python examples/manoeuvre.py` to watch it, or `--record` to regenerate examples/manoeuvre.ssr. The
file is reproduced byte for byte on the platform that wrote it (Windows); other platforms' LAPACK rounding
changes low bits and, once A has lost its tracks in the turn, which detections it uses, so there the layout
and the A-versus-B result are the same but not every byte. `build_recording()` returns the file's bytes,
and `analysis()` the numbers its story quotes.
"""

import argparse
import struct
import sys
from datetime import timedelta
from pathlib import Path

import numpy as np
from scipy.stats import chi2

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
from stonesoup.types.state import GaussianState  # noqa: E402
from stonesoup.updater.kalman import ExtendedKalmanUpdater  # noqa: E402
from stonesoup_webgpu.detections import MAX_DETECTIONS  # noqa: E402
from stonesoup_webgpu.monitor import _frames  # noqa: E402
from stonesoup_webgpu.reader import decode_message  # noqa: E402
from stonesoup_webgpu_codec import pack_recording  # noqa: E402

SEED = 11
STEP = 0.5  # seconds between scans
STEPS = 180
NOISE = 8.0  # metres of position noise in each detection
SPEED = 100.0  # metres per second
TURN_RATE = 3.0  # degrees per second, to the left
TURN_START = 30.0  # seconds
TURN_END = 60.0
GATE = 100.0  # truth gate and GOSPA cut-off in metres
Q_A, Q_B = 0.05, 25.0  # acceleration noise of the constant-velocity and turn-aware filters
NAMES = ["Constant velocity", "Turn-aware"]
# (east, north) in metres and heading in degrees from east at t = 0: three targets fanned out.
STARTS = [(-1500.0, -2500.0, 60.0), (0.0, -3000.0, 90.0), (1500.0, -2500.0, 120.0)]


def position(start, t):
    """Truth (east, north, heading) at t seconds: straight, a constant-rate left turn, straight."""
    x, y, heading = start[0], start[1], np.radians(start[2])
    omega = np.radians(TURN_RATE)
    straight = min(t, TURN_START)
    x += SPEED * np.cos(heading) * straight
    y += SPEED * np.sin(heading) * straight
    turning = float(np.clip(t, TURN_START, TURN_END) - TURN_START)
    if turning:
        x += SPEED / omega * (np.sin(heading + omega * turning) - np.sin(heading))
        y -= SPEED / omega * (np.cos(heading + omega * turning) - np.cos(heading))
    heading += omega * turning
    after = max(t - TURN_END, 0.0)
    return x + SPEED * np.cos(heading) * after, y + SPEED * np.sin(heading) * after, heading


def scenario(seed=SEED):
    rng = np.random.default_rng(seed)
    paths = [GroundTruthPath() for _ in STARTS]
    scans = []
    for step in range(STEPS):
        t = step * STEP
        stamp = START + timedelta(seconds=t)
        detections = set()
        for path, start in zip(paths, STARTS):
            x, y, heading = position(start, t)
            path.append(
                GroundTruthState(
                    [x, SPEED * np.cos(heading), y, SPEED * np.sin(heading), 50.0, 0.0], timestamp=stamp
                )
            )
            z = np.array([[x], [y], [50.0]]) + rng.normal(0, NOISE, (3, 1))
            detections.add(Detection(z, timestamp=stamp, measurement_model=SENSOR))
        scans.append((stamp, detections))
    return paths, scans


def build(scans, q):
    motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(q) for _ in range(3)])
    prior = GaussianState([0, 0, 0, 0, 50, 0], np.diag([5000, 150, 5000, 150, 60, 5]) ** 2, timestamp=START)
    predictor, updater = ExtendedKalmanPredictor(motion), ExtendedKalmanUpdater(SENSOR)
    associator = GNNWith2DAssignment(DistanceHypothesiser(predictor, updater, Mahalanobis(), missed_distance=15.0))
    deleter = UpdateTimeDeleter(timedelta(seconds=5))
    initiator = MultiMeasurementInitiator(prior, deleter, associator, updater, measurement_model=SENSOR, min_points=3)
    return MultiTargetTracker(initiator, deleter, Scripted(scans), associator, updater)


def manoeuvre(seed=SEED):
    """Return tracker A, the truth paths and tracker B on one scripted detector."""
    paths, scans = scenario(seed)
    return build(scans, Q_A), paths, build(scans, Q_B)


def packets():
    a, truth, b = manoeuvre()
    return [p for p, _, _ in _frames(a, truth, b, truth_gate=GATE, gospa=(GATE, 1.0), extensions=True, detections=True)]


def summary(frame, side):
    """(alerting tracks, tracks scored against truth, their mean NEES, lower and upper bound of that mean)."""
    rows = (frame.pair or [frame])[side].tracks
    scored = [r.nees for r in rows if not np.isnan(r.nees) and r.state_dim == r.truth_dim]
    if not scored:
        return sum(r.flags & 1 for r in rows), 0, float("nan"), float("nan"), float("nan")
    n, dof = len(scored), 6 * len(scored)
    low, high = (chi2.ppf(p, dof) / n for p in (0.025, 0.975))
    return sum(r.flags & 1 for r in rows), n, float(np.mean(scored)), float(low), float(high)


def analysis(frames):
    """The numbers the story quotes, all read from the decoded frames."""
    times = [f.time for f in frames]
    turn = [i for i, t in enumerate(times) if TURN_START <= t <= TURN_END]
    start = turn[0]
    sums = {side: [summary(frames[i], side) for i in range(len(frames))] for side in (0, 1)}
    first = next(i for i in range(start, len(frames)) if sums[0][i][0])
    last = max(i for i in range(len(frames)) if sums[0][i][0])
    out = {"start": start, "first": first, "last": last, "recovered": min(last + 1, len(frames) - 1)}
    for side, key in enumerate("ab"):
        rows = [sums[side][i] for i in turn]
        scored = [r for r in rows if r[1]]
        out[key] = {
            "alert_frames": sum(1 for r in rows if r[0]),
            "alerts": sum(r[0] for r in rows),
            "mean_nees": float(np.mean([r[2] for r in scored])),
            "in_bounds": sum(1 for r in scored if r[3] <= r[2] <= r[4]),
            "scored_frames": len(scored),
            "peak_nees": max(r[2] for r in scored),
        }
    out["sums"] = sums
    out["tracks"] = max(s[1] for s in sums[0])
    return out


def story(frames):
    info = analysis(frames)
    t = [f.time for f in frames]
    start, first, rec = info["start"], info["first"], info["recovered"]
    sa, sb = info["sums"][0][first], info["sums"][1][first]
    a, b = info["a"], info["b"]
    n = info["tracks"]
    return {
        "title": "A turn the tracker does not expect",
        "question": (
            "Both trackers read the same detections. Why does the one that assumes a straight line "
            "claim to be sure while it is wrong?"
        ),
        "captions": [
            {
                "time": t[start],
                "tracker": "a",
                "text": (
                    f"At {t[start]:g} s all {n} targets start a left turn of {TURN_RATE:g} degrees per second, "
                    "after flying straight. Tracker A assumes every target keeps its velocity."
                ),
            },
            {
                "time": t[first],
                "tracker": "a",
                "text": (
                    f"At {t[first]:g} s tracker A first raises an alert: {sa[0]} of {sa[1]} tracks show amber ANIS. "
                    f"Its mean NEES (error against truth) is {sa[2]:.0f}, but it only expected up to {sa[4]:.1f}. "
                    "It is overconfident: the targets are outside the area it said they would be in."
                ),
            },
            {
                "time": t[first],
                "tracker": "b",
                "text": (
                    f"The same moment on tracker B, which sees the same detections but allows for turns: "
                    f"{sb[0] or 'none'} of {sb[1]} tracks alerting, mean NEES {sb[2]:.1f} against a range of {sb[3]:.1f} to {sb[4]:.1f}. "
                    "Its uncertainty is wide enough to contain the targets."
                ),
            },
            {
                "time": t[rec - 1],
                "tracker": "a",
                "text": (
                    f"A's last alert is at {t[rec - 1]:g} s, {t[rec - 1] - TURN_END:g} s after the turn ends "
                    f"at {TURN_END:g} s: its estimates take that long to settle. Over the turn A had {a['alerts']} alerting track-scans and B {b['alerts']}; "
                    f"B's mean NEES was inside its bounds in {b['in_bounds']} of {b['scored_frames']} scans, "
                    f"A's in {a['in_bounds']}."
                ),
            },
        ],
    }


def build_recording():
    """Return the bytes of examples/manoeuvre.ssr."""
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
        Path(__file__).with_name("manoeuvre.ssr").write_bytes(build_recording())
    else:
        from stonesoup_webgpu import monitor

        frames = [decode_message(p) for p in packets()]
        a, truth, b = manoeuvre()
        monitor(
            a, compare=b, truths=truth, name=NAMES[0], compare_name=NAMES[1], truth_gate=GATE,
            rate_hz=round(1 / STEP), extensions=True, detections=True, story=story(frames),
        )
