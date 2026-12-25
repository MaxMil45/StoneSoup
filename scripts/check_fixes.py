"""Seeded trials of try_fix(). --tune uses the development settings and seeds.

A number sets the trials per case and setting, --case NAME runs one case and -v prints every verdict.

Every run has 42 scans and goes wrong at scan 14. "viewer" takes the cause that the viewer names. The other rows
force each cause in turn, right or wrong, as a user who guesses would. The thresholds in stonesoup_webgpu/fixing.py
were fixed before the held-out settings below were first run. "wrong" counts a trial in which a change that is not
the right one was confirmed. In the cases with a late clock and no right change the scans can't tell a clock from a
shared offset, so confirming either one is wrong. A late target is reported at its true delayed position x(t - tau).
"""

import os
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from functools import lru_cache

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # The trials run side by side, on matrices of 4 by 4.

import numpy as np
from stonesoup.dataassociator.neighbour import GNNWith2DAssignment
from stonesoup.deleter.time import UpdateTimeStepsDeleter
from stonesoup.hypothesiser.distance import DistanceHypothesiser
from stonesoup.initiator.simple import MultiMeasurementInitiator
from stonesoup.measures import Mahalanobis
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.measurement.nonlinear import CartesianToBearingRange
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import ExtendedKalmanPredictor
from stonesoup.tracker.simple import MultiTargetTracker
from stonesoup.types.detection import Detection
from stonesoup.types.groundtruth import GroundTruthPath, GroundTruthState
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.state import GaussianState, State
from stonesoup.types.track import Track
from stonesoup.updater.kalman import ExtendedKalmanUpdater

from stonesoup_webgpu.fixing import CAUSES, CHANGES, EXPLAINS, HIDES, _Study

START = datetime(2026, 1, 1)
# Bearing noise (degrees, 0 for a position sensor), range or position noise (m), scan interval (s), process noise,
# speed (m/s), nearest and farthest range (m), false detections per scan (None: the tracks are known).
TUNE = [(0, 8, 1, 0.05, 100, 2000, 6000, None), (1.0, 20, 1, 0.05, 100, 3000, 10000, None), (0, 10, 1, 0.1, 80, 1000, 4000, 2)]
HELD_OUT = [
    (0, 25, 2, 0.5, 60, 3000, 9000, None),
    (0, 3, 0.5, 0.2, 20, 300, 1500, 1),
    (0.4, 6, 2, 0.3, 40, 1500, 5000, None),
    (1.6, 50, 3, 0.8, 180, 9000, 30000, None),
]
# The change that is right (None: no change is), and what goes wrong.
CASES = {
    "healthy 1": (None, dict(n=1)),
    "healthy 4": (None, {}),
    "turn 2": ("process", dict(turn=2, n=1)),
    "turn -5": ("process", dict(turn=-5, n=1)),
    "turn 4, 1 of 4": ("process", dict(turn=4, turning=1)),
    "short turn 5": ("process", dict(turn=5, n=1, until=26)),
    "Q low x100": ("process", dict(q=100)),
    "R low x4": ("measurement", dict(r=4)),
    "R low x9": ("measurement", dict(r=9)),
    "R low x9, 1": ("measurement", dict(r=9, n=1)),
    "shift 4 sd": ("shift", dict(shift=4)),
    "shift 10 sd": ("shift", dict(shift=10)),
    "bearing 4 sd": ("bearing", dict(bearing=4)),
    "bearing 10 sd": ("bearing", dict(bearing=-10)),
    "range 4 sd": ("range", dict(distance=4)),
    "range 10 sd": ("range", dict(distance=-10)),
    "late clock": ("clock", dict(late=8)),
    "outlier": (None, dict(outlier=True)),
    "late 4 sd": ("clock", dict(late=4)),
    "early 5 sd": ("clock", dict(late=-5)),
    "late, 1 target": (None, dict(late=8, n=1)),
    "late, formation": (None, dict(late=8, formation=True)),
    "late, 2 sensors": ("clock", dict(late=6, second=True)),
    "shift 10 sd, 1": ("shift", dict(shift=10, n=1)),
}


class Motion(CombinedLinearGaussianTransitionModel):
    """The scans are evenly spaced, so one matrix serves them all. This halves the time of a run."""

    @lru_cache  # noqa: B019
    def matrix(self, **kwargs):
        return super().matrix(**kwargs)

    @lru_cache  # noqa: B019
    def covar(self, **kwargs):
        return super().covar(**kwargs)


class KnownTracks:
    """A tracker that is told which target each detection comes from."""

    def __init__(self, detector, predictor, updater, priors):
        self.detector, self.predictor, self.updater = detector, predictor, updater
        self.live = [Track([prior], id=str(i)) for i, prior in enumerate(priors)]

    def update_tracker(self, time, detections):
        for detection in detections:
            track = self.live[detection.metadata["target"]]
            prediction = self.predictor.predict(track, timestamp=time)
            track.append(self.updater.update(SingleHypothesis(prediction, detection)))
        return time, set(self.live)

    def __iter__(self):
        for time, detections in self.detector:
            yield self.update_tracker(time, detections)


def scenario(
    seed, setting, n=4, turn=0, turning=None, until=42, q=1, r=1, shift=0, bearing=0, distance=0, late=0, outlier=False,
    formation=False, second=False,
):  # fmt: skip
    """A new tracker with its recorded detections, and the truth."""
    sb, sr, seconds, noise, speed, low, high, clutter = setting
    rng = np.random.default_rng(seed)
    motion = Motion([ConstantVelocity(noise)] * 2)
    polar = bool(sb)
    if polar:
        std = np.array([np.radians(sb), sr])
        sensor = CartesianToBearingRange(4, (0, 2), np.diag(std**2), translation_offset=rng.uniform(-3000, 3000, (2, 1)))
    else:
        std = np.array([sr, sr])
        sensor = LinearGaussian(4, (0, 2), np.diag(std**2))
    around = rng.uniform(0, 2 * np.pi) + 2 * np.pi * (np.arange(n) + rng.uniform(0, 0.8, n)) / n
    away = rng.uniform(low, high, n)
    course = rng.uniform(0, 2 * np.pi) + (rng.permutation(n) + rng.uniform(0, 0.8, n)) * 2 * np.pi / n
    if formation:
        course[:] = course[0]
    truth = np.column_stack([away * np.cos(around), speed * np.cos(course), away * np.sin(around), speed * np.sin(course)])
    if polar:
        truth[:, ::2] += np.asarray(sensor.translation_offset, dtype=float).ravel()
    ground = np.radians(sb) * (low + high) / 2 if polar else sr  # One standard deviation on the ground.
    initial = np.diag([2 * ground, speed / 10] * 2) ** 2
    priors = [GaussianState(rng.multivariate_normal(v, initial), initial, timestamp=START) for v in truth]
    dt = timedelta(seconds=seconds)
    f, root = motion.matrix(time_interval=dt), np.linalg.cholesky(motion.covar(time_interval=dt))
    way = rng.uniform(0, 2 * np.pi)
    if late and (turn or q != 1):
        raise ValueError("late clock simulation assumes constant velocity and constant process noise")
    at = None
    scan_ts: list[float] = []
    seen_ts: list[float] = []
    if late:
        # Simulate the continuous CV path at every scan time and every delayed or early measurement time.
        scan_ts = [round((tick + 1) * seconds, 6) for tick in range(42)]
        seen_ts = [
            round(scan_ts[tick] - late * ground / speed * ((tick % 2 == 0) if second else (tick >= 14)), 6)
            for tick in range(42)
        ]
        times = sorted({0.0, *scan_ts, *seen_ts})
        at = {0.0: truth.copy()}
        prev = 0.0
        for t in [t for t in times if t > 0.0]:
            step = timedelta(seconds=t - prev)
            f_step = motion.matrix(time_interval=step)
            r_step = np.linalg.cholesky(motion.covar(time_interval=step))
            at[t] = at[prev] @ f_step.T + rng.normal(size=truth.shape) @ r_step.T
            prev = t
        prev = 0.0
        for t in reversed([t for t in times if t < 0.0]):
            step = timedelta(seconds=prev - t)
            f_back = motion.matrix(time_interval=-step)
            q_back = f_back @ motion.covar(time_interval=step) @ f_back.T
            at[t] = at[prev] @ f_back.T + rng.normal(size=truth.shape) @ np.linalg.cholesky(q_back).T
            prev = t
    paths, scans = [GroundTruthPath() for _ in range(n)], []
    for tick in range(42):
        stamp = START + (tick + 1) * dt
        active = tick >= 14
        # With a second sensor, whose clock is right, every other scan is late from the first one on.
        sensor_id = "two" if second and tick % 2 else "one"
        if active and turn and tick < until:
            angle = np.radians(turn) * seconds
            c, s = np.cos(angle), np.sin(angle)
            some = slice(0, turning)
            truth[some, 1::2] = truth[some, 1::2] @ [[c, s], [-s, c]]
        if at is not None:
            truth = at[scan_ts[tick]]
        else:
            truth = truth @ f.T + rng.normal(size=truth.shape) @ root.T * np.sqrt(q if active else 1)
        scan = []
        for i in range(n):
            paths[i].append(GroundTruthState(truth[i].copy(), timestamp=stamp))
            seen = at[seen_ts[tick]][i].copy() if at is not None else truth[i].copy()
            if active:
                seen[::2] += shift * ground * np.array([np.cos(way), np.sin(way)])
            error = rng.normal(size=2) * std * np.sqrt(r if active else 1)
            if active and polar:
                error += std * [bearing, distance]
            if outlier and tick == 14:
                error += 10 * std
            z = sensor.function(State(seen), noise=error.reshape(-1, 1))
            scan.append(Detection(z, stamp, measurement_model=sensor, metadata={"sensor_id": sensor_id, "target": i}))
        for _ in range(rng.poisson(clutter) if clutter else 0):
            z = rng.uniform(-1.5 * high, 1.5 * high, (2, 1))
            scan.append(Detection(z, stamp, measurement_model=sensor, metadata={"sensor_id": sensor_id}))
        scans.append((stamp, scan))
    predictor, updater = ExtendedKalmanPredictor(motion), ExtendedKalmanUpdater(sensor)
    if clutter is None:
        return KnownTracks(scans, predictor, updater, priors), paths
    associator = GNNWith2DAssignment(DistanceHypothesiser(predictor, updater, Mahalanobis(), missed_distance=6))
    deleter = UpdateTimeStepsDeleter(4)
    start = GaussianState([0, 0, 0, 0], np.diag([1, speed, 1, speed]) ** 2)
    initiator = MultiMeasurementInitiator(start, deleter, associator, updater, measurement_model=sensor, min_points=4)
    return MultiTargetTracker(initiator, deleter, [(t, set(d)) for t, d in scans], associator, updater), paths


def trial(job):
    """The verdict for the cause that the viewer names, and for every cause a user could ask about."""
    name, seed, setting = job
    tracker, truths = scenario(seed, setting, **CASES[name][1])
    study = _Study(tracker, truths, dict(truth_gate=1e6))
    out = []
    for cause in (None, *CAUSES):
        if setting[0] or cause not in ("bearing", "range"):
            fix = study.judge(cause)
            out.append((cause, fix.cause, fix.verdict, fix.reason, [f"{c} pattern {c.pattern:.1f} peak {c.peak:.1g}" for c in (fix.change, *fix.rivals) if c], fix.sensor, fix.change, *fix.errors))
    return job, out


def lateness(name, setting):
    """The clock offset of a case in seconds."""
    sb, sr, _, _, speed, low, high, _ = setting
    return CASES[name][1].get("late", 0) * (np.radians(sb) * (low + high) / 2 if sb else sr) / speed


def main():
    tune = "--tune" in sys.argv
    settings = TUNE if tune else HELD_OUT
    each = next((int(a) for a in sys.argv[1:] if a.isdigit()), 1)
    only = sys.argv[sys.argv.index("--case") + 1] if "--case" in sys.argv else None
    jobs = [
        (name, (10_000 if tune else 700_000) + 100 * i + k, setting)
        for i in range(each)
        for k, (name, (right, _)) in enumerate(CASES.items())
        for setting in settings
        if only in (None, name) and (setting[0] or right not in ("bearing", "range"))
    ]
    table: dict = defaultdict(Counter)
    wrong, sizes = [], []
    with ProcessPoolExecutor(min(10, max(1, (os.cpu_count() or 2) // 2))) as pool:
        for (name, seed, setting), rows in pool.map(trial, jobs):
            for cause, found, verdict, reason, tried, sensor, change, *errors in rows:
                right = found is not None and CHANGES[found] == CASES[name][0] and sensor in (None, "one")
                kind = "viewer" if cause is None else "right" if right else "wrong"
                count = table[name, kind]
                count["trials"] += 1
                count["no alert"] += not tried
                count["explains"] += verdict == EXPLAINS
                count["hides"] += verdict == HIDES
                count["unsure"] += bool(tried) and verdict not in (EXPLAINS, HIDES)
                if verdict == EXPLAINS and not right:
                    count["wrong"] += 1
                    wrong.append((name, settings.index(setting), seed, cause, found, *tried))
                if verdict == EXPLAINS and right and found == "clock" and cause is not None:
                    sizes.append((change.size[0], change.low[0], change.high[0], lateness(name, setting)))
                if "-v" in sys.argv:
                    print(name, settings.index(setting), seed, cause, found, verdict, reason, change, *tried, *errors, sep=" | ")
    heads = ("trials", "no alert", "explains", "hides", "unsure", "wrong")
    print(f"{'case':16} {'cause':7}", *(f"{h:>8}" for h in heads))
    totals: dict = defaultdict(Counter)
    for (_, kind), count in table.items():
        totals["total", kind].update(count)
    for (name, kind), count in [*table.items(), *totals.items()]:
        print(f"{name:16} {kind:7}", *(f"{count[h]:8}" for h in heads))
    if sizes:
        size, low, high, true = np.array(sizes).T
        print(
            f"Clock offsets confirmed: {len(size)}, sign right {np.sum(size * true > 0)}, in the 95% range "
            f"{np.sum((low < true) & (true < high))}, median error {np.median(np.abs(size / true - 1)):.1%}"
        )
    print("Wrongly confirmed (case, setting, seed, cause asked for, cause, changes tried)", *wrong[:30], sep="\n")


if __name__ == "__main__":
    main()
