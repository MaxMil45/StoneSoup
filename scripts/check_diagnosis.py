"""Seeded Stone Soup trials. Run with --tune for development, without for held-out seeds.

After 25 matched scans, score every alert for 30 scans. One trial per scenario and
seed. Any incorrect cause or turn direction on any track makes the trial wrong.
A mixed trial can identify either contributor. Multi means both were named on
different rows. Unclear means at least one alert and no named cause.
"""

import sys
from collections import Counter
from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import KalmanPredictor
from stonesoup.types.detection import Detection
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.state import GaussianState
from stonesoup.updater.kalman import KalmanUpdater

from stonesoup_webgpu.diagnosis import BIAS, CLOCK, LEFT, NOISE, RIGHT
from stonesoup_webgpu.envelope import unwrap
from stonesoup_webgpu.monitor import _frames

CASES = {
    "healthy": (None, {}),
    "turn +1": (LEFT, dict(turn=1)),
    "turn -3": (RIGHT, dict(turn=-3)),
    "turn +6": (LEFT, dict(turn=6)),
    "shared 16m": (BIAS, dict(bias=16, n=3)),
    "shared 48m": (BIAS, dict(bias=48, n=3)),
    "shared 96m": (BIAS, dict(bias=96, n=3)),
    "single 96m": (BIAS, dict(bias=96)),
    "absorbed": (BIAS, dict(bias=48, absorbed=True)),
    "R low x4": (NOISE, dict(r=4)),
    "R low x9": (NOISE, dict(r=9)),
    "R high x4": (None, dict(r=0.25)),
    "Q low x100": (NOISE, dict(q=100)),
    "Q low x400": (NOISE, dict(q=400)),
    "turn 0.25": (LEFT, dict(turn=0.25)),
    "outlier": (None, dict(outlier=True)),
    "late 0.3 s": (CLOCK, dict(late=0.3, n=3)),
    "late 0.8 s": (CLOCK, dict(late=0.8, n=3)),
    "early 0.8 s": (CLOCK, dict(late=-0.8, n=3)),
    "late, single": (CLOCK, dict(late=0.8)),
    "turn+bias": ((LEFT, BIAS), dict(turn=3, bias=48)),
    "turn+R": ((RIGHT, NOISE), dict(turn=-3, r=4)),
}


def scenario(seed, turn=0, bias=0, n=1, absorbed=False, r=1, q=1, outlier=False, late=0):
    rng = np.random.default_rng(seed)
    motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(0.05) for _ in range(2)])
    sensor = LinearGaussian(4, [0, 2], np.eye(2) * 64)
    predictor, updater = KalmanPredictor(motion), KalmanUpdater(sensor)
    start = datetime(2026, 1, 1)
    angles = rng.uniform(0, 2 * np.pi) + np.arange(n) * 2 * np.pi / n
    truth = np.column_stack((np.arange(n) * 1000, 100 * np.cos(angles), np.zeros(n), 100 * np.sin(angles)))
    shift = np.array([0.6, 0.8]) * bias
    states = []
    for v in truth:
        initial = v.copy()
        if absorbed:
            initial[::2] += shift
        states.append(GaussianState(initial, np.zeros((4, 4)), timestamp=start))
    dt = timedelta(seconds=1)
    f = motion.matrix(time_interval=dt)
    root = np.linalg.cholesky(motion.covar(time_interval=dt))
    for tick in range(55):
        stamp = start + (tick + 1) * dt
        active = tick >= 25
        if active and turn:
            angle = np.radians(turn)
            c, s = np.cos(angle), np.sin(angle)
            truth[:, 1::2] = truth[:, 1::2] @ [[c, s], [-s, c]]
        truth = truth @ f.T + rng.normal(size=(n, 4)) @ root.T * np.sqrt(q if active else 1)
        measurements = truth[:, ::2] + rng.normal(size=(n, 2)) * 8 * np.sqrt(r if active else 1)
        if active or absorbed:
            measurements += shift
        if active:
            measurements -= truth[:, 1::2] * late
        if outlier and tick == 25:
            measurements += 100
        tracks = []
        for i, z in enumerate(measurements):
            obs = Detection(z, timestamp=stamp, measurement_model=sensor, metadata={"sensor_id": "position"})
            prior = predictor.predict(states[i], timestamp=stamp)
            states[i] = updater.update(SingleHypothesis(prior, obs))
            tracks.append(SimpleNamespace(id=i, state=states[i]))
        yield stamp, tracks


def trial(seed, params, scans=None):
    answers = set()
    frames = _frames(scenario(seed, **params), extensions=None, explain=True)
    for tick, (packet, n, _) in enumerate(frames):
        if tick < 25:
            continue
        message, blocks = unwrap(packet)
        codes = blocks.get("diag", bytes(n))
        for i, code in enumerate(codes):
            if message[21 + 128 * i] & 1:
                answers.add(code)
                if scans is not None:
                    scans[code] += 1
    return answers


def main():
    seeds = range(24) if "--tune" in sys.argv else range(1000, 1024)
    scans = Counter()
    print("case           none unclear left right bias noise clock multi wrong")
    for name, (expected, params) in CASES.items():
        counts = Counter()
        for seed in seeds:
            answers = trial(seed, params, scans)
            named = answers - {0}
            counts["wrong"] += bool(named - set(expected if isinstance(expected, tuple) else [expected]))
            counts["multi" if len(named) > 1 else next(iter(named), 0 if answers else "none")] += 1
        print(
            f"{name:14}",
            *(f"{counts[k]:5}" for k in ("none", 0, LEFT, RIGHT, BIAS, NOISE, CLOCK, "multi", "wrong")),
            flush=True,
        )
    print("Alert rows by code", dict(sorted(scans.items())))


if __name__ == "__main__":
    main()
