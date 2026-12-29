"""record(), score(), Replay and monte_carlo() need no viewer."""
import time
from datetime import datetime, timedelta

import numpy as np
import pytest
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import KalmanPredictor
from stonesoup.types.detection import Detection
from stonesoup.types.groundtruth import GroundTruthPath, GroundTruthState
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.state import GaussianState
from stonesoup.types.track import Track
from stonesoup.updater.kalman import KalmanUpdater

from stonesoup_webgpu import Replay, monitor, monte_carlo, record, recording, score
from stonesoup_webgpu.reader import open_session

START = datetime(2026, 1, 1)
MOTION = CombinedLinearGaussianTransitionModel([ConstantVelocity(0.1)] * 2)
STEP = timedelta(seconds=1)


def run(seed=0, scans=40, claimed=5.0, sensors=None):
    """A tracker whose filter claims a measurement sigma of ``claimed``. It is really 5."""
    rng, truth = np.random.default_rng(seed), GroundTruthPath()
    predictor = KalmanPredictor(MOTION)
    noise = np.linalg.cholesky(MOTION.covar(time_interval=STEP))

    def tracker():
        prior = np.diag([25.0, 1, 25, 1])
        state = np.array([0.0, 10, 0, 5])
        track = Track([GaussianState(state + np.sqrt(np.diag(prior)) * rng.normal(size=4), prior, START)], id="one")
        for k in range(1, scans + 1):
            state = MOTION.matrix(time_interval=STEP) @ state + noise @ rng.normal(size=4)
            stamp = START + k * STEP
            truth.append(GroundTruthState(state.copy(), timestamp=stamp))
            sensor, sigma = ("ab"[k % 2], (sensors or (5.0, 5.0))[k % 2])
            model = LinearGaussian(4, [0, 2], np.eye(2) * claimed**2)
            detection = Detection(state[[0, 2]] + rng.normal(0, sigma, 2), stamp, measurement_model=model,
                                  metadata={"sensor_id": sensor})
            prediction = predictor.predict(track, timestamp=stamp)
            track.append(KalmanUpdater(model).update(SingleHypothesis(prediction, detection)))
            yield stamp, {track}
    return tracker(), [truth]


def test_score_judges_the_noise_settings():
    assert score(run(scans=300)[0]).nis.verdict == "consistent"
    assert score(run(scans=300, claimed=15)[0]).nis.verdict == "too cautious"
    tracker, truths = run(scans=300, claimed=2)
    result = score(tracker, truths)
    assert result.nis.verdict == "overconfident" and result.nees > 1 and 0 < result.rmse < 10
    assert result.false == 0 and "overconfident" in str(result)


def test_score_finds_the_bad_sensor():
    sensors = score(run(scans=400, sensors=(5.0, 15.0))[0]).sensors
    assert sensors["b"].ratio > 3 * sensors["a"].ratio


def test_monte_carlo_accepts_a_correct_filter_and_not_an_overconfident_one():
    good, bad = monte_carlo(run, 20), monte_carlo(lambda seed: run(seed, claimed=2), 20)
    assert good.anees_inside > 0.8 and good.anis_inside > 0.8 and good.nis.verdict == "consistent"
    assert bad.anees_inside < 0.3 and bad.nis.verdict == "overconfident"
    assert good.anees.shape == (40, 4) and "ANEES" in str(good)


def test_a_long_recording_continues_in_a_second_file(tmp_path, monkeypatch):
    monkeypatch.setattr(recording, "MAX_FRAMES", 25)
    tracker, truths = run()
    paths = record(tracker, tmp_path / "run.ssr", truths=truths, name="Long run")
    assert [p.name for p in paths] == ["run.ssr", "run-2.ssr"]
    frames = [open_session(p.read_bytes()) for p in paths]
    assert [len(f[0]) for f in frames] == [25, 15]
    assert frames[1][1]["scenario"] == "Long run" and frames[1][0][0].seq == 25


def test_a_failing_tracker_still_leaves_a_recording(tmp_path):
    def tracker():
        yield from run(scans=3)[0]
        raise RuntimeError("boom")
    with pytest.raises(RuntimeError, match="boom"):
        record(tracker(), tmp_path / "run.ssr")
    assert len(open_session((tmp_path / "run.ssr").read_bytes())[0]) == 3


def test_finished_tracks_replay_with_the_scores_of_the_live_run():
    live = score(run()[0])
    *_, (_, tracks) = run()[0]
    again = score(Replay(tracks))
    assert again.scans == 41  # The prior is a scan of its own.
    assert again.nis.ratio == pytest.approx(live.nis.ratio)
    first, second = score(Replay(tracks), compare=Replay(tracks), compare_name="Same")
    assert first.nis == second.nis and second.name == "Same"


def finished(seed=0, **options):
    tracker, (truth,) = run(seed, **options)
    *_, (_, tracks) = tracker
    return next(iter(tracks)), truth


def test_finished_tracks_need_no_wrapper(tmp_path):
    track, truth = finished()
    wrapped = score(Replay([track]), [truth])
    for tracks in (track, [track], {track}, (track,), Replay(track)):
        result = score(tracks, truth)
        assert result.nis == wrapped.nis and result.rmse == wrapped.rmse and result.scans == 41
    other = finished(1)[0]
    assert [side.scans for side in score(track, compare={other})] == [41, 41]
    path, = record(track, tmp_path / "run.ssr", truths=truth, name="Mine")
    frames, info = open_session(path.read_bytes())
    assert len(frames) == 41 and info["filter_labels"] == {"1": "Mine"}


def test_a_tracker_may_yield_one_track():
    tracker, truths = run()
    assert score((time, next(iter(tracks))) for time, tracks in tracker).nis == score(run()[0]).nis


def test_finished_tracks_stay_open_for_a_viewer_until_stopped(capsys):
    track, _ = finished(scans=3)
    handle = monitor(track, port=0, rate_hz=1000, block=False)
    for _ in range(100):
        if handle._info.get("status") == "finished":
            break
        time.sleep(0.05)
    assert handle._info["status"] == "finished" and handle.running
    handle.stop()
    assert not handle.running and "until stop()" in capsys.readouterr().out
    handle = monitor(track, port=0, rate_hz=1000, block=False, linger=False)
    handle._thread.join(5)
    assert not handle.running


def test_an_empty_run_is_not_an_error():
    for source in ([], set(), iter(()), Track()):
        assert score(source).nis.verdict == "not scored"


@pytest.mark.parametrize("source, words", [
    (lambda: None, r"Call it: <lambda>\(\)"),
    (KalmanPredictor(MOTION), "not KalmanPredictor"),
    (KalmanPredictor, "not KalmanPredictor"),
    (None, "not NoneType"),
])
def test_something_that_is_no_tracker_is_refused_before_a_server_starts(source, words, capsys):
    with pytest.raises(TypeError, match=words):
        monitor(source, port=0)
    assert "Viewer" not in capsys.readouterr().out


def test_wrong_scans_and_mixed_collections_are_explained():
    track = finished(scans=2)[0]
    with pytest.raises(TypeError, match="yielded a set"):
        score(iter([{track}]))
    with pytest.raises(TypeError, match="starts with a float"):
        score(iter([(1.0, {track})]))
    with pytest.raises(TypeError, match="also has a int"):
        score([track, 3])
    with pytest.raises(TypeError, match="Compare them with finished tracks"):
        score(track, compare=run()[0])
