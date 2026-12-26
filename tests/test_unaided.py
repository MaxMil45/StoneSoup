"""try_fix() without a cause, when the viewer names none: it tries every change and prefers "can't tell"."""

import random

import numpy as np
import pytest
from stonesoup.types.groundtruth import GroundTruthPath, GroundTruthState

from scripts.check_fixes import CASES, TUNE, scenario
from stonesoup_webgpu import record, try_fix
from stonesoup_webgpu.fixing import CLEAR, EXPLAINS, UNSURE, Candidate, _alerts, _lead, _Study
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


def test_a_clock_that_only_the_viewer_names_needs_the_larger_lead():
    # A formation, in which a clock and a shared offset look alike.
    assert study(*make("late, formation", RADAR, 10921)).judge("clock").verdict == EXPLAINS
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

        def fake(cause):
            result = weigh(None)
            if cause in table:
                gain, rival = table[cause]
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
    fix = staged({"turn": (100, 50), "offset": (100, 50)})
    assert fix.verdict == UNSURE and fix.cause is None and "turn, offset" in fix.reason
    assert fix.change is None and "no likely cause" in str(fix)
    fix = staged({"offset": (100, 100 - CLEAR + 0.1)})
    assert fix.verdict == UNSURE and "clearly better" in fix.reason
    assert staged({"offset": (100, 100 - CLEAR)}).verdict == EXPLAINS


def test_the_lead_counts_no_change_and_leaves_out_what_was_not_tried(staged):
    fix = staged({"offset": (40, -200)})
    assert _lead(fix) == 40
    fix.rivals = [Candidate("clock", problem="none")]
    assert _lead(fix) == 40
    fix.change.problem = "no size"
    assert _lead(fix) == -np.inf
