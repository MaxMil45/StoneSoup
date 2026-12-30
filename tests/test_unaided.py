"""try_fix() without a cause, when the viewer names none: it tries every change and prefers "can't tell"."""

import random

import numpy as np
import pytest
from stonesoup.types.groundtruth import GroundTruthPath, GroundTruthState

from scripts.check_fixes import CASES, HELD_OUT, TUNE, scenario
from stonesoup_webgpu import record, try_fix
from stonesoup_webgpu.fixing import ALIKE, CLEAR, EXPLAINS, MARGIN, TWICE, UNSURE, Candidate, _alerts, _lead, _Study
from stonesoup_webgpu.reader import open_session

LINEAR, RADAR, _ = TUNE


def make(name, setting, seed):
    return scenario(seed, setting, **CASES[name][1])


def study(tracker, truths=None):
    return _Study(tracker, truths, dict(truth_gate=1e6))


@pytest.fixture(scope="module")
def found():
    tracker, truths = make("range 10 sd", RADAR, 10215)
    return try_fix(tracker, truths, truth_gate=1e6), truths


def test_an_unnamed_cause_is_found_and_the_output_says_how(found, tmp_path):
    fix, truths = found
    assert fix.searched and fix.cause == "range" and fix.verdict == EXPLAINS, fix
    assert "not named by the viewer" in str(fix) and "likely cause" not in str(fix)
    before, after = fix.replays
    record(before, tmp_path / "fix.ssr", compare=after, truths=truths, truth_gate=1e6, fix=fix)
    saved = open_session((tmp_path / "fix.ssr").read_bytes())[1]["fix"]
    assert saved["cause"] == "range" and saved["reason"].startswith("The viewer names no cause")
    assert set(saved) == {
        "cause", "verdict", "reason", "run", "sensor", "scans", "change", "before", "after", "session_id"
    }  # fmt: skip


def test_a_cause_that_is_given_or_named_is_not_searched_for():
    tracker, truths = make("range 10 sd", RADAR, 10215)
    fix = try_fix(tracker, truths, cause="range", truth_gate=1e6)
    assert fix.verdict == EXPLAINS and not fix.searched and "likely cause 'range'" in str(fix)
    tracker, truths = make("R low x9", LINEAR, 10008)
    fix = try_fix(tracker, truths, truth_gate=1e6)
    assert fix.verdict == EXPLAINS and not fix.searched and "likely cause 'noise'" in str(fix)


def test_nothing_is_rerun_without_an_alert(monkeypatch):
    work = study(*make("healthy 4", LINEAR, 11301))
    assert not _alerts(work.frames)
    monkeypatch.setattr(work.bench, "run", lambda *a, **k: pytest.fail("a rerun without an alert"))
    fix = work.judge(None)
    assert fix.cause is None and not fix.searched and fix.reason == "The run has no alert with a known cause."


@pytest.mark.parametrize(("name", "seed"), [("late, 1 target", 10020), ("late, formation", 10021), ("outlier", 10017)])
def test_a_fault_that_no_change_is_right_for_is_not_confirmed(name, seed):
    fix = study(*make(name, LINEAR, seed)).judge(None)
    assert fix.verdict != EXPLAINS, fix


def test_the_truth_may_be_missing(found):
    tracker, truths = make("range 10 sd", RADAR, 10215)
    fix = try_fix(tracker, truth_gate=1e6)
    assert (fix.verdict, fix.cause) == (EXPLAINS, "range") and np.isnan(fix.errors).all()
    assert fix.change.size == pytest.approx(found[0].change.size)
    # Truth with NaN is refused, as before.
    tracker, truths = make("range 10 sd", RADAR, 10215)
    broken = [GroundTruthPath([GroundTruthState([np.nan] * 4, timestamp=s.timestamp) for s in p]) for p in truths]
    with pytest.raises(ValueError, match="finite"):
        try_fix(tracker, broken, truth_gate=1e6)


@pytest.mark.parametrize("empty", [0, 20])
def test_an_empty_scan(empty):
    tracker, truths = make("range 10 sd", RADAR, 10215)
    tracker.detector[empty] = tracker.detector[empty][0], []
    fix = try_fix(tracker, truths, truth_gate=1e6)
    assert (fix.verdict, fix.cause) == (EXPLAINS, "range"), fix


def test_the_order_of_tracks_and_detections_does_not_matter(found):
    for shuffle in (1, 2):
        rng = random.Random(shuffle)
        tracker, truths = make("range 10 sd", RADAR, 10215)
        for _, scan in tracker.detector:
            rng.shuffle(scan)
        fix = study(tracker, truths).judge(None)
        assert (fix.verdict, fix.cause, fix.sensor) == (EXPLAINS, "range", "one")
        assert fix.change.gain == pytest.approx(found[0].change.gain, abs=1e-6)


def test_with_several_sensors_only_truth_tells_whose_clock_is_off():
    fix = study(*make("late, 2 sensors", LINEAR, 10022)).judge(None)
    assert fix.searched and (fix.verdict, fix.cause, fix.sensor) == (EXPLAINS, "clock", "one"), fix
    assert "relative to the other sensors" in fix.reason
    fix = study(make("late, 2 sensors", LINEAR, 10022)[0]).judge(None)
    assert fix.verdict == UNSURE and "which sensor's clock" in fix.reason, fix


def test_a_clock_in_a_formation_is_not_confirmed_when_asked_or_named():
    # A clock and a shared offset look alike here, although the clock leads by 7.
    fix = study(*make("late, formation", RADAR, 10921)).judge("clock")
    assert _lead(fix) > 5 and fix.verdict == UNSURE and "other courses" in fix.reason, fix
    fix = study(*make("late, formation", RADAR, 10921)).judge(None)
    assert fix.verdict == UNSURE and not fix.searched and "fits nearly as well" in fix.reason, fix


def test_an_alert_from_the_first_scan():
    # The first estimates are far off, so there is no scan before the fault.
    tracker, truths = make("healthy 4", LINEAR, 10001)
    for track in tracker.live:
        track.states[0].state_vector = track.states[0].state_vector + np.array([[500], [0], [500], [0]])
    work = study(tracker, truths)
    assert _alerts(work.frames)[0][0] == 0
    fix = work.judge(None)
    assert fix.searched and fix.verdict != EXPLAINS, fix


@pytest.fixture
def staged(monkeypatch):
    """A study whose weighing and judging are replaced: {cause: (gain, best rival's gain)}, all of which pass."""

    def stage(table):
        work = study(*make("range 10 sd", RADAR, 10215))
        weigh = work._weigh

        def fake(cause, wanted=(), swap=False):
            result = weigh(None)
            if cause in table:
                gain, rival = table[cause][2 * swap :][:2]
                result.cause = cause
                result.change, result.rivals = Candidate("shift", gain=gain), [Candidate("clock", gain=rival)]
            return result

        def settle(result):
            if result.change is not None:
                result.verdict = EXPLAINS
            return result

        monkeypatch.setattr(work, "_weigh", fake)
        monkeypatch.setattr(work, "_settle", settle)
        return work.judge(None)

    return stage


def test_two_changes_that_tie_are_not_told_apart(staged):
    fix = staged({"turn": (100, 50), "range": (100, 50)})
    assert fix.verdict == UNSURE and fix.cause is None and "turn, range" in fix.reason
    assert fix.change is None and "no likely cause" in str(fix)
    fix = staged({"range": (100, 100 - CLEAR + 0.1, 100, 100 - TWICE + CLEAR)})
    assert fix.verdict == UNSURE and "clearly better" in fix.reason
    assert staged({"range": (100, 100 - CLEAR)}).verdict == EXPLAINS


@pytest.mark.parametrize(
    ("lead", "swapped", "enough"),
    [
        (10, TWICE - 10, True),
        (10, TWICE - 10.1, False),
        (TWICE, MARGIN - 0.1, True),
        (19, MARGIN - 0.1, False),
        (4.9, 90, False),
    ],
)
def test_a_smaller_lead_counts_when_the_other_half_of_the_scans_agrees(staged, lead, swapped, enough):
    fix = staged({"range": (100, 100 - lead, 100, 100 - swapped)})
    assert (fix.verdict == EXPLAINS) == enough, fix


def test_a_change_that_leads_by_little_on_each_half_is_found():
    work = study(*make("bearing 4 sd", RADAR, 10212))
    fix = work.judge(None)
    assert (fix.verdict, fix.cause) == (EXPLAINS, "bearing") and MARGIN < _lead(fix) < CLEAR, fix


def test_another_change_is_tried_when_the_one_the_viewer_names_fails():
    # The viewer takes this process noise for measurement noise. A trial of the second published batch.
    fix = study(*make("Q low x100", HELD_OUT[0], 800306)).judge(None)
    assert fix.searched and (fix.verdict, fix.cause) == (EXPLAINS, "turn"), fix
    assert "names 'noise', which fails" in fix.reason


def test_a_sensor_that_saw_nothing_in_the_stretch_has_no_change_to_judge():
    work = study(*make("late, 2 sensors", LINEAR, 10022))
    assert work._weigh("clock", ("one",)).change is not None
    assert work._weigh("clock", ("three",)).change is None


def test_truth_finds_the_sensor_whose_clock_is_off():
    # The alert starts with a scan of the sensor whose clock is right.
    fix = study(*make("late, 2 sensors", TUNE[2], 10022)).judge(None)
    assert (fix.verdict, fix.cause, fix.sensor) == (EXPLAINS, "clock", "one"), fix
    assert fix.change.size[0] == pytest.approx(0.75, abs=0.1) and fix.errors[1] < fix.errors[0] / 2


def test_without_truth_the_sensor_whose_clock_is_off_is_not_named():
    # The same trial as above, on its own so that the two can run side by side.
    assert study(make("late, 2 sensors", TUNE[2], 10022)[0]).judge(None).verdict == UNSURE


def test_the_lead_counts_no_change_and_leaves_out_what_was_not_tried(staged):
    fix = staged({"range": (40, -200)})
    assert _lead(fix) == 40
    fix.rivals = [Candidate("clock", problem="none")]
    assert _lead(fix) == 40
    fix.change.problem = "no size"
    assert _lead(fix) == -np.inf


def test_a_clock_and_a_shared_offset_are_not_told_apart_on_one_course(monkeypatch):
    # A late clock in a formation, from the published trials. The two do nearly the same to these targets, so however
    # their lead comes out, it may not decide this.
    work = study(*make("late, formation", HELD_OUT[3], 800221))
    assert work.judge(None).verdict == UNSURE
    result = work._weigh("offset")
    assert work._apart(result) < ALIKE / 2
    result.verdict = EXPLAINS
    result.rivals = []
    monkeypatch.setattr(work, "_weigh", lambda cause: result)
    monkeypatch.setattr(work, "_settle", lambda result: result)
    fix = work.judge(None)
    assert fix.verdict == UNSURE and "other courses" in fix.reason


def test_rounding_does_not_change_the_clock_fit_or_the_verdict():
    # The filter's numeric Jacobian is noisy, so changes near the last digit of a detection move every step of the fit.
    # It once stopped after six steps wherever it was: about 24.2 s on one computer and 23.4 s on another, which
    # moved the shared offset's lead over the clock from 3 to 23, on either side of the 20 that decides. With slopes
    # taken over too short a step it also stopped at no offset at all on some processors.
    found = []
    for nudge in range(4):
        tracker, truths = make("late, formation", HELD_OUT[3], 800221)
        rng = np.random.default_rng(nudge)
        for _, scan in tracker.detector:
            for detection in scan:
                if nudge:
                    vector = detection.state_vector.copy()
                    for row in range(len(vector)):
                        vector[row, 0] = type(vector[row, 0])(float(vector[row, 0]) * (1 + 1e-13 * rng.normal()))
                    detection.state_vector = vector
        work = study(tracker, truths)
        result = work._weigh("clock")
        assert work.judge(None).verdict == UNSURE
        found.append((result.change.size[0], _lead(result)))
    sizes, leads = np.array(found).T
    assert sizes == pytest.approx(24.2, abs=0.2), found
    assert np.ptp(sizes) < 0.003, found
    assert np.all(np.abs(leads) < CLEAR / 2), found


@pytest.mark.parametrize(
    ("name", "cause", "low", "high"),
    [
        ("late, formation", "offset", 0, ALIKE / 2),
        ("late, formation", "clock", 0, ALIKE / 2),
        ("late, 1 target", "clock", 0, 1e-9),
        ("shift 10 sd", "offset", 0.9, 1),
        ("late clock", "clock", 0.9, 1),
    ],
)
def test_how_much_a_clock_and_a_shared_offset_differ(name, cause, low, high):
    work = study(*make(name, LINEAR, 10000 + list(CASES).index(name)))
    assert low <= work._apart(work._weigh(cause)) <= high + 1e-9
