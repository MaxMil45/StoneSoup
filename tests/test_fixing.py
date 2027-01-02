"""try_fix() confirms the right change, does not confirm the wrong one, and leaves its input alone."""

from types import SimpleNamespace

import numpy as np
import pytest

from scripts.check_fixes import CASES, TUNE, scenario
from stonesoup_webgpu import record, score, try_fix
from stonesoup_webgpu.fixing import (
    EXPLAINS,
    UNSURE,
    Change,
    Seen,
    _claims,
    _clock_step,
    _edit,
    _fit_offset,
    _matched,
    _Study,
)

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


@pytest.mark.parametrize("setting, seconds, seed", [(LINEAR, 0.64, 10016), (RADAR, 9.08, 10016), (GATED, 1.0, 10000)])
def test_a_late_clock_is_taken_off_the_timestamps(tmp_path, setting, seconds, seed):
    tracker, truths = make("late clock", setting, seed)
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
    tracker, truths = make("early 5 sd", RADAR, 10001)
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


def test_only_the_detections_without_a_sensor_id_change_beside_a_named_sensor():
    tracker, truths = make("late, 2 sensors", LINEAR, 10022)
    named = _Study(tracker, truths, {"truth_gate": 1e6})
    tracker, truths = make("late, 2 sensors", LINEAR, 10022)
    late = try_fix(make("late, 2 sensors", LINEAR, 10022)[0], truths, cause="clock", truth_gate=1e6)
    for _, scan in tracker.detector:
        for detection in scan:
            if detection.metadata["sensor_id"] == late.sensor:
                del detection.metadata["sensor_id"]
    study = _Study(tracker, truths, {"truth_gate": 1e6})
    assert None in study.sensors and len(study.sensors) == len(named.sensors) == 2
    for kind, size in (("clock", (1.0,)), ("shift", (50.0, 50.0)), ("measurement", (4.0,))):
        moved = 0
        for (time, scan), (now, edited) in zip(study.bench.scans, _edit(study.bench.scans, Change(kind, size))):
            for old, new in zip(scan, edited):
                assert (new is not old) == (old.metadata.get("sensor_id") is None), kind
                moved += new is not old
            assert (now != time) == (kind == "clock" and any(d.metadata.get("sensor_id") is None for d in scan))
        assert moved, kind
    fix = try_fix(tracker, truths, cause="clock", truth_gate=1e6)
    assert fix.sensor is None and fix.verdict == late.verdict == EXPLAINS, fix
    assert fix.change.size == pytest.approx(late.change.size)


def test_perfect_detections_have_no_size_for_the_noise():
    tracker, truths = make("healthy 4", LINEAR, 10001)
    study = _Study(tracker, truths, {"truth_gate": 1e6})
    places = tuple(sorted(study.base))[:20]
    for place in places:
        seen = study.base[place]
        study.base[place] = seen._replace(white=seen.white * 0, nis=0.0, miss=seen.miss * 0)
    found, share, _ = study.candidate("everything", "one", (0,), None, places, places)
    assert found.size == () and "miss their predictions" in found.problem and share == 0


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


def test_clock_step_stays_between_scan_crossings():
    crossings = np.array([2.0, 4.0, 6.0])
    # Near 4.0 from below, a forward step of 0.2 would cross it; step back instead.
    step = _clock_step(3.95, 0.2, crossings)
    assert step < 0 and 3.95 + step > 2.0
    # Away from any crossing, keep the requested step.
    assert _clock_step(3.0, 0.02, crossings) == pytest.approx(0.02)
    # No crossings (all scans shifted together): keep the requested step.
    assert _clock_step(3.95, 0.02, np.array([])) == pytest.approx(0.02)


def test_offset_range_widens_for_overdispersed_residuals():
    places = [(i, 0) for i in range(10)]
    eye = np.eye(2)
    slope = np.array([1.0, 0.0])

    def make_run(scale):
        rng = np.random.default_rng(0)
        base_noise = rng.normal(0, 1, (10, 2))
        base_noise[:, 0] -= base_noise[:, 0].mean()  # Known optimum at offset 0.

        def attempt(size):
            x = size[0]
            out = {}
            for i, p in enumerate(places):
                miss = scale * base_noise[i] + x * slope
                nis = float(miss @ miss)
                out[p] = Seen(miss, eye, miss, nis, -nis / 2, 0, np.zeros(4))
            return out

        return attempt

    unit = make_run(1.0)
    over = make_run(3.0)
    (_, (lo1,), (hi1,)), _ = _fit_offset(unit, unit((0.0,)), places, [0.1])
    (_, (lo3,), (hi3,)), _ = _fit_offset(over, over((0.0,)), places, [0.1])
    assert (hi3 - lo3) > 2.0 * (hi1 - lo1)


def test_an_offset_fit_measures_its_slopes_again():
    places = [(i, 0) for i in range(6)]
    eye = np.eye(2)

    def attempt(size):
        x = size[0]
        # Nonlinear residual whose slope changes away from 0, exact root at x = 2.0.
        miss = np.array([(x - 2.0) * (1.0 + 0.25 * x), 0.0])
        nis = float(miss @ miss)
        return {p: Seen(miss, eye, miss, nis, -nis / 2, 0, np.zeros(4)) for p in places}

    (size, _, _), _ = _fit_offset(attempt, attempt((0.0,)), places, [0.1])
    assert abs(size[0] - 2.0) < 0.02


@pytest.mark.parametrize("curve, settles", [(2.0, True), (0.5, False)])
def test_a_clock_fit_that_is_still_on_its_way_has_no_size(curve, settles):
    # Far from the answer each step moves the offset by about ``curve`` seconds, so the answer is 12 or 48 steps away.
    places = [(i, 0) for i in range(6)]

    def attempt(size):
        miss = np.array([curve * (1 - np.exp((24 - size[0]) / curve))])
        return {p: Seen(miss, np.eye(1), miss, float(miss @ miss), 0.0, 0, np.zeros(4)) for p in places}

    found, problem = _fit_offset(attempt, attempt((0.0,)), places, [0.01], 100.0)
    if settles:
        assert found[0][0] == pytest.approx(24, abs=0.1), problem
    else:
        assert found is None and "do not settle" in problem


def test_an_offset_fit_that_goes_round_in_circles_has_no_size():
    # On each side of 5 m the detections belong to other tracks, and either side points across to the other.
    places = [(i, 0) for i in range(6)]
    asked = []

    def attempt(size):
        asked.append(size[0])
        miss = np.array([size[0] - (8 if size[0] < 5 else 2)])
        return {p: Seen(miss, np.eye(1), miss, float(miss @ miss), 0.0, 0, np.zeros(4)) for p in places}

    found, problem = _fit_offset(attempt, attempt((0.0,)), places, [0.1])
    assert found is None and "do not settle" in problem
    assert {round(size) for size in asked} == {0, 2, 8}


def _run(sd, east, scans=range(4), truth=True):
    """A run of one track: its frames, scored updates and the place of each detection, as _matched() takes them."""
    detections = {i: object() for i in scans}
    # In two dimensions the viewer gets a made-up height variance of 1 m2, which is no part of the claim.
    row = SimpleNamespace(id=1, cov=(sd**2, 0, 0, 0, 0, 1), mean=(east, 0, 0, 0, 0, 0), state_dim=4)
    frames = [SimpleNamespace(tracks=[row], truth=[(0,) * 6] if truth else None) for _ in range(max(scans) + 1)]
    updates = [(float(i), 1, 0.0, 2, None, detections[i]) for i in scans]
    return frames, updates, {id(d): (i, 0) for i, d in detections.items()}


def test_the_report_shows_an_estimate_that_only_claims_more_uncertainty():
    found = _matched(_run(5, 3), _run(20, 3))
    assert found == (4, 5, 20, 3, 3)
    text = "\n".join(_claims(*found))
    assert "5 m before, 20 m after" in text and "3 m before, 3 m after" in text


def test_the_claimed_uncertainty_counts_height_only_for_a_tracker_that_has_it():
    run = _run(0.1, 0)
    assert _matched(run, run)[1] == pytest.approx(0.1)
    run[0][0].tracks[0].state_dim = 6
    assert _matched(run, run)[1] == pytest.approx(np.sqrt(1.01))


def test_a_clock_offset_of_one_whole_scan_keeps_every_detection():
    # The corrected scans of one sensor then have the times of the other sensor's scans.
    work = _Study(*make("late, 2 sensors", LINEAR, 10022), dict(truth_gate=1e6))
    after, frames, updates, _, index = work._rescore(Change("clock", (1.0,), "one"))
    assert all(frame.tracks for frame in frames)
    assert _matched((work.frames, work.updates, work.index), (frames, updates, index))[0] == 168
    assert after.rmse < work.before.rmse


def test_the_report_without_truth_says_there_is_nothing_to_compare_with():
    found = _matched(_run(5, 3, truth=False), _run(4, 1, truth=False))
    assert found[:3] == (4, 5, 4) and np.isnan(found[3:]).all()
    assert "no truth to compare it with" in "\n".join(_claims(*found))


def test_the_report_says_when_no_track_scans_match():
    found = _matched(_run(5, 3, range(2)), _run(5, 3, range(2, 4)))
    assert found[0] == 0 and np.isnan(found[1:]).all()
    assert "can't be compared" in "\n".join(_claims(*found))


def test_the_report_shows_a_real_improvement():
    tracker, truths = make("late clock", LINEAR, 10016)
    fix = try_fix(tracker, truths, cause="clock", truth_gate=1e6)
    count, before, after, error_before, error_after = fix.matched
    assert count > 100 and error_after < error_before / 4 and after < 1.2 * before
    assert f"Claimed position uncertainty: {before:.3g} m before, {after:.3g} m after" in str(fix)


def test_radar_offset_edit_keeps_plain_floats_and_angle_types():
    from datetime import datetime, timezone

    from stonesoup.models.measurement.nonlinear import CartesianToBearingRange
    from stonesoup.types.angle import Bearing
    from stonesoup.types.detection import Detection

    radar = CartesianToBearingRange(4, (0, 2), np.diag([np.radians(1.0) ** 2, 20.0**2]))
    now = datetime(2027, 1, 1, tzinfo=timezone.utc)
    plain = Detection([0.5, 1000.0], timestamp=now, measurement_model=radar)
    plain_obj = Detection(
        np.array([[np.float64(0.5)], [np.float64(1000.0)]], dtype=object), timestamp=now, measurement_model=radar
    )
    angled = Detection([Bearing(0.5), 1000.0], timestamp=now, measurement_model=radar)

    scans = [(now, [plain, plain_obj, angled])]
    _, edited = _edit(scans, Change("bearing", (0.1,), start=0))[0]

    for det in edited[:2]:
        assert det.state_vector.dtype == np.float64
        # Without the fix, casting plain floats to object crashes pol2cart with no callable cos method.
        assert np.all(np.isfinite(radar.inverse_function(det)))
        assert float(det.state_vector[0, 0]) == pytest.approx(0.4)
    assert edited[2].state_vector.dtype == object
    assert isinstance(edited[2].state_vector[0, 0], Bearing)
    assert np.all(np.isfinite(radar.inverse_function(edited[2])))
    assert float(edited[2].state_vector[0, 0]) == pytest.approx(0.4)
