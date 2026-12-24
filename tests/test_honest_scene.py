"""What the viewer shows matches what the tracker did, for layouts and trackers beyond the plain Kalman example."""
import struct
from datetime import datetime, timedelta

import numpy as np
import pytest
from stonesoup.dataassociator.neighbour import GNNWith2DAssignment
from stonesoup.hypothesiser.distance import DistanceHypothesiser
from stonesoup.measures import Mahalanobis
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.transition.linear import (
    CombinedLinearGaussianTransitionModel,
    ConstantAcceleration,
    ConstantVelocity,
)
from stonesoup.predictor.kalman import KalmanPredictor
from stonesoup.types.detection import Detection
from stonesoup.types.groundtruth import GroundTruthPath, GroundTruthState
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.state import GaussianState
from stonesoup.types.track import Track
from stonesoup.updater.kalman import KalmanUpdater

from stonesoup_webgpu.envelope import unwrap
from stonesoup_webgpu.monitor import _frames, _mapping
from stonesoup_webgpu.stream import unpack_frame

START = datetime(2026, 1, 1)


def at(seconds):
    return START + timedelta(seconds=seconds)


def acceleration_tracker(truth):
    motion = CombinedLinearGaussianTransitionModel([ConstantAcceleration(0.1)] * 2)
    sensor = LinearGaussian(6, [0, 3], np.eye(2) * 25)
    predictor, updater = KalmanPredictor(motion), KalmanUpdater(sensor)
    state = np.array([1000.0, 30, 0, 5000, -20, 0])
    track = Track([GaussianState(state, np.diag([25, 1, 1, 25, 1, 1.0]), at(0))])
    for k in range(1, 8):
        state = motion.matrix(time_interval=timedelta(seconds=1)) @ state
        truth.append(GroundTruthState(state.copy(), timestamp=at(k)))
        detection = Detection(state[[0, 3]] + 1, at(k), measurement_model=sensor)
        track.append(updater.update(SingleHypothesis(predictor.predict(track, timestamp=at(k)), detection)))
        yield at(k), {track}


def test_acceleration_states_need_a_mapping_and_are_then_drawn_in_place():
    with pytest.raises(ValueError, match=r"position_mapping=\(0, 3\)"):
        next(_frames(acceleration_tracker(GroundTruthPath())))
    truth = GroundTruthPath()
    *_, (packet, n, _) = _frames(acceleration_tracker(truth), [truth], mapping=_mapping((0, 3), None))
    row = unpack_frame(packet[:16 + 128 * n])[2][0]
    east, north = truth[-1].state_vector[0], truth[-1].state_vector[3]
    assert row[4] == pytest.approx(east, abs=5) and row[6] == pytest.approx(north, abs=5) and row[8] == 0
    # The truth went through the same mapping, or it would not have matched.
    assert struct.unpack_from("<6f", packet, 16 + 128 * n)[2] == pytest.approx(north, rel=1e-6)


def test_every_update_in_a_scan_reaches_the_anis_window():
    sensor = LinearGaussian(4, [0, 2], np.eye(2))
    predictor = KalmanPredictor(CombinedLinearGaussianTransitionModel([ConstantVelocity(0.1)] * 2))
    updater, log = KalmanUpdater(sensor), []

    def tracker():
        track = Track([GaussianState(np.zeros(4), np.eye(4), at(0))])
        for k in range(1, 4):
            for sensor_id in ("a", "b"):
                detection = Detection([k * 0.1, 0], at(k), measurement_model=sensor, metadata={"sensor_id": sensor_id})
                track.append(updater.update(SingleHypothesis(predictor.predict(track, timestamp=at(k)), detection)))
            yield at(k), {track}

    *_, (packet, n, _) = _frames(tracker(), updates=(log, []))
    # The first scan has nothing to compare with, so its earlier update isn't counted.
    assert sorted(entry[4] for entry in log) == list("aabbb")
    average = unpack_frame(packet)[2][0][-2]
    assert average == pytest.approx(np.mean([entry[2] for entry in log]), rel=1e-5)


def test_a_detection_the_gate_turned_away_is_reported():
    sensor = LinearGaussian(4, [0, 2], np.eye(2))
    predictor = KalmanPredictor(CombinedLinearGaussianTransitionModel([ConstantVelocity(0.01)] * 2))
    updater = KalmanUpdater(sensor)
    associator = GNNWith2DAssignment(DistanceHypothesiser(predictor, updater, Mahalanobis(), missed_distance=3))

    class Tracker:
        detector = [(at(k), {Detection([k * 10.0, 0 if k < 6 else 60.0], at(k), measurement_model=sensor)})
                    for k in range(1, 8)]

        def __iter__(self):
            track = Track([GaussianState([0, 10, 0, 0], np.eye(4), at(0))])
            for stamp, detections in self.detector:
                hypothesis = associator.associate({track}, detections, stamp)[track]
                track.append(updater.update(hypothesis) if hypothesis else hypothesis.prediction)
                yield stamp, {track}

    blocks = [unwrap(packet)[1] for packet, _, _ in _frames(Tracker(), extensions=None, explain=True, coast=True)]
    assert all("near" not in block for block in blocks[:5])
    assert struct.unpack("<f", blocks[5]["near"])[0] > 10


def test_a_track_that_cannot_be_drawn_does_not_end_the_run():
    good = GaussianState(np.zeros(4), np.eye(4), at(0))
    bad = GaussianState(np.zeros(4), np.diag([-1.0, 1, 1, 1]), at(0))
    info = {}
    with pytest.warns(UserWarning, match="cannot draw"):
        packet, n, _ = next(_frames([(at(0), [Track([good]), Track([bad])])], metadata=info))
    assert n == 1 and info["skipped"] == 1 and len(unpack_frame(packet)[2]) == 1
