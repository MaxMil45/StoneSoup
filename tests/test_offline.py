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
from stonesoup.types.prediction import GaussianStatePrediction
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


def _det_model():
    return LinearGaussian(4, [0, 2], np.eye(2) * 25.0)


def _update_at(stamp, pos, model=None, detection=None):
    model = model or _det_model()
    state_vec = np.array([[pos[0]], [1.0], [pos[1]], [0.0]])
    pred = GaussianStatePrediction(state_vec, np.diag([25.0, 1.0, 25.0, 1.0]), timestamp=stamp)
    if detection is None:
        detection = Detection(np.array([[pos[0]], [pos[1]]]), timestamp=stamp, measurement_model=model)
    return KalmanUpdater(model).update(SingleHypothesis(pred, detection)), detection


def test_finished_tracks_send_detections_by_default_and_respect_flags(tmp_path):
    track, _ = finished(scans=3)
    auto_path, = record(track, tmp_path / "auto.ssr")
    auto_frames, auto_info = open_session(auto_path.read_bytes())
    assert auto_info["detections"]["max_per_scan"] == 4096
    assert len(auto_frames) == 4
    assert auto_frames[0].detections is not None and len(auto_frames[0].detections.points) == 0
    for f in auto_frames[1:]:
        assert f.detections is not None and len(f.detections.points) == 1
        assert int(f.detections.links[0][0]) == f.tracks[0].id

    off_path, = record(track, tmp_path / "off.ssr", detections=False)
    off_frames, off_info = open_session(off_path.read_bytes())
    assert "detections" not in off_info
    assert all(f.detections is None for f in off_frames)

    # Explicit detections=True on finished tracks no longer crashes even when there are no Update states.
    plain = Track([GaussianState([0.0, 1.0, 0.0, 0.0], np.diag([4.0, 1.0, 4.0, 1.0]), START)], id="plain")
    on_path, = record(plain, tmp_path / "on.ssr", detections=True)
    on_frames, _ = open_session(on_path.read_bytes())
    assert len(on_frames) == 1 and on_frames[0].detections is not None and len(on_frames[0].detections.points) == 0

    with pytest.raises(ValueError, match="extensions=True"):
        record(track, tmp_path / "bad.ssr", detections=True, extensions=False)


def test_finished_track_with_one_detection_and_missing_model(tmp_path):
    update, det = _update_at(START, (12.0, 34.0))
    track = Track([update], id="one")
    path, = record(track, tmp_path / "one.ssr")
    frames, _ = open_session(path.read_bytes())
    assert len(frames) == 1
    d = frames[0].detections
    assert d is not None and len(d.points) == 1
    assert d.points[0, :2] == pytest.approx([12.0, 34.0], abs=1e-5)
    assert np.isnan(d.points[0, 2])
    assert int(d.links[0][0]) == frames[0].tracks[0].id

    # A detection with no measurement model keeps its link with NaN position.
    no_model = Detection(np.array([[1.0], [2.0]]), timestamp=START)
    # Without a model on the updater or detection, monitor refuses layout mismatch; check detections.pack_used directly.
    from stonesoup_webgpu import detections as dets

    block = dets.pack_used([[(1, no_model)]])
    pts, links, truncated = dets.unpack(block, [{1}])
    assert pts.shape == (1, 3) and np.isnan(pts).all() and int(links[0][0]) == 1 and not truncated
    assert det.timestamp == START


def test_finished_track_with_only_missed_scans_at_the_end(tmp_path):
    u0, _ = _update_at(START, (10.0, 20.0))
    p1 = GaussianStatePrediction([11.0, 1.0, 20.0, 0.0], np.diag([25.0, 1.0, 25.0, 1.0]), timestamp=START + STEP)
    p2 = GaussianStatePrediction([12.0, 1.0, 20.0, 0.0], np.diag([30.0, 1.0, 30.0, 1.0]), timestamp=START + 2 * STEP)
    track = Track([u0, p1, p2], id="coast")
    path, = record(track, tmp_path / "coast.ssr")
    frames, _ = open_session(path.read_bytes())
    assert len(frames) == 3
    assert len(frames[0].detections.points) == 1
    assert len(frames[1].detections.points) == 0 and frames[1].tracks[0].flags & 2
    assert len(frames[2].detections.points) == 0 and frames[2].tracks[0].flags & 2


def test_finished_track_that_ended_on_the_first_scan(tmp_path):
    u0_a, _ = _update_at(START, (0.0, 0.0))
    u0_b, _ = _update_at(START, (100.0, 0.0))
    u1_b, _ = _update_at(START + STEP, (101.0, 0.0))
    short = Track([u0_a], id="short")
    longer = Track([u0_b, u1_b], id="long")
    path, = record([short, longer], tmp_path / "early.ssr")
    frames, _ = open_session(path.read_bytes())
    assert len(frames) == 2
    assert len(frames[0].tracks) == 2 and len(frames[0].detections.points) == 2
    assert {int(v) for v in frames[0].detections.links[0]} == {t.id for t in frames[0].tracks}
    assert len(frames[1].tracks) == 1 and len(frames[1].detections.points) == 1


def test_finished_tracks_with_thousands_of_tracks(tmp_path):
    model = _det_model()
    tracks = [Track([_update_at(START, (float(i * 10), 0.0), model)[0]], id=f"t{i}") for i in range(1100)]
    with pytest.warns(UserWarning, match="1,024"):
        path, = record(tracks, tmp_path / "many.ssr")
    frames, _ = open_session(path.read_bytes())
    assert len(frames) == 1
    assert len(frames[0].tracks) == 1024
    assert frames[0].detections is not None and len(frames[0].detections.points) == 1024
    assert {int(v) for v in frames[0].detections.links[0]} == {t.id for t in frames[0].tracks}


def test_finished_tracks_shared_detection_single_and_compare(tmp_path):
    model = _det_model()
    shared = Detection(np.array([[50.0], [60.0]]), timestamp=START, measurement_model=model)
    u1, _ = _update_at(START, (49.0, 60.0), model, detection=shared)
    u2, _ = _update_at(START, (51.0, 60.0), model, detection=shared)
    t1, t2 = Track([u1], id="a"), Track([u2], id="b")

    # Single tracker: both tracks keep their link to the shared detection.
    single_path, = record([t1, t2], tmp_path / "shared_single.ssr")
    single_frames, _ = open_session(single_path.read_bytes())
    d = single_frames[0].detections
    assert d is not None and len(d.points) == 2
    assert {int(v) for v in d.links[0]} == {t.id for t in single_frames[0].tracks}
    assert np.allclose(d.points[0, :2], [50.0, 60.0])
    assert np.allclose(d.points[1, :2], [50.0, 60.0])

    # Comparison: both trackers share one row for the same detection object.
    cmp_path, = record([t1], tmp_path / "shared_cmp.ssr", compare=[t2])
    cmp_frames, _ = open_session(cmp_path.read_bytes())
    cd = cmp_frames[0].detections
    assert cd is not None and len(cd.points) == 1
    assert int(cd.links[0][0]) == cmp_frames[0].pair[0].tracks[0].id
    assert int(cd.links[1][0]) == cmp_frames[0].pair[1].tracks[0].id


def test_singular_and_plural_python_messages():
    from stonesoup_webgpu.fixing import _claims
    from stonesoup_webgpu.scoring import Consistency, MonteCarlo, Score

    one_update = Consistency.of(3.0, 3, 1)
    assert "1 update):" in str(one_update)
    one_score = Score("One", scans=1, nis=one_update, tracks={"T-01": one_update})
    assert "One: 1 scan, 1 scored track" in str(one_score)
    two_score = Score("Two", scans=2, nis=Consistency.of(6.0, 6, 2), tracks={"T-01": one_update, "T-02": one_update})
    assert "Two: 2 scans, 2 scored tracks" in str(two_score)
    assert str(MonteCarlo([one_score], one_update, np.empty((0, 4)), np.empty((0, 4)))).startswith("1 run\n")
    assert "1 track-scan where" in _claims(1, 1.0, 1.0, float("nan"), float("nan"))[0]
    assert "2 track-scans where" in _claims(2, 1.0, 1.0, float("nan"), float("nan"))[0]


def test_handle_show_docstring_notes_two_scan_limit():
    from stonesoup_webgpu.monitor import MonitorHandle

    assert "two scans" in (MonitorHandle.show.__doc__ or "")
