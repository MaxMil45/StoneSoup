"""Seeded range and bearing trials for the likely cause. --tune uses the development setting and seeds.
A number sets the trials per case and setting, and --healthy runs only the healthy cases, on other seeds.

After 25 matched scans, score every alert for 30 scans. One trial per case and seed. The thresholds in
stonesoup_webgpu/diagnosis.py were fixed before the held-out settings below were first run. Sizes are in
measurement standard deviations. "wrong" counts a trial in which any track was given a cause that is not
there, at any scan. "vague" counts trials that named only "a shared sensor offset" where the bearing or
the range was off: right, but not specific.
"""

import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
from stonesoup.models.measurement.nonlinear import CartesianToBearingRange, CartesianToElevationBearingRange
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import ExtendedKalmanPredictor, UnscentedKalmanPredictor
from stonesoup.types.detection import Detection
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.state import GaussianState, State
from stonesoup.updater.kalman import ExtendedKalmanUpdater, UnscentedKalmanUpdater

from stonesoup_webgpu.diagnosis import BEARING, BIAS, CLOCK, LEFT, NOISE, RANGE, RIGHT
from stonesoup_webgpu.envelope import unwrap
from stonesoup_webgpu.monitor import _frames

# Bearing noise (degrees), range noise (m), scan interval (s), process noise, speed (m/s), nearest and
# farthest range (m), with elevation, unscented filter.
TUNE = [(1.0, 20, 1, 0.05, 100, 3000, 10000, False, False)]
HELD_OUT = [
    (0.3, 5, 2, 0.5, 30, 1000, 4000, False, False),
    (2.0, 60, 4, 1.0, 200, 15000, 40000, False, False),
    (0.5, 15, 1, 0.2, 60, 2000, 8000, True, False),
    (1.5, 30, 2.5, 0.1, 150, 8000, 25000, False, True),
]
SIDES = (BEARING, BIAS)
CASES = {
    "healthy 1": ((), dict(n=1)),
    "healthy 4": ((), {}),
    "healthy, near": ((), dict(near=True)),
    "bearing 3 sd": (SIDES, dict(bearing=3)),
    "bearing 6 sd": (SIDES, dict(bearing=6)),
    "bearing -10 sd": (SIDES, dict(bearing=-10)),
    "bearing, 60 deg": (SIDES, dict(bearing=8, sector=60)),
    "bearing, 1 track": (SIDES, dict(bearing=10, n=1)),
    "range 3 sd": ((RANGE, BIAS), dict(distance=3)),
    "range 6 sd": ((RANGE, BIAS), dict(distance=6)),
    "range -10 sd": ((RANGE, BIAS), dict(distance=-10)),
    "range, 60 deg": ((RANGE, BIAS), dict(distance=8, sector=60)),
    "range, 1 track": ((RANGE, BIAS), dict(distance=10, n=1)),
    "bearing + range": ((BEARING, RANGE, BIAS), dict(bearing=8, distance=8)),
    "radar moved": ((BIAS,), dict(moved=8)),
    "late clock": ((CLOCK,), dict(late=8)),
    "early clock": ((CLOCK,), dict(late=-6)),
    "late, 60 deg": ((CLOCK,), dict(late=8, sector=60)),
    "late, 1 track": ((CLOCK,), dict(late=8, n=1)),
    "turn +1": ((LEFT,), dict(turn=1, n=1)),
    "turn -3": ((RIGHT,), dict(turn=-3, n=1)),
    "turn +6": ((LEFT,), dict(turn=6, n=1)),
    "4 turn -3": ((RIGHT,), dict(turn=-3)),
    "formation +3": ((LEFT,), dict(turn=3, formation=True)),
    "R low x4": ((NOISE,), dict(r=4)),
    "R low x9": ((NOISE,), dict(r=9)),
    "bearing R x9": ((NOISE,), dict(rb=9)),
    "Q low x100": ((NOISE,), dict(q=100)),
    "Q low x400": ((NOISE,), dict(q=400)),
    "outlier": ((), dict(outlier=True)),
}


def scenario(
    seed, setting, n=4, bearing=0, distance=0, moved=0, late=0, turn=0, r=1, rb=1, q=1,
    outlier=False, sector=360, near=False, formation=False,
):  # fmt: skip
    sb, sr, seconds, noise, speed, low, high, elevated, unscented = setting
    rng = np.random.default_rng(seed)
    dims = 3 if elevated else 2
    motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(noise)] * 2 + [ConstantVelocity(0.01)] * elevated)
    std = np.r_[np.radians([sb] * (dims - 1)), sr]
    place = rng.uniform(-5000, 5000, dims) * ([1, 1, 0][:dims])
    kind = CartesianToElevationBearingRange if elevated else CartesianToBearingRange
    sensor = kind(2 * dims, tuple(range(0, 2 * dims, 2)), np.diag(std**2), translation_offset=place.reshape(-1, 1))
    if unscented:
        predictor, updater = UnscentedKalmanPredictor(motion), UnscentedKalmanUpdater(sensor)
    else:
        predictor, updater = ExtendedKalmanPredictor(motion), ExtendedKalmanUpdater(sensor)
    around = rng.uniform(0, 2 * np.pi) + np.radians(sector) * (np.arange(n) + rng.uniform(0, 0.8, n)) / n
    away = rng.uniform(low, high, n)
    course = rng.uniform(0, 2 * np.pi) + (rng.permutation(n) + rng.uniform(0, 0.8, n)) * 2 * np.pi / n
    if formation:
        around[:], away[:], course[:] = around[0], np.linspace(away[0], away[0] + 500, n), course[0]
    truth = np.zeros((n, 2 * dims))
    truth[:, 0], truth[:, 2] = away * np.cos(around), away * np.sin(around)
    truth[:, 1], truth[:, 3] = speed * np.cos(course), speed * np.sin(course)
    if near:  # Straight past the radar at the 30th scan.
        miss = rng.uniform(0.01, 0.1, n) * low
        truth[:, 0] = -30 * seconds * truth[:, 1] - miss * np.sin(course)
        truth[:, 2] = -30 * seconds * truth[:, 3] + miss * np.cos(course)
    truth[:, 0] += place[0]
    truth[:, 2] += place[1]
    if elevated:
        truth[:, 4] = rng.uniform(200, 1500, n)
    initial = np.diag([50.0, 5] * 2 + [50.0, 1] * elevated) ** 2
    start = datetime(2026, 1, 1)
    states = [GaussianState(v + rng.multivariate_normal(np.zeros(v.size), initial), initial, timestamp=start) for v in truth]
    dt = timedelta(seconds=seconds)
    f, root = motion.matrix(time_interval=dt), np.linalg.cholesky(motion.covar(time_interval=dt))
    middle = np.radians(sb) * (low + high) / 2
    direction = rng.uniform(0, 2 * np.pi)
    for tick in range(55):
        stamp = start + (tick + 1) * dt
        active = tick >= 25
        if active and turn:
            angle = np.radians(turn) * seconds
            c, s = np.cos(angle), np.sin(angle)
            truth[:, 1:4:2] = truth[:, 1:4:2] @ [[c, s], [-s, c]]
        truth = truth @ f.T + rng.normal(size=truth.shape) @ root.T * np.sqrt(q if active else 1)
        tracks = []
        for i in range(n):
            seen = truth[i].copy()
            if active and moved:
                seen[:4:2] += moved * middle * np.array([np.cos(direction), np.sin(direction)])
            if active and late:
                seen[::2] -= seen[1::2] * late * middle / speed
            error = rng.normal(size=std.size) * std * np.sqrt(r if active else 1)
            if active:
                error[-2] = error[-2] * np.sqrt(rb) + bearing * std[-2]
                error[-1] += distance * std[-1]
            if outlier and tick == 25:
                error[-2:] += 10 * std[-2:]
            z = sensor.function(State(seen), noise=error.reshape(-1, 1))
            obs = Detection(z, timestamp=stamp, measurement_model=sensor, metadata={"sensor_id": "radar"})
            prior = predictor.predict(states[i], timestamp=stamp)
            states[i] = updater.update(SingleHypothesis(prior, obs))
            tracks.append(SimpleNamespace(id=i, state=states[i]))
        yield stamp, tracks


def trial(seed, setting, params):
    """The codes given to alerting rows after the change, with their counts."""
    rows = Counter()
    for tick, (packet, n, _) in enumerate(_frames(scenario(seed, setting, **params), extensions=None, explain=True)):
        message, blocks = unwrap(packet)
        codes = blocks.get("diag", bytes(n))
        if tick >= 25:
            rows.update(code for i, code in enumerate(codes) if message[21 + 128 * i] & 1)
    return rows


def _job(job):
    name, seed, setting = job
    return name, seed, setting, trial(seed, setting, CASES[name][1])


def main():
    tune = "--tune" in sys.argv
    settings = TUNE if tune else HELD_OUT
    each = next((int(a) for a in sys.argv[1:] if a.isdigit()), 48 if tune else 16)
    healthy = "--healthy" in sys.argv
    first = 0 if tune else 9000 if healthy else 5000
    cases = [c for c in CASES if c.startswith("healthy") or not healthy]
    jobs = [(c, first + i, s) for c in cases for s in settings for i in range(each)]
    table = {c: Counter() for c in cases}
    total, bad = Counter(), []
    with ProcessPoolExecutor(10) as pool:
        for name, seed, setting, rows in pool.map(_job, jobs, chunksize=4):
            expected, named, count = CASES[name][0], set(rows) - {0}, table[name]
            total.update(rows)
            count["trials"] += 1
            count["none"] += not rows
            count["unclear"] += bool(rows) and not named
            count["right"] += bool(named) and named <= set(expected) and (named != {BIAS} or expected == (BIAS,))
            count["vague"] += named == {BIAS} and len(expected) > 1
            if named - set(expected):
                count["wrong"] += 1
                bad.append((name, settings.index(setting), seed, dict(rows)))
            for code in named:
                count[code] += 1
    heads = ("trials", "none", "unclear", "right", "vague", "wrong")
    print(f"{'case':17}", *(f"{h:>7}" for h in (*heads, "left", "right", "offset", "noise", "bearing", "range", "clock")))
    for name, count in [*table.items(), ("total", sum(table.values(), Counter()))]:
        print(f"{name:17}", *(f"{count[h]:7}" for h in (*heads, LEFT, RIGHT, BIAS, NOISE, BEARING, RANGE, CLOCK)))
    print("Alert rows by code", dict(sorted(total.items())))
    print("Wrong trials (case, setting, seed, rows by code)", *bad[:40], sep="\n")


if __name__ == "__main__":
    main()
