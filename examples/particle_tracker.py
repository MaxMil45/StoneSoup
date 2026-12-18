"""Run python examples/particle_tracker.py from a checkout or after pip install.

The same clutter, GNN association, initiation and deletion as stonesoup_tracker.py, but each track
is a particle filter. The monitor draws every particle cloud as the Gaussian with the same weighted
mean and covariance, and scores updates from the predicted measurement's sample covariance.
"""
import sys
from datetime import datetime, timedelta, timezone

import numpy as np
from stonesoup.dataassociator.neighbour import GNNWith2DAssignment
from stonesoup.deleter.time import UpdateTimeDeleter
from stonesoup.hypothesiser.distance import DistanceHypothesiser
from stonesoup.initiator.simple import GaussianParticleInitiator, MultiMeasurementInitiator
from stonesoup.measures import Mahalanobis
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import KalmanPredictor
from stonesoup.predictor.particle import ParticlePredictor
from stonesoup.resampler.particle import SystematicResampler
from stonesoup.simulator.simple import MultiTargetGroundTruthSimulator, SimpleDetectionSimulator
from stonesoup.tracker.simple import MultiTargetTracker
from stonesoup.types.state import GaussianState
from stonesoup.updater.kalman import KalmanUpdater
from stonesoup.updater.particle import ParticleUpdater

from pathlib import Path

# Use the checkout's package when it is not installed.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stonesoup_webgpu import monitor


def make_tracker(particles=300, targets=4):
    motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(q) for q in (6., 6., 1.)])
    initial = GaussianState([0, 0, 0, 0, 550, 0], np.diag([800, 55, 800, 55, 130, 4])**2,
                            timestamp=datetime.now(timezone.utc))
    truth = MultiTargetGroundTruthSimulator(
        motion, initial, timestep=timedelta(seconds=.05), number_steps=100_000,
        initial_number_targets=targets, birth_rate=.05, death_probability=.006)
    sensor = LinearGaussian(6, [0, 2, 4], np.eye(3) * 35**2)
    detector = SimpleDetectionSimulator(
        truth, sensor, np.array([[-3000, 3000], [-3000, 3000], [0, 1200]]),
        detection_probability=.97, clutter_rate=2)
    return build_tracker(detector, initial, motion, particles), truth


def build_tracker(detector, initial, motion, particles, min_points=3):
    sensor = detector.measurement_model
    deleter = UpdateTimeDeleter(timedelta(seconds=.25))
    # A Kalman filter confirms new tracks. Its estimate is then sampled into particles.
    kalman = KalmanUpdater(sensor)
    kalman_associator = GNNWith2DAssignment(
        DistanceHypothesiser(KalmanPredictor(motion), kalman, Mahalanobis(), missed_distance=4.5))
    initiator = GaussianParticleInitiator(
        MultiMeasurementInitiator(initial, deleter, kalman_associator, kalman,
                                  measurement_model=sensor, min_points=min_points),
        number_particles=particles)
    predictor = ParticlePredictor(motion)
    updater = ParticleUpdater(sensor, SystematicResampler())
    associator = GNNWith2DAssignment(
        DistanceHypothesiser(predictor, updater, Mahalanobis(), missed_distance=4.5))
    return MultiTargetTracker(initiator, deleter, detector, associator, updater)


if __name__ == "__main__":
    tracker, truth = make_tracker()
    monitor(tracker, truths=truth, name="Particle filter")
