"""Run python examples/stonesoup_tracker.py from a checkout or after pip install."""
import sys
from datetime import datetime, timedelta, timezone

import numpy as np
from stonesoup.dataassociator.neighbour import GNNWith2DAssignment
from stonesoup.deleter.time import UpdateTimeDeleter
from stonesoup.hypothesiser.distance import DistanceHypothesiser
from stonesoup.initiator.simple import MultiMeasurementInitiator
from stonesoup.measures import Mahalanobis
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import ExtendedKalmanPredictor
from stonesoup.simulator.simple import MultiTargetGroundTruthSimulator, SimpleDetectionSimulator
from stonesoup.tracker.simple import MultiTargetTracker
from stonesoup.types.state import GaussianState
from stonesoup.updater.kalman import ExtendedKalmanUpdater

from pathlib import Path

# Use the checkout's package when it is not installed.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stonesoup_webgpu import monitor


def make_tracker():
    motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(q) for q in (6., 6., 1.)])
    initial = GaussianState([0, 0, 0, 0, 550, 0], np.diag([800, 55, 800, 55, 130, 4])**2,
                            timestamp=datetime.now(timezone.utc))
    truth = MultiTargetGroundTruthSimulator(
        motion, initial, timestep=timedelta(seconds=.05), number_steps=100_000,
        initial_number_targets=8, birth_rate=.05, death_probability=.006)
    sensor = LinearGaussian(6, [0, 2, 4], np.eye(3) * 35**2)
    detector = SimpleDetectionSimulator(
        truth, sensor, np.array([[-3000, 3000], [-3000, 3000], [0, 1200]]),
        detection_probability=.97, clutter_rate=2)
    return build_tracker(detector, initial, motion), truth


def build_tracker(detector, initial, motion, min_points=3):
    sensor = detector.measurement_model
    predictor = ExtendedKalmanPredictor(motion)
    updater = ExtendedKalmanUpdater(sensor)
    associator = GNNWith2DAssignment(
        DistanceHypothesiser(predictor, updater, Mahalanobis(), missed_distance=4.5))
    deleter = UpdateTimeDeleter(timedelta(seconds=.25))
    initiator = MultiMeasurementInitiator(initial, deleter, associator, updater,
                                          measurement_model=sensor, min_points=min_points)
    return MultiTargetTracker(initiator, deleter, detector, associator, updater)


if __name__ == "__main__":
    tracker, truth = make_tracker()
    monitor(tracker, truths=truth)
