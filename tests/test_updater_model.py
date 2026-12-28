"""A Stone Soup tracker may keep its measurement model on the updater alone, with none on its detections."""

from datetime import datetime, timedelta

import numpy as np
import pytest
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import KalmanPredictor
from stonesoup.types.detection import Detection
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.state import GaussianState
from stonesoup.types.track import Track
from stonesoup.updater.kalman import KalmanUpdater

from stonesoup_webgpu import try_fix
from stonesoup_webgpu.monitor import _frames
from stonesoup_webgpu.reader import decode_message

START = datetime(2026, 1, 1)


class Tracker:
    """A straight target whose detections get four times noisier than the sensor model says."""

    def __init__(self, on_detection=False, sensor_id="s1"):
        sensor = LinearGaussian(6, [0, 2, 4], np.eye(3) * 25)
        self.updater = KalmanUpdater(sensor)
        self.predictor = KalmanPredictor(CombinedLinearGaussianTransitionModel([ConstantVelocity(0.05)] * 3))
        rng = np.random.default_rng(3)
        self.detector = []
        for k in range(1, 200):
            time = START + timedelta(seconds=k)
            vector = np.array([10 * k, 0, 100]) + rng.normal(0, 20 if k > 60 else 5, 3)
            extra = {"measurement_model": sensor} if on_detection else {}
            if sensor_id:
                extra["metadata"] = {"sensor_id": sensor_id}
            self.detector.append((time, {Detection(vector, timestamp=time, **extra)}))

    def __iter__(self):
        track = Track([GaussianState([0, 10, 0, 0, 100, 0], np.diag([25, 1] * 3), START)])
        for time, detections in self.detector:
            for detection in detections:
                prediction = self.predictor.predict(track, timestamp=time)
                track.append(self.updater.update(SingleHypothesis(prediction, detection)))
            yield time, {track}


def frames(tracker, **options):
    return [decode_message(packet) for packet, *_ in _frames(tracker, explain=True, **options)]


def test_live_diagnosis_and_detections_use_the_updaters_model():
    on_updater = frames(Tracker(), extensions=True, detections=True)
    on_detection = frames(Tracker(on_detection=True), extensions=True, detections=True)

    assert [f.blocks.get("diag") for f in on_updater] == [f.blocks.get("diag") for f in on_detection]
    assert any("diag" in f.blocks for f in on_updater)
    assert [f.blocks["dets"] for f in on_updater] == [f.blocks["dets"] for f in on_detection]
    assert np.isfinite(on_updater[0].detections.points).all()


@pytest.mark.parametrize("sensor_id", ["s1", None])
def test_try_fix_reaches_the_updaters_model(sensor_id):
    tracker = Tracker(sensor_id=sensor_id)

    fix = try_fix(tracker, cause="noise")

    assert fix.verdict == "this fix explains it", str(fix)
    assert str(fix) == str(try_fix(Tracker(on_detection=True, sensor_id=sensor_id), cause="noise"))
    assert all(d.measurement_model is None for _, scan in tracker.detector for d in scan)


def test_detections_need_no_extensions_argument():
    assert all(f.detections for f in frames(Tracker(), detections=True, extensions=None))
