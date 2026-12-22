"""The README's example: a Kalman filter that expects straight flight, and a target that turns after 10 s."""

from datetime import datetime, timedelta

import numpy as np
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import KalmanPredictor
from stonesoup.types.detection import Detection
from stonesoup.types.groundtruth import GroundTruthPath, GroundTruthState
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.state import GaussianState
from stonesoup.types.track import Track
from stonesoup.updater.kalman import KalmanUpdater

from stonesoup_webgpu import monitor

start, rng = datetime(2026, 1, 1), np.random.default_rng(1)
motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(0.05)] * 3)
sensor = LinearGaussian(ndim_state=6, mapping=[0, 2, 4], noise_covar=np.eye(3) * 25)
predictor, updater = KalmanPredictor(motion), KalmanUpdater(sensor)
truth = GroundTruthPath()


def tracker():  # A Stone Soup tracker works the same way: it yields (time, tracks).
    state = np.array([0.0, 40, 0, 0, 100, 0])  # east, its speed, north, its speed, up, its speed
    track = Track([GaussianState(state, np.diag([25, 1, 25, 1, 25, 1]), start)])
    for k in range(1, 401):
        time = start + timedelta(seconds=0.1 * k)
        angle = np.radians(max(0, min(k - 100, 150)))  # 10 degrees per second for 15 s
        state[[1, 3]] = 40 * np.cos(angle), 40 * np.sin(angle)
        state[[0, 2, 4]] += 0.1 * state[[1, 3, 5]]
        truth.append(GroundTruthState(state.copy(), timestamp=time))
        detection = Detection(state[[0, 2, 4]] + rng.normal(0, 5, 3), time, measurement_model=sensor)
        prediction = predictor.predict(track, timestamp=time)
        track.append(updater.update(SingleHypothesis(prediction, detection)))
        yield time, {track}


monitor(tracker(), truths=[truth], name="Quickstart")
