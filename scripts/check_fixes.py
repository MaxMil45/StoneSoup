"""Seeded trials of try_fix(), with two separate results.

1. Asked about a change: every cause is forced in turn, right or wrong, as a user who guesses would. This says how
   often the right change is confirmed when someone asks about it.
2. The viewer picks the cause: try_fix() without a cause takes the one the viewer names most often. This says what
   happens when nobody knows the answer beforehand. Each trial ends in exactly one of four ways: the right change
   confirmed, a wrong one confirmed, a cause named but not confirmed, no cause named, or no alert to start from.
   The same is counted once more without truth, which leaves out the check of the position error.

    python scripts/check_fixes.py                  a quick look: 1 trial per case and setting of the first batch
    python scripts/check_fixes.py 5 --batch all    the published tables: 5 trials each, all five batches of seeds (BATCHES)

--case NAME runs one case, --tune uses the development settings and seeds, and -v prints every verdict. --part 1/4
runs a quarter of the trials and --save FILE keeps the results. --merge FILES, with the same number, batch and case,
adds saved parts up without running anything and refuses parts that are missing, repeated or from other trials.

Every run has 42 scans and goes wrong at scan 14. The thresholds in stonesoup_webgpu/fixing.py were fixed before the
held-out settings below were first run. "wrong" counts a trial in which a change that is not the right one was
confirmed. In the cases with a late clock and no right change the scans can't tell a clock from a shared offset, so
confirming either one is wrong. A late target is reported at its true delayed position x(t - tau).
"""

import argparse
import json
import os
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from functools import lru_cache
from time import perf_counter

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
# The first seed of each published batch. All use the held-out settings.
BATCHES = {"first": 700_000, "second": 800_000, "third": 900_000, "fourth": 1_000_000, "fifth": 1_100_000}
SEVERAL = {"both": ["first", "second"], "all": list(BATCHES)}
TUNE_SEED = 10_000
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
    """One record for the cause that the viewer names, and one for every cause a user could ask about."""
    batch, name, seed, place = job
    setting = (TUNE if batch == "tune" else HELD_OUT)[place]
    tracker, truths = scenario(seed, setting, **CASES[name][1])
    blind = _Study(scenario(seed, setting, **CASES[name][1])[0], None, {}).judge(None)
    began = perf_counter()
    study = _Study(tracker, truths, dict(truth_gate=1e6))
    alert = any(row.flags & 1 and not row.flags & 2 for frame in study.frames for row in frame.tracks)
    out = []
    for asked in (None, *CAUSES):
        if setting[0] or asked not in ("bearing", "range"):
            fix = study.judge(asked)
            # The viewer's own answer comes first, so nothing is reused in its time.
            seconds = perf_counter() - began if asked is None else None
            right = _right(name, fix)
            record = dict(batch=batch, case=name, seed=seed, setting=place, asked=asked, found=fix.cause, right=right)
            record.update(verdict=fix.verdict, reason=fix.reason, change=str(fix.change), errors=fix.errors)
            if asked is None:
                record["blind"] = [blind.verdict == EXPLAINS, _right(name, blind)]
            record.update(alert=alert, seconds=seconds, scans=fix.scans, sensor=fix.sensor)
            record["scores"] = [_plain(c) for c in (fix.change, *fix.rivals) if c]
            record["tried"] = [f"{c} pattern {c.pattern:.1f} peak {c.peak:.1g}" for c in (fix.change, *fix.rivals) if c]
            if fix.verdict == EXPLAINS and right and fix.cause == "clock":
                record["clock"] = fix.change.size[0], fix.change.low[0], fix.change.high[0], lateness(name, setting)
            out.append(record)
    return out


def _right(name, fix):
    return fix.cause is not None and CHANGES[fix.cause] == CASES[name][0] and fix.sensor in (None, "one")


def _plain(candidate):
    """The numbers of one change, for --save."""
    names = ("kind", "size", "low", "high", "gain", "pattern", "peak", "start", "problem")
    return {**{name: getattr(candidate, name) for name in names}, "nis": candidate.nis.ratio}


def lateness(name, setting):
    """The clock offset of a case in seconds."""
    sb, sr, _, _, speed, low, high, _ = setting
    return CASES[name][1].get("late", 0) * (np.radians(sb) * (low + high) / 2 if sb else sr) / speed


def plan(batches, each, only=None):
    """The trials as (batch, case, seed, number of the setting)."""
    return [
        (batch, name, (TUNE_SEED if batch == "tune" else BATCHES[batch]) + 100 * i + k, place)
        for batch in batches
        for i in range(each)
        for k, (name, (right, _)) in enumerate(CASES.items())
        for place, setting in enumerate(TUNE if batch == "tune" else HELD_OUT)
        if only in (None, name) and (setting[0] or right not in ("bearing", "range"))
    ]


ASKED = ("trials", "no alert", "explains", "hides", "unsure", "wrong")
VIEWER = ("trials", "right", "wrong", "not confirmed", "none named", "no alert")
GROUPS = ("fault, one right change", "fault, no right change", "healthy")


def group(case):
    """Whether a case has a fault, and whether one of the changes is right for it."""
    return GROUPS[2] if case.startswith("healthy") else GROUPS[CASES[case][0] is None]


def ending(record):
    """How a trial ended: a column of the first table, or of the second when the viewer picked the cause."""
    if record["asked"] is None:
        if record["found"] is None:
            return "none named" if record["alert"] else "no alert"
        return "not confirmed" if record["verdict"] != EXPLAINS else "right" if record["right"] else "wrong"
    if not record["tried"]:  # An alert can also have too few updates to judge a change.
        return "unsure" if record["alert"] else "no alert"
    return {EXPLAINS: "explains", HIDES: "hides"}.get(record["verdict"], "unsure")


def count(records):
    """Both tables: {(case, kind): counts} for the forced causes and {case: counts} for the viewer's own."""
    asked: dict = {}
    viewer: dict = {}
    for r in records:
        if r["asked"] is None:
            row = viewer.setdefault(r["case"], Counter())
        else:
            row = asked.setdefault((r["case"], "right" if r["right"] else "wrong"), Counter())
            row["wrong"] += r["verdict"] == EXPLAINS and not r["right"]
        row["trials"] += 1
        row[ending(r)] += 1
    return asked, viewer


def share(part, whole):
    return f"{part:,} of {whole:,}" + (f" ({part / whole:.1%})" if whole else "")


def report(records, title, cases=True):
    """Print both tables, or only their totals."""
    asked, viewer = count(records)
    totals = {kind: sum((c for (_, k), c in asked.items() if k == kind), Counter()) for kind in ("right", "wrong")}
    healthy = sum((c for (case, _), c in asked.items() if group(case) == "healthy"), Counter())
    print(f"\n{title}\n\n1. Asked about a change (each cause forced in turn)")
    print(f"{'case':24} {'asked':7}", *(f"{h:>8}" for h in ASKED))
    rows = [(*key, row) for key, row in asked.items()] if cases else []
    rows += [("total", kind, totals[kind]) for kind in totals] + [("healthy only", "wrong", healthy)]
    for name, kind, row in rows:
        print(f"{name:24} {kind:7}", *(f"{row[h]:8}" for h in ASKED))
    print("\n2. The viewer picks the cause")
    print(f"{'case':24}", *(f"{h:>13}" for h in VIEWER))
    groups = [(g, sum((c for case, c in viewer.items() if group(case) == g), Counter())) for g in GROUPS]
    for name, row in [*(viewer.items() if cases else ()), *groups, ("all", sum(viewer.values(), Counter()))]:
        print(f"{name:24}", *(f"{row[h]:13}" for h in VIEWER))
    faults = groups[0][1]
    print(f"\nAsked about the right change: confirmed in {share(totals['right']['explains'], totals['right']['trials'])}.")
    # The caller picks the cause and not the sensor, so with two sensors the right change can go to the wrong one.
    meant = [r for r in records if r["asked"] is not None and CHANGES[r["asked"]] == CASES[r["case"]][0]]
    good = sum(r["right"] and r["verdict"] == EXPLAINS for r in meant)
    print(f"The same, counting a wrong sensor as missed: {share(good, len(meant))}.")
    print(f"Asked about a wrong change: confirmed in {share(totals['wrong']['wrong'], totals['wrong']['trials'])}.")
    print(
        f"Viewer picks the cause, faults with one right change: right confirmed in "
        f"{share(faults['right'], faults['trials'])}, wrong confirmed in {faults['wrong']}, "
        f"named but not confirmed in {faults['not confirmed']}, none named in {faults['none named']}, "
        f"no alert in {faults['no alert']}."
    )
    mine = [r for r in records if r["asked"] is None]
    blind = Counter((group(r["case"]), r["blind"][1]) for r in mine if r["blind"][0])
    print(
        f"The same without truth: right confirmed in {blind[GROUPS[0], True]}, wrong confirmed in "
        f"{blind[GROUPS[0], False]}, with no right change {blind[GROUPS[1], False]}, healthy {blind[GROUPS[2], False]}."
    )
    if mine:
        took = [r["seconds"] for r in mine]
        print(f"Seconds per call when the viewer picks: mean {np.mean(took):.2f}, median {np.median(took):.2f}, longest {max(took):.2f}")
    sizes = [r["clock"] for r in records if "clock" in r and r["asked"] is not None]
    if sizes:
        size, low, high, true = np.array(sizes).T
        print(
            f"Clock offsets confirmed: {len(size)}, sign right {np.sum(size * true > 0)}, in the 95% range "
            f"{np.sum((low < true) & (true < high))}, median error {np.median(np.abs(size / true - 1)):.1%}"
        )
    if cases:
        wrong = [r for r in records if r["verdict"] == EXPLAINS and not r["right"]]
        print(f"Wrongly confirmed: {len(wrong)} (case, setting, seed, cause asked for, cause, changes tried)")
        for r in wrong[:30]:
            print((r["case"], r["setting"], r["seed"], r["asked"] or "viewer", r["found"], *r["tried"]))


def merge(paths, jobs):
    """The records of saved parts, which must be the planned trials, each once."""
    records = []
    for path in paths:
        with open(path, encoding="utf8") as file:
            records += json.load(file)
    # Every trial has one record in which the viewer picked the cause.
    found = Counter((r["batch"], r["case"], r["seed"], r["setting"]) for r in records if r["asked"] is None)
    planned = set(jobs)
    missing, extra = len(planned - set(found)), len(set(found) - planned)
    if repeated := sum(n - 1 for n in found.values()):
        raise SystemExit(f"{repeated} trials are in the saved parts more than once.")
    if missing or extra:
        raise SystemExit(f"The saved parts lack {missing} of the {len(planned)} trials and have {extra} others.")
    order = {job: i for i, job in enumerate(jobs)}
    return sorted(records, key=lambda r: order[r["batch"], r["case"], r["seed"], r["setting"]])


def whole(least):
    def read(text):
        if not text.isdigit() or int(text) < least:
            raise argparse.ArgumentTypeError(f"{text!r} is not a whole number from {least} up")
        return int(text)

    return read


def part(text):
    """'2/5' as (2, 5)."""
    one, _, of = text.partition("/")
    if not (one.isdigit() and of.isdigit() and 1 <= int(one) <= int(of)):
        raise argparse.ArgumentTypeError(f"{text!r} is not a part such as 2/5")
    return int(one), int(of)


def options(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("each", nargs="?", type=whole(0), default=1, help="trials per case and setting (default 1)")
    seeds = parser.add_mutually_exclusive_group()
    seeds.add_argument("--batch", choices=(*BATCHES, *SEVERAL), default="first", help="published seeds (default first)")
    seeds.add_argument("--tune", action="store_true", help="the development settings and seeds")
    parser.add_argument("--case", choices=CASES, metavar="NAME", help="one case: " + ", ".join(CASES))
    parser.add_argument("-v", action="store_true", help="print every verdict")
    parser.add_argument("--workers", type=whole(1), default=min(10, max(1, (os.cpu_count() or 2) // 2)))
    parser.add_argument("--part", type=part, default=(1, 1), metavar="K/N", help="run part K of N")
    parser.add_argument("--save", metavar="FILE", help="keep the results for --merge")
    parser.add_argument("--merge", nargs="+", metavar="FILE", help="add up saved parts instead of running")
    return parser.parse_args(argv)


def main(argv=None):
    args = options(argv)
    batches = ["tune"] if args.tune else SEVERAL.get(args.batch, [args.batch])
    jobs = plan(batches, args.each, args.case)
    if args.merge:
        records = merge(args.merge, jobs)
    else:
        jobs = jobs[args.part[0] - 1 :: args.part[1]]
        with ProcessPoolExecutor(args.workers) as pool:
            records = [r for rows in pool.map(trial, jobs) for r in rows]
    if args.v:
        for r in records:
            print(*(r[k] for k in ("case", "setting", "seed", "asked", "found", "verdict", "reason", "change")), *r["tried"], *r["errors"], sep=" | ")
    if args.save:
        with open(args.save, "w", encoding="utf8") as file:
            json.dump(records, file)
    if not records:
        print("No trials were run.")
        return
    for batch in batches:
        seed = TUNE_SEED if batch == "tune" else BATCHES[batch]
        chosen = [r for r in records if r["batch"] == batch]
        report(chosen, f"{'Development' if batch == 'tune' else batch.capitalize()} batch, seeds from {seed}")
    if len(batches) > 1:
        report(records, f"{args.batch.capitalize()} batches", cases=False)


if __name__ == "__main__":
    main()
