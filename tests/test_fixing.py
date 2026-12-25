"""try_fix() confirms the right change, does not confirm the wrong one, and leaves its input alone."""

import numpy as np
import pytest

from scripts.check_fixes import CASES, TUNE, scenario
from stonesoup_webgpu import record, score, try_fix
from stonesoup_webgpu.fixing import EXPLAINS, UNSURE, Change, _Study

LINEAR, RADAR, GATED = TUNE


def make(name, setting, seed):
    return scenario(seed, setting, **CASES[name][1])


@pytest.mark.parametrize(
    "name, setting, seed, cause, low, high",
    [
        ("R low x9", LINEAR, 10008, "noise", 6, 13),
        ("R low x9", GATED, 10008, "noise", 5, 14),
        ("turn -5", LINEAR, 10003, "turn", 300, 20000),
        ("bearing 10 sd", RADAR, 10013, "bearing", np.radians(-12), np.radians(-8)),
        ("range 10 sd", RADAR, 10015, "range", -240, -160),
    ],
)
def test_the_right_change_is_confirmed_with_its_size(name, setting, seed, cause, low, high):
    tracker, truths = make(name, setting, seed)
    fix = try_fix(tracker, truths, cause=cause, truth_gate=1e6)
    assert fix.verdict == EXPLAINS, fix
    assert low < fix.change.size[0] < high and fix.change.low < fix.change.size < fix.change.high
    assert fix.after.alert_rate < fix.before.alert_rate / 2
    assert fix.errors[1] < 1.2 * fix.errors[0] and EXPLAINS in str(fix)


def test_a_shared_offset_is_taken_off_and_both_runs_can_be_replayed(tmp_path):
    tracker, truths = make("shift 10 sd", LINEAR, 10011)
    fix = try_fix(tracker, truths, cause="offset", truth_gate=1e6)
    assert fix.verdict == EXPLAINS, fix
    assert np.hypot(*fix.change.size) == pytest.approx(80, abs=20)
    before, after = fix.replays
    a, b = score(before, compare=after)
    assert a.nis.ratio == pytest.approx(fix.before.nis.ratio) and b.nis.ratio == pytest.approx(fix.after.nis.ratio)
    before, after = fix.replays  # New ones each time, as a replay can be read once.
    assert record(before, tmp_path / "both.ssr", compare=after, truths=truths, truth_gate=1e6)


@pytest.mark.parametrize("name, setting, seed", [("turn -5", LINEAR, 10003), ("bearing 10 sd", RADAR, 10013)])
def test_more_noise_is_not_confirmed_when_noise_is_not_the_cause(name, setting, seed):
    tracker, truths = make(name, setting, seed)
    fix = try_fix(tracker, truths, cause="noise", truth_gate=1e6)
    assert fix.verdict != EXPLAINS and fix.change.nis.ratio < fix.unchanged.ratio / 2  # Although the alert shrinks.


@pytest.mark.parametrize("setting, seconds", [(LINEAR, 0.64), (RADAR, 9.08), (GATED, 1.0)])
def test_a_late_clock_is_taken_off_the_timestamps(tmp_path, setting, seconds):
    tracker, truths = make("late clock", setting, 10016)
    scans = tracker.detector
    kept = [(time, {id(d): d.timestamp for d in scan}) for time, scan in scans]
    fix = try_fix(tracker, truths, cause="clock", truth_gate=1e6)
    assert fix.verdict == EXPLAINS and fix.change.size[0] == pytest.approx(seconds, rel=0.25), fix
    assert fix.errors[1] < fix.errors[0] / 1.5 and " s (95%" in fix.change.text
    assert [(time, {id(d): d.timestamp for d in scan}) for time, scan in scans] == kept
    # Both replays have the scan times of the recording, also where corrected scans changed places.
    before, after = fix.replays
    a, b = score(before, truths, compare=after, truth_gate=1e6)
    assert b.rmse == pytest.approx(fix.after.rmse) and b.rmse < a.rmse
    assert before.times == after.times == [time for time, _ in scans]


def test_an_early_clock_has_the_other_sign():
    tracker, truths = make("early 5 sd", RADAR, 10019)
    fix = try_fix(tracker, truths, cause="clock", truth_gate=1e6)
    assert fix.verdict == EXPLAINS and fix.change.high[0] < 0, fix


@pytest.mark.parametrize("name, seed", [("late, 1 target", 10020), ("late, formation", 10021)])
@pytest.mark.parametrize("cause", ["clock", "offset"])
def test_targets_on_one_course_do_not_tell_a_clock_from_an_offset(name, seed, cause):
    tracker, truths = make(name, LINEAR, seed)
    fix = try_fix(tracker, truths, cause=cause, truth_gate=1e6)
    assert fix.verdict == UNSURE and "tell a clock from a shared offset" in fix.reason, fix


def test_a_clock_offset_beside_another_sensor_is_relative_and_needs_scans_of_its_own():
    tracker, truths = make("late, 2 sensors", LINEAR, 10022)
    fix = try_fix(tracker, truths, cause="clock", truth_gate=1e6)
    assert fix.verdict == EXPLAINS and fix.change.start == 0 and "relative to the other sensors" in fix.reason
    tracker, truths = make("late clock", LINEAR, 10016)
    for _, scan in tracker.detector:
        scan[0].metadata["sensor_id"] = "two"
    fix = try_fix(tracker, truths, cause="clock", truth_gate=1e6)
    assert fix.verdict == UNSURE and "detections from one sensor" in fix.reason, fix


def test_a_healthy_tracker_needs_nothing():
    fix = try_fix(*make("healthy 4", LINEAR, 10001), truth_gate=1e6)
    assert fix.cause is None and fix.after is None and fix.verdict == UNSURE
    with pytest.raises(ValueError, match="no second run"):
        fix.replays  # noqa: B018


def test_the_tracker_and_its_detections_are_not_changed():
    tracker, truths = make("bearing 10 sd", RADAR, 10013)
    scans = tracker.detector
    kept = [(d, d.state_vector.copy(), d.measurement_model, dict(d.metadata)) for _, scan in scans for d in scan]
    noise = np.array(scans[0][1][0].measurement_model.noise_covar)
    offset = np.array(scans[0][1][0].measurement_model.translation_offset, dtype=float)
    motion = np.array(tracker.predictor.transition_model.covar(time_interval=scans[1][0] - scans[0][0]))
    assert try_fix(tracker, truths, truth_gate=1e6).change is not None
    assert tracker.detector is scans and [len(t) for t in tracker.live] == [1] * 4
    for detection, vector, model, metadata in kept:
        assert np.array_equal(detection.state_vector, vector) and detection.metadata == metadata
        assert detection.measurement_model is model
    assert np.array_equal(model.noise_covar, noise) and np.array_equal(model.translation_offset, offset)
    assert np.array_equal(tracker.predictor.transition_model.covar(time_interval=scans[1][0] - scans[0][0]), motion)


def test_a_change_of_noise_reaches_the_models_once():
    tracker, _ = make("healthy 4", GATED, 10001)
    step = tracker.detector[1][0] - tracker.detector[0][0]
    motion = np.array(tracker.data_associator.hypothesiser.predictor.transition_model.covar(time_interval=step))
    bench = _Study(tracker, None, {}).bench
    changed = bench.build(Change("process", (4.0,), "one"))
    found = changed.data_associator.hypothesiser.predictor.transition_model.covar(time_interval=step)
    assert np.allclose(found, 4 * motion)  # The parts of a combined model are not scaled as well.
    changed = bench.build(Change("measurement", (9.0,), "one"))
    _, scan = next(iter(changed.detector))
    assert np.allclose(next(iter(scan)).measurement_model.covar(), 9 * 100 * np.eye(2))


def test_a_detector_that_can_be_read_once_is_recorded():
    tracker, _ = make("R low x9", LINEAR, 10008)
    tracker.detector = iter(tracker.detector)
    assert try_fix(tracker).cause == "noise"
    with pytest.raises(ValueError, match="no scans"):
        try_fix(tracker)


def test_what_can_not_be_rerun_is_refused():
    tracker, _ = make("healthy 1", LINEAR, 1)
    for _ in tracker:
        pass
    tracker.tracks = set(tracker.live)
    with pytest.raises(ValueError, match="already run"):
        try_fix(tracker)
    with pytest.raises(TypeError, match="needs a tracker with a detector"):
        try_fix(iter([]))
    with pytest.raises(ValueError, match="cause must be one of"):
        try_fix(tracker, cause="weather")
    tracker, _ = make("healthy 1", LINEAR, 1)
    tracker.feed = (x for x in ())
    with pytest.raises(TypeError, match="can't be copied"):
        try_fix(tracker)
