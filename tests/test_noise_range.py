"""The range of a confirmed noise factor: it holds its size, changes no verdict, and is left out when it can't be had."""

import json
from math import isfinite, isnan

import numpy as np
import pytest

from scripts.check_fixes import CASES, HELD_OUT, TUNE, scenario
from stonesoup_webgpu import fixing, try_fix
from stonesoup_webgpu.fixing import EXPLAINS, UNSURE, Change, _refine, _Study
from stonesoup_webgpu.monitor import _fix_metadata

LINEAR, _, GATED = TUNE
OPTIONS = dict(truth_gate=1e6)


def make(name="R low x9", setting=LINEAR, seed=10008):
    return scenario(seed, setting, **CASES[name][1])


@pytest.fixture(scope="module")
def judged():
    """A study whose noise factor is confirmed, before it gets its range."""
    study = _Study(*make(), OPTIONS)
    return study, study.judge("noise")


def refined(judged):
    study, before = judged
    fix = study.judge("noise")
    _refine(study, fix)
    assert (fix.verdict, fix.after, fix.errors) == (before.verdict, before.after, before.errors)
    assert fix.change.gain == before.change.gain and fix.change.nis == before.change.nis
    assert study.judge("noise").change == before.change  # Nothing that the study keeps was changed.
    return fix


def unavailable(judged, why):
    fix = refined(judged)
    assert fix.verdict == EXPLAINS and isnan(fix.change.low[0]) and isnan(fix.change.high[0])
    assert why in fix.change.no_range and "range unavailable" in fix.reason and why in str(fix)
    assert "95%" not in fix.reason and fix.change.size[0] > 1
    saved = json.loads(json.dumps(_fix_metadata(fix), allow_nan=False))["change"]
    assert saved["low"] == saved["high"] == [None] and why in saved["note"]


@pytest.mark.parametrize(
    "name, setting, seed, cause, true, level",
    [
        ("R low x9", LINEAR, 10008, "noise", 9, "about 95%"),
        ("R low x9", GATED, 10008, "noise", 9, "about 95%"),
        ("Q low x100", HELD_OUT[2], 960002, "turn", 100, "about 88%"),
    ],
)
def test_the_range_holds_its_size_and_says_how_often_it_is_right(name, setting, seed, cause, true, level):
    fix = try_fix(*make(name, setting, seed), cause=cause, **OPTIONS)
    change = fix.change
    assert fix.verdict == EXPLAINS and change.low[0] < change.size[0] < change.high[0]
    assert change.low[0] < true < change.high[0]
    assert level in change.text and change.text in fix.reason and "In simulated runs" in str(fix)
    saved = _fix_metadata(fix)["change"]
    assert f"{saved['level']:.0%}" in level and saved["note"] == change.note and len(change.note) < 400


def test_only_a_confirmed_factor_gets_the_range(judged):
    fix = refined(judged)
    assert isfinite(fix.change.level) and fix.change.rerun == judged[1].change.size[0]
    factors = [r for r in fix.rivals if r.kind in ("process", "everything") and not r.problem]
    assert factors and all("rough range" in r.text and "too narrow" in r.note for r in factors)
    fix = try_fix(*make("turn -5", seed=10003), cause="noise", **OPTIONS)
    assert fix.verdict != EXPLAINS and "rough range" in fix.change.text and "too narrow" in str(fix)
    assert _fix_metadata(fix)["change"]["level"] is None


@pytest.mark.parametrize("limit, why", [("MOST_RERUNS", "too many reruns"), ("MOST_SECONDS", "too long")])
def test_the_work_has_a_limit(judged, monkeypatch, limit, why):
    monkeypatch.setattr(fixing, limit, 5 if limit == "MOST_RERUNS" else 0.0)
    unavailable(judged, why)


def test_very_many_detections_stop_at_the_limit(judged, monkeypatch):
    study, _ = judged
    model = study.bench.scans[0][1][0].measurement_model
    many = [(t, scan * 100) for t, scan in study.bench.scans]
    assert model is not None and len(many[0][1]) == 400
    monkeypatch.setattr(fixing, "MOST_SECONDS", 0.05)
    monkeypatch.setattr(study.bench, "scans", many)
    unavailable(judged, "too long")


def test_odd_detections_and_failing_reruns_give_no_range(judged, monkeypatch):
    study, _ = judged
    real, scans = study.bench.run, study.bench.scans

    class Odd:
        def __init__(self, *values):
            self.state_vector = np.array([values], dtype=float).T

    for odd, why in ((Odd(1, 2, 3), "different kinds"), (Odd(np.nan, 1), "cover an area")):
        monkeypatch.setattr(study.bench, "scans", [(scans[0][0], [*scans[0][1], odd]), *scans[1:]])
        unavailable(judged, why)
    monkeypatch.setattr(study.bench, "scans", scans)
    monkeypatch.setattr(study.bench, "run", lambda change, **_: {} if change.size[0] > 12 else real(change))
    unavailable(judged, "fails")


def test_a_range_without_an_end_is_not_cut_off(judged, monkeypatch):
    study, _ = judged
    real = study.bench.run
    monkeypatch.setattr(study.bench, "run", lambda change, **_: real(change._replace(size=(9.0,))))
    unavailable(judged, "too many reruns")


def test_a_second_sensor_makes_the_range_rough(judged, monkeypatch):
    monkeypatch.setattr(judged[0], "sensors", {"one", "two"})
    fix = refined(judged)
    assert "rough range" in fix.change.text and "too narrow" in fix.change.note


def test_a_cancelled_range_leaves_the_tracker_as_it_was(judged, monkeypatch):
    tracker, truths = make()
    real, calls = fixing.Bench.run, []

    def run(self, change=Change(), end=None, **options):  # noqa: B008
        if "until" in options:
            calls.append(change)
            if len(calls) == 8:
                raise KeyboardInterrupt
        return real(self, change, end, **options)

    monkeypatch.setattr(fixing.Bench, "run", run)
    with pytest.raises(KeyboardInterrupt):
        try_fix(tracker, truths, cause="noise", **OPTIONS)
    monkeypatch.undo()
    assert try_fix(tracker, truths, cause="noise", **OPTIONS).change == refined(judged).change


def test_a_factor_counts_from_its_first_scan(judged):
    study, _ = judged
    plain = study.bench.run()
    for kind in ("measurement", "process"):
        run = study.bench.run(Change(kind, (9.0,), "one", 20))
        same = {p[0]: np.allclose(run[p].covar, plain[p].covar) for p in plain}
        assert all(same[i] for i in range(20)) and not any(same[i] for i in range(20, 42))


@pytest.mark.parametrize("part, confirmed", [(slice(14, None), True), (slice(0, 15), False), (slice(0, 1), False)])
def test_a_fault_at_the_first_or_last_scan_and_a_single_scan(part, confirmed):
    tracker, truths = make()
    tracker.detector = tracker.detector[part]
    fix = try_fix(tracker, truths, cause="noise", **OPTIONS)
    assert fix.verdict == (EXPLAINS if confirmed else UNSURE), fix
    assert confirmed or fix.change is None or not isfinite(fix.change.level)
    if confirmed:
        assert fix.change.low[0] < 9 < fix.change.high[0]


def test_missing_detections_and_empty_scans_keep_a_range():
    tracker, truths = make()
    keep = np.random.default_rng(1)
    tracker.detector = [
        (t, [d for d in scan if keep.random() < 0.8] if i % 9 else []) for i, (t, scan) in enumerate(tracker.detector)
    ]
    change = try_fix(tracker, truths, cause="noise", **OPTIONS).change
    assert change.low[0] < 9 < change.high[0] and isfinite(change.level)
    tracker.detector = []
    with pytest.raises(ValueError, match="no scans"):
        try_fix(tracker, truths, cause="noise", **OPTIONS)
