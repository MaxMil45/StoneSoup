"""A seeded two-target crossing with clutter and one missed run, tracked by two trackers.

Truth 1 flies east and truth 2 flies west, and they pass 10 m apart at 5 s. The detector is
scripted from a fixed seed, so every run sees the same detections: 8 m position noise, two uniform clutter
points per scan, and truth 1 undetected from 9.5 s to 11 s (steps 19 to 22), so it must be reacquired.
Tracker A is a global nearest neighbour with a wide gate. Tracker B uses a larger process noise and a tight
gate, so after the crossing the two trackers use some detections differently.
Run `python examples/crossing.py` to watch it, or import `crossing()` for the trackers and truth.
"""

from datetime import datetime, timedelta, timezone

import numpy as np
from stonesoup.base import Property
from stonesoup.buffered_generator import BufferedGenerator
from stonesoup.dataassociator.neighbour import GNNWith2DAssignment
from stonesoup.deleter.time import UpdateTimeDeleter
from stonesoup.hypothesiser.distance import DistanceHypothesiser
from stonesoup.initiator.simple import MultiMeasurementInitiator
from stonesoup.measures import Mahalanobis
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import ExtendedKalmanPredictor
from stonesoup.reader.base import DetectionReader
from stonesoup.tracker.simple import MultiTargetTracker
from stonesoup.types.detection import Detection
from stonesoup.types.groundtruth import GroundTruthPath, GroundTruthState
from stonesoup.types.state import GaussianState
from stonesoup.updater.kalman import ExtendedKalmanUpdater

SEED = 7
STEP = 0.5
STEPS = 40
NOISE = 8.0
GATE = 30.0  # Truth gate and GOSPA cut-off in metres: a track 30 m off counts as missed and false.
MISSED = range(19, 23)  # Truth 1 is not detected at these steps.
START = datetime(2026, 1, 1, tzinfo=timezone.utc)
SENSOR = LinearGaussian(6, [0, 2, 4], np.eye(3) * NOISE**2)


class Scripted(DetectionReader):
    """Replays precomputed scans, so the detector can be iterated again without changing them."""

    scans: list = Property(doc="(timestamp, set of detections) per scan")

    @property
    def measurement_model(self):
        return SENSOR

    @BufferedGenerator.generator_method
    def detections_gen(self):
        yield from self.scans

    def __iter__(self):
        return iter(self.scans)


def scenario(seed=SEED):
    rng = np.random.default_rng(seed)
    paths = [GroundTruthPath(), GroundTruthPath()]
    starts = [(-150.0, 0.0, 30.0, 0.0), (150.0, 10.0, -30.0, 0.0)]
    scans = []
    for step in range(STEPS):
        stamp = START + timedelta(seconds=step * STEP)
        detections = set()
        for number, (path, (x, y, vx, vy)) in enumerate(zip(paths, starts)):
            t = step * STEP
            state = GroundTruthState([x + vx * t, vx, y + vy * t, vy, 50.0, 0.0], timestamp=stamp)
            path.append(state)
            if number == 0 and step in MISSED:
                continue
            z = np.array([[state.state_vector[0]], [state.state_vector[2]], [state.state_vector[4]]])
            detections.add(Detection(z + rng.normal(0, NOISE, (3, 1)), timestamp=stamp, measurement_model=SENSOR))
        for _ in range(2):
            z = np.array([[rng.uniform(-200, 200)], [rng.uniform(-60, 60)], [rng.uniform(0, 100)]])
            detections.add(Detection(z, timestamp=stamp, measurement_model=SENSOR))
        scans.append((stamp, detections))
    return paths, scans


def build(scans, q, gate):
    motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(q) for _ in range(3)])
    prior = GaussianState([0, 0, 0, 0, 50, 0], np.diag([200, 40, 60, 40, 60, 5]) ** 2, timestamp=START)
    predictor, updater = ExtendedKalmanPredictor(motion), ExtendedKalmanUpdater(SENSOR)
    associator = GNNWith2DAssignment(DistanceHypothesiser(predictor, updater, Mahalanobis(), missed_distance=gate))
    deleter = UpdateTimeDeleter(timedelta(seconds=1.5))
    initiator = MultiMeasurementInitiator(prior, deleter, associator, updater, measurement_model=SENSOR, min_points=3)
    return MultiTargetTracker(initiator, deleter, Scripted(scans), associator, updater)


def crossing(seed=SEED):
    """Return tracker A, the two truth paths and tracker B on one scripted detector."""
    paths, scans = scenario(seed)
    return build(scans, 1.0, 6.0), paths, build(scans, 30.0, 2.5)


if __name__ == "__main__":
    from stonesoup_webgpu import monitor

    a, truth, b = crossing()
    monitor(
        a, compare=b, truths=truth, name="Wide gate", compare_name="Tight gate", truth_gate=GATE, rate_hz=2,
        extensions=True, detections=True,
    )
