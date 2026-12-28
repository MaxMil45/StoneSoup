"""A Stone Soup tracker may keep its measurement model on the updater alone, with none on its detections."""

from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from stonesoup.dataassociator.neighbour import GNNWith2DAssignment
from stonesoup.deleter.time import UpdateTimeStepsDeleter
from stonesoup.hypothesiser.distance import DistanceHypothesiser
from stonesoup.initiator.simple import SimpleMeasurementInitiator
from stonesoup.measures import Mahalanobis
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import KalmanPredictor
from stonesoup.predictor.particle import ParticlePredictor
from stonesoup.resampler.particle import SystematicResampler
from stonesoup.tracker.simple import MultiTargetTracker
from stonesoup.types.array import StateVectors
from stonesoup.types.detection import Detection
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.state import GaussianState, ParticleState
from stonesoup.types.track import Track
from stonesoup.updater.composite import CompositeUpdater
from stonesoup.updater.kalman import KalmanUpdater
from stonesoup.updater.particle import ParticleUpdater

from stonesoup_webgpu import score, try_fix
from stonesoup_webgpu.detections import default_model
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


def associated(hypothesiser=None, initiator=None):
    """A Stone Soup tracker, with other models in its data associator or its initiator if they are given."""
    made = Tracker()
    model = made.updater.measurement_model
    updater = KalmanUpdater(hypothesiser) if hypothesiser else made.updater
    return MultiTargetTracker(
        SimpleMeasurementInitiator(GaussianState([0] * 6, np.diag([0, 100] * 3)), initiator or model),
        UpdateTimeStepsDeleter(5),
        made.detector,
        GNNWith2DAssignment(DistanceHypothesiser(made.predictor, updater, Mahalanobis(), missed_distance=8)),
        made.updater,
    )


def test_a_composite_updater_has_no_model_of_its_own():
    tracker = Tracker()
    tracker.updater = CompositeUpdater([tracker.updater])

    assert default_model(tracker) is None


def test_an_updater_of_another_sensor_does_not_stop_the_run():
    class Two(Tracker):
        def __init__(self):
            super().__init__()
            self.own, self.updater = self.updater, KalmanUpdater(LinearGaussian(6, [0, 2], np.eye(2) * 25))

        def __iter__(self):
            for stamp, tracks in Tracker.__iter__(SimpleNamespace(**{**vars(self), "updater": self.own})):
                yield stamp, tracks

    tracker = Two()

    seen = frames(tracker, extensions=True, detections=True)

    assert len(seen) == 199 and all(f.tracks[0].dof == 3 for f in seen)
    assert np.isnan(seen[0].detections.points).all()


@pytest.mark.parametrize("part", ["hypothesiser", "initiator"])
def test_try_fix_leaves_the_other_models_of_a_tracker_alone(part):
    other = LinearGaussian(6, [0, 2, 4], np.eye(3) * 400)

    fix = try_fix(associated(**{part: other}), cause="noise")

    assert fix.before.nis == score(associated(**{part: other})).nis
    assert fix.verdict != "this fix explains it"


def test_the_data_associators_model_comes_first():
    other = LinearGaussian(6, [0, 2, 4], np.eye(3) * 400)

    assert default_model(associated(hypothesiser=other)) is other


def test_a_particle_filter_gets_its_detections_drawn():
    class Particles(Tracker):
        def __iter__(self):
            rng = np.random.default_rng(1)
            draws = rng.multivariate_normal([0, 10, 0, 0, 100, 0], np.diag([25, 1] * 3), 300).T
            track = Track([ParticleState(StateVectors(draws), weight=np.full(300, 1 / 300), timestamp=START)])
            particles = ParticleUpdater(self.updater.measurement_model, SystematicResampler())
            for time, detections in self.detector:
                prediction = ParticlePredictor(self.predictor.transition_model).predict(track, timestamp=time)
                track.append(particles.update(SingleHypothesis(prediction, *detections)))
                yield time, {track}

    tracker = Particles()
    tracker.detector = tracker.detector[:20]
    seen = frames(tracker, detections=True, extensions=None)

    assert len(seen) == 20 and all(np.isfinite(f.detections.points).all() and f.tracks for f in seen)


def test_two_trackers_share_detections_without_a_model():
    seen = frames(associated(), compare=associated(), detections=True, extensions=None)

    assert all(np.isfinite(f.detections.points).all() and len(f.detections.links) == 2 for f in seen)
