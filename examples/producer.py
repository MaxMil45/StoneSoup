"""Run from the repository root with the backend virtual environment."""
import asyncio
import sys
from datetime import datetime, timedelta, timezone
from itertools import count
from pathlib import Path

import numpy as np
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import ExtendedKalmanPredictor
from stonesoup.updater.kalman import ExtendedKalmanUpdater
from stonesoup.types.detection import Detection
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.state import GaussianState

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from stream import StoneSoupWebGPUStream, serve_frames


def frames(compare):
    # Both paths serve the same EKF-only feed. Each connection owns its tracker.
    stream = StoneSoupWebGPUStream()
    rng = np.random.default_rng()
    start = datetime.now(timezone.utc)
    sensor = LinearGaussian(6, [0, 2, 4], np.eye(3) * 50**2)
    predictor = ExtendedKalmanPredictor(
        CombinedLinearGaussianTransitionModel([ConstantVelocity(4.) for _ in range(3)]))
    updater = ExtendedKalmanUpdater(sensor)
    states = {}
    for tick in count():
        t = tick / 20
        stamp = start + timedelta(seconds=t)
        scores = {}
        for key in range(1, 5):
            angle = t / 30 + key * np.pi / 2
            position = np.array([1200*np.cos(angle), 1200*np.sin(angle), 150*key])
            if key not in states:
                mean = np.column_stack((position, np.zeros(3))).ravel()
                states[key] = GaussianState(mean, np.eye(6)*2500, timestamp=stamp)
            obs = Detection(position + rng.normal(0, 50, 3), timestamp=stamp,
                            measurement_model=sensor)
            prior = predictor.predict(states[key], timestamp=stamp)
            expected = updater.predict_measurement(prior)
            # Score the innovation before applying the measurement.
            delta = np.asarray(obs.state_vector - expected.state_vector).ravel()
            scores[key] = delta @ np.linalg.solve(expected.covar, delta)
            states[key] = updater.update(SingleHypothesis(prior, obs, expected))
        yield stream.plot_tracks(states, scores, t)


if __name__ == "__main__":
    asyncio.run(serve_frames(frames, metadata={
        "format_version": 1, "scenario": "External orbit", "rate_hz": 20,
        "track_count": 4, "filters": ["EKF"],
    }))
