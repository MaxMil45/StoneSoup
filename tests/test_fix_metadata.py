"""Passing a finished try_fix() result through record()/SSR2 metadata, plus old sessions and bad numbers."""

import json
from math import inf, nan, radians
from pathlib import Path

import pytest

from scripts.check_fixes import CASES, TUNE, scenario
from stonesoup_webgpu import record, try_fix
from stonesoup_webgpu.fixing import EXPLAINS, UNSURE, Candidate, Fix
from stonesoup_webgpu.monitor import _fix_metadata
from stonesoup_webgpu.reader import open_session
from stonesoup_webgpu.scoring import Consistency, Score

_, RADAR, _ = TUNE


def test_fix_passed_to_record_round_trips_in_ssr2(tmp_path):
    tracker, truths = scenario(10013, RADAR, **CASES["bearing 10 sd"][1])
    fix = try_fix(tracker, truths, cause="bearing", truth_gate=1e6, name="Harbour radar")
    assert fix.verdict == EXPLAINS
    assert "How often this check is right was measured on simulated data only." in str(fix)

    before, after = fix.replays
    out = tmp_path / "with_fix.ssr"
    record(before, out, compare=after, truths=truths, name="Before", compare_name="After", truth_gate=1e6, fix=fix)
    _, meta = open_session(out.read_bytes())

    from scripts.audit_recordings import audit

    case = {"source": "simulated", "expected": "bearing", "file": out}
    counts = audit([case])["simulated"]["bearing"]
    assert counts["correct_cause"] == counts["total"] == 1
    assert sum(v for k, v in counts.items() if k.startswith("nis_")) == 1
    assert audit([dict(case, expected="clean")])["simulated"]["clean"]["wrong_cause"] == 1
    with pytest.raises(ValueError, match="Duplicate"):
        audit([case, case])

    duplicate = tmp_path / "copy.ssr"
    duplicate.write_bytes(out.read_bytes())
    with pytest.raises(ValueError, match="Duplicate session"):
        audit([case, dict(case, file=duplicate)])

    saved = meta["fix"]
    assert saved["session_id"] == meta["session_id"]
    assert saved["cause"] == "bearing"
    assert saved["verdict"] == EXPLAINS
    assert saved["run"] == "Harbour radar"
    assert saved["change"]["kind"] == "bearing"
    assert saved["change"]["unit"] == "deg"
    assert saved["change"]["size"][0] == pytest.approx(fix.change.size[0] * 180 / 3.141592653589793)
    assert saved["before"]["alerts"] == pytest.approx(fix.before.alert_rate)
    assert saved["after"]["alerts"] == pytest.approx(fix.after.alert_rate)

    # Without fix=, metadata omits the key entirely.
    before, after = fix.replays
    plain = tmp_path / "plain.ssr"
    record(before, plain, compare=after, truth_gate=1e6)
    _, plain_meta = open_session(plain.read_bytes())
    assert "fix" not in plain_meta
    with pytest.raises(ValueError, match="session"):
        audit([dict(case, file=plain)])


def test_position_change_matches_truth_across_reordered_tracks():
    from types import SimpleNamespace as Row

    from scripts.audit_recordings import position_change

    def side(points):
        return Row(tracks=[Row(state_dim=4, truth_dim=4, mean=(x, 0, 0, 0)) for x, _ in points],
                   truth=[(y, 0, 0, 0) for _, y in points])

    a = side([(0, 0), (11, 10), (7, 7)])
    b = side([(14, 10), (0, 0)])
    assert position_change([Row(pair=[a, b])]) == ("position_worse", 2, 1)
    assert position_change([Row(pair=[b, a])]) == ("position_better", 2, 1)
    dup = side([(0, 0), (1, 0)])
    assert position_change([Row(pair=[dup, b])]) == ("position_unavailable", 0, 2)
    empty = side([])
    assert position_change([Row(pair=[empty, empty])]) == ("position_unavailable", 0, 0)
    assert position_change([Row(pair=[a, a])]) == ("position_unchanged", 3, 0)


def test_audit_separates_simulated_and_recorded_sources(tmp_path):
    from scripts.audit_recordings import audit

    tracker, truths = scenario(10013, RADAR, **CASES["bearing 10 sd"][1])
    fix = try_fix(tracker, truths, cause="bearing", truth_gate=1e6, name="Harbour radar")
    before, after = fix.replays
    sim = tmp_path / "sim.ssr"
    rec = tmp_path / "rec.ssr"
    record(before, sim, compare=after, truths=truths, name="Before", compare_name="After", truth_gate=1e6, fix=fix)
    tracker2, truths2 = scenario(10014, RADAR, **CASES["bearing 10 sd"][1])
    fix2 = try_fix(tracker2, truths2, cause="bearing", truth_gate=1e6, name="Field radar")
    b2, a2 = fix2.replays
    record(b2, rec, compare=a2, truths=truths2, name="Before", compare_name="After", truth_gate=1e6, fix=fix2)

    result = audit([
        {"source": "simulated", "expected": "bearing", "file": sim},
        {"source": "recorded", "expected": "bearing", "file": rec},
    ])
    assert result["simulated"]["bearing"]["total"] == 1
    assert result["recorded"]["bearing"]["total"] == 1
    assert result["simulated"]["bearing"]["correct_cause"] == 1
    assert result["recorded"]["bearing"]["correct_cause"] == 1


def test_calibration_is_independent_of_attribution():
    from scripts.audit_recordings import consistency_change

    for after, label in [(1.1, "closer_to_one"), (0.2, "farther_from_one"),
                         (1.5, "unchanged"), (None, "unavailable"), (nan, "unavailable")]:
        result = consistency_change({"before": {"nis": 1.5}, "after": {"nis": after}})
        assert result == "nis_" + label


def test_fix_metadata_rejects_non_fix_and_sanitizes_bad_numbers():
    with pytest.raises(TypeError, match="try_fix"):
        _fix_metadata({"verdict": EXPLAINS})

    bad = Fix(
        cause="bearing\x00",
        verdict=UNSURE,
        reason="<b>not html</b>\nline",
        before=Score("run\t1", nis=Consistency(1, nan, nan, nan), alert_rate=1.5),
        after=Score("run\t1", nis=Consistency(1, inf, 0.0, 1.0), alert_rate=-0.2),
        change=Candidate("bearing", size=(radians(-10),), low=(nan,), high=(-inf,), start=14, problem=""),
        scans=(7, 41),
        sensor="one\r\n",
    )
    data = _fix_metadata(bad)
    # Must encode as strict RFC 8259 JSON (no NaN or Infinity).
    encoded = json.dumps(data, allow_nan=False)
    decoded = json.loads(encoded)
    assert decoded["cause"] == "bearing"
    assert decoded["sensor"] == "one"
    assert decoded["run"] == "run1"
    assert decoded["reason"] == "<b>not html</b>line"
    assert decoded["change"]["low"] == [None]
    assert decoded["change"]["high"] == [None]
    assert decoded["before"]["nis"] is None
    assert decoded["before"]["alerts"] is None
    assert decoded["after"]["nis"] is None
    assert decoded["after"]["alerts"] is None


def test_old_session_without_fix_still_opens():
    data = Path("tests/fixtures/golden.ssr").read_bytes()
    frames, meta = open_session(data)
    assert frames
    assert "fix" not in meta
