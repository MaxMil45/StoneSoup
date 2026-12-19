"""A vehicle drives into a tunnel, turns inside it, and two trackers deal with 15 s of no measurements.

Two vehicles follow a road (drawn as an overlay) at 15 m/s, the second one OFFSET seconds behind the first. The
sensor is GNSS-like: a detection is the vehicle's position with 4 m noise on each axis, once every 0.5 s. A
tunnel stretches along 225 m of the road, so a vehicle inside it is not detected for exactly 15 s. Inside the
tunnel the road runs straight for 75 m, turns left through 90 degrees (radius 60 m) and runs straight again. The
detector is scripted from a fixed seed and sends an empty scan while nothing is detected, so both trackers read the
same detections. Both are a GNN tracker with the same extended Kalman filter on a [x, vx, y, vy, z, vz] state
(constant velocity, acceleration noise q = 8) and the same gate. They differ only in when they delete a track:

* Tracker A, "Deletes after 3 s", deletes a track that has had no detection for 3 s. Its tracks vanish inside the
  tunnel, and when the vehicle comes out a new track starts with a new ID.
* Tracker B, "Coasts through gaps", keeps a track for 30 s without detections. Each scan it only predicts
  ("coasts"): the position moves on at the last velocity and the uncertainty grows, because every second of
  not knowing how the vehicle accelerated adds to it. When the detections return, the track is still inside
  its gate and keeps its ID.

The tunnel turn matters: the filter predicts a straight line, so the vehicle comes out about 150 m from where the
prediction put it. B's covariance has to be large enough to still contain it, which is what q = 8 gives. The
script was written from measurements of that, and `analysis()` reads every number the story quotes from the
decoded recording.

Run `python examples/dropout.py` to watch it, or `--record` to regenerate examples/dropout.ssr. The file is
reproduced byte for byte on the platform that wrote it (Windows). Elsewhere LAPACK rounding changes low bits, so the
layout and the A-versus-B result are the same but not every byte. `build_recording()` returns the file's bytes.
"""

import argparse
import sys
from datetime import timedelta
from pathlib import Path

import numpy as np
from scipy.stats import chi2

sys.path.insert(0, str(Path(__file__).resolve().parent))

from crossing import START, Scripted  # noqa: E402
from stonesoup.dataassociator.neighbour import GNNWith2DAssignment  # noqa: E402
from stonesoup.deleter.time import UpdateTimeDeleter  # noqa: E402
from stonesoup.hypothesiser.distance import DistanceHypothesiser  # noqa: E402
from stonesoup.initiator.simple import MultiMeasurementInitiator  # noqa: E402
from stonesoup.measures import Mahalanobis  # noqa: E402
from stonesoup.models.measurement.linear import LinearGaussian  # noqa: E402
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

SEED = 31
STEP = 0.5  # seconds between scans
STEPS = 112
NOISE = 4.0  # metres of position noise on each axis of a detection
SPEED = 15.0  # metres per second
OFFSETS = (0.0, 8.0)  # seconds after the start at which each vehicle sets off
APPROACH = 300.0  # metres of road before the tunnel
STRAIGHT, RADIUS = 75.0, 60.0  # metres of straight road, then the radius of the 90 degree left turn, in the tunnel
TUNNEL = 225.0  # metres: 15 s at 15 m/s
AFTER = 300.0  # metres of road after the tunnel
GAP = TUNNEL / SPEED  # seconds without detections
ARC = np.pi / 2 * RADIUS  # metres of road in the turn
GATE = 200.0  # truth gate and GOSPA cut-off in metres: wide enough to keep matching B's prediction through the turn
Q = 8.0  # acceleration noise of both filters
MISSED = 15.0  # a detection farther than this Mahalanobis distance from a track does not match it
DELETE_A, DELETE_B = 3.0, 30.0  # seconds without a detection before a track is deleted
NAMES = ["Deletes after 3 s", "Coasts through gaps"]
SENSOR = LinearGaussian(6, [0, 2, 4], np.eye(3) * NOISE**2)


class Gnss(Scripted):
    @property
    def measurement_model(self):
        return SENSOR


def road(s):
    """(east, north, heading in radians) of the road at s metres from its start (-APPROACH, 0), heading east."""
    if s <= APPROACH + STRAIGHT:
        return -APPROACH + s, 0.0, 0.0
    along = s - APPROACH - STRAIGHT
    if along <= ARC:
        angle = along / RADIUS
        return STRAIGHT + RADIUS * np.sin(angle), RADIUS * (1 - np.cos(angle)), angle
    rest = along - ARC
    return STRAIGHT + RADIUS, RADIUS + rest, np.pi / 2


def vehicle(k, seconds):
    """[x, vx, y, vy, z, vz] of vehicle k, or None before it sets off."""
    s = SPEED * (seconds - OFFSETS[k])
    if s < 0:
        return None
    x, y, heading = road(s)
    return [x, SPEED * np.cos(heading), y, SPEED * np.sin(heading), 0.0, 0.0]


def in_tunnel(s):
    return APPROACH < s < APPROACH + TUNNEL


def window(k):
    """Seconds at which vehicle k's last detection before the tunnel and first one after it are made."""
    return OFFSETS[k] + APPROACH / SPEED, OFFSETS[k] + (APPROACH + TUNNEL) / SPEED


def overlays():
    """Road, tunnel and road again as lines in metres east and north of the scene origin."""

    def line(a, b):
        return [[round(float(v), 1) for v in road(s)[:2]] for s in np.linspace(a, b, max(2, int((b - a) / 10) + 1))]

    end = APPROACH + TUNNEL + AFTER
    return [
        {"kind": "road", "name": "Road", "points_enu_m": line(0.0, APPROACH)},
        {"kind": "line", "name": "Tunnel: no signal", "points_enu_m": line(APPROACH, APPROACH + TUNNEL)},
        {"kind": "road", "points_enu_m": line(APPROACH + TUNNEL, end)},
    ]


def scenario(seed=SEED):
    rng = np.random.default_rng(seed)
    paths = [GroundTruthPath() for _ in OFFSETS]
    scans = []
    for step in range(STEPS):
        seconds = step * STEP
        stamp = START + timedelta(seconds=seconds)
        detections = set()
        for k, path in enumerate(paths):
            truth = vehicle(k, seconds)
            if truth is None:
                continue
            path.append(GroundTruthState(truth, timestamp=stamp))
            noise = rng.normal(0, NOISE, (3, 1))  # drawn for every vehicle and scan, so the gap changes nothing else
            if not in_tunnel(SPEED * (seconds - OFFSETS[k])):
                z = np.array([[truth[0]], [truth[2]], [truth[4]]]) + noise
                detections.add(Detection(z, timestamp=stamp, measurement_model=SENSOR))
        scans.append((stamp, detections))
    return paths, scans


def build(scans, delete):
    motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(Q) for _ in range(3)])
    prior = GaussianState([0, 0, 0, 0, 0, 0], np.diag([50, 15, 50, 15, 20, 3]) ** 2, timestamp=START)
    predictor, updater = ExtendedKalmanPredictor(motion), ExtendedKalmanUpdater(SENSOR)
    associator = GNNWith2DAssignment(DistanceHypothesiser(predictor, updater, Mahalanobis(), missed_distance=MISSED))
    deleter = UpdateTimeDeleter(timedelta(seconds=delete))
    initiator = MultiMeasurementInitiator(prior, deleter, associator, updater, measurement_model=SENSOR, min_points=3)
    return MultiTargetTracker(initiator, deleter, Gnss(scans), associator, updater)


def dropout(seed=SEED):
    """Return tracker A, the truth paths and tracker B on one scripted detector."""
    paths, scans = scenario(seed)
    return build(scans, DELETE_A), paths, build(scans, DELETE_B)


def packets():
    a, truth, b = dropout()
    return [
        p
        for p, _, _ in _frames(
            a, truth, b, truth_gate=GATE, coast=True, gospa=(GATE, 1.0), extensions=True, detections=True
        )
    ]


def index(seconds):
    return int(round(seconds / STEP))


def nearest(rows, k, seconds):
    """The row whose position is closest to vehicle k's truth at that time."""
    truth = np.array(vehicle(k, seconds))[::2]
    return min(rows, key=lambda r: np.linalg.norm(np.array(r.mean[::2]) - truth)) if rows else None


def own(frame, side, key):
    return next((r for r in frame.pair[side].tracks if r.id == key), None)


def analysis(frames):
    """The numbers the story quotes, all read from the decoded frames, per vehicle."""
    times = [f.time for f in frames]
    chi = float(chi2.ppf(0.95, 2))
    out = {"times": times, "chi": chi, "vehicles": []}
    for k in range(len(OFFSETS)):
        entry, leave = window(k)
        turn = (entry + STRAIGHT / SPEED, entry + (STRAIGHT + ARC) / SPEED)
        v = {"enter": entry, "leave": leave, "turn": turn}
        first, last = index(entry), index(leave)
        for side, key in enumerate("ab"):
            before = nearest(frames[first].pair[side].tracks, k, entry)
            after = nearest(frames[index(leave + 3.0)].pair[side].tracks, k, leave + 3.0)
            v[key] = {"before": before.id, "after": after.id}
        a, b = v["a"], v["b"]
        gone = next(i for i in range(first + 1, last) if own(frames[i], 0, a["before"]) is None)
        a["gone"] = times[gone]
        a["coast"] = times[gone] - entry
        a["new"] = next(i for i in range(last, len(frames)) if own(frames[i], 0, a["after"]) is not None)
        rows = [own(frames[i], 1, b["before"]) for i in range(first + 1, last)]
        covars = []
        for i, r in zip(range(first + 1, last), rows):
            truth = np.array(vehicle(k, times[i]))[::2]
            error = np.array([r.mean[0] - truth[0], r.mean[2] - truth[1]])
            block = np.array([[r.cov[0], r.cov[1]], [r.cov[1], r.cov[3]]])
            covars.append(
                {
                    "frame": i,
                    "coasting": bool(r.flags & 2),
                    "trace": float(r.cov[0] + r.cov[3]),
                    "sd": float(np.sqrt((r.cov[0] + r.cov[3]) / 2)),
                    "error": float(np.hypot(*error)),
                    "mahalanobis": float(error @ np.linalg.solve(block, error)),
                }
            )
        b["gap"] = covars
        b["growing"] = all(y["trace"] > x["trace"] for x, y in zip(covars, covars[1:]))
        b["coasting"] = all(c["coasting"] for c in covars)
        b["inside"] = all(c["mahalanobis"] <= chi for c in covars)
        b["worst"] = max(covars, key=lambda c: c["mahalanobis"])
        b["farthest"] = max(covars, key=lambda c: c["error"])
        mid = entry + (STRAIGHT + ARC / 2) / SPEED
        b["mid"] = min(covars, key=lambda c: abs(times[c["frame"]] - mid))
        b["start"] = covars[0]
        b["end"] = covars[-1]
        before_row = own(frames[first], 1, b["before"])
        b["sd_before"] = float(np.sqrt((before_row.cov[0] + before_row.cov[3]) / 2))
        row = own(frames[last], 1, b["before"])
        b["back"] = {
            "coasting": bool(row.flags & 2),
            "nis": float(row.nis),
            "sd": float(np.sqrt((row.cov[0] + row.cov[3]) / 2)),
        }
        b["same"] = b["before"] == b["after"] and all(
            own(frames[i], 1, b["before"]) is not None for i in range(first, len(frames) - 1)
        )
        out["vehicles"].append(v)
    out["switches"] = [sum(f.pair[side].scene.switches for f in frames) for side in (0, 1)]
    out["tracks"] = [max(len(f.pair[side].tracks) for f in frames) for side in (0, 1)]
    out["new"] = [min(v["a"]["new"] for v in out["vehicles"])]
    return out


def story(frames):
    info = analysis(frames)
    t = info["times"]
    one = info["vehicles"][0]
    a, b = one["a"], one["b"]
    early = b["gap"][3]  # two scans in, 1.5 s after the last detection
    mid, end = b["mid"], b["end"]
    switch = t[a["new"]] - one["leave"]
    return {
        "title": "GPS dropout: predicting blind",
        "question": (
            f"A vehicle drives into a tunnel and turns inside it, and the sensor sees nothing for {GAP:g} s. "
            "What should a tracker do while it cannot see?"
        ),
        "captions": [
            {
                "time": one["enter"],
                "text": (
                    f"Two vehicles follow the road, {OFFSETS[1]:g} s apart. A GNSS-like sensor reports each position to about "
                    f"{NOISE:g} m every {STEP:g} s. At {one['enter']:g} s the first one enters the tunnel and its detections "
                    f"stop for {GAP:g} s. Both trackers read the same detections."
                ),
            },
            {
                "time": t[early["frame"]],
                "tracker": "b",
                "track": b["before"],
                "text": (
                    "No measurement: predicting. B moves its track on at the last velocity (coasting). Its uncertainty grows "
                    f"because each second without data adds doubt about how the vehicle moved: {b['sd_before']:.1f} m (one "
                    f"standard deviation) before the tunnel, {early['sd']:.1f} m now."
                ),
            },
            {
                "time": a["gone"],
                "tracker": "a",
                "text": (
                    f"A deletes its track: this is the first scan more than {DELETE_A:g} s after the last detection "
                    f"({a['coast']:g} s). As far as A knows there is no vehicle here now. B keeps its track."
                ),
            },
            {
                "time": t[mid["frame"]],
                "tracker": "b",
                "track": b["before"],
                "text": (
                    f"The road turns left inside the tunnel and nothing sees it. B predicts straight on, so its estimate is "
                    f"{mid['error']:.0f} m from the truth, but its uncertainty is {mid['sd']:.0f} m (one standard deviation). "
                    f"The truth is inside its 95% ellipse on all {len(b['gap'])} scans of the gap (worst "
                    f"{b['worst']['mahalanobis']:.1f} against a limit of {info['chi']:.2f})."
                ),
            },
            {
                "time": one["leave"],
                "tracker": "b",
                "track": b["before"],
                "text": (
                    f"The vehicle comes out at {one['leave']:g} s. After {GAP:g} s of predicting B's estimate is {end['error']:.0f} m "
                    f"off and its uncertainty {end['sd']:.0f} m. The detection falls inside its gate, the track keeps its "
                    f"ID, T-{b['before']:02d}, and the uncertainty drops to {b['back']['sd']:.1f} m."
                ),
            },
            {
                "time": t[a["new"]],
                "tracker": "a",
                "track": a["after"],
                "text": (
                    f"A starts a new track, T-{a['after']:02d}, {switch:g} s after the vehicle came out, once it has seen "
                    f"3 detections. It is the same vehicle with a new ID, which the viewer counts as an ID switch "
                    f"(SM01). Over the recording A has {info['switches'][0]} ID switches and B {info['switches'][1]}."
                ),
            },
        ],
    }


def build_recording():
    """Return the bytes of examples/dropout.ssr."""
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
    return pack_recording(raw, metadata, story=story(frames), overlays=overlays())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", action="store_true")
    if parser.parse_args().record:
        Path(__file__).with_name("dropout.ssr").write_bytes(build_recording())
    else:
        from stonesoup_webgpu import monitor

        frames = [decode_message(p) for p in packets()]
        a, truth, b = dropout()
        monitor(
            a, compare=b, truths=truth, name=NAMES[0], compare_name=NAMES[1], truth_gate=GATE,
            rate_hz=round(1 / STEP), extensions=True, detections=True, overlays=overlays(), story=story(frames),
        )
