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

    before, after = fix.replays
    out = tmp_path / "with_fix.ssr"
    record(before, out, compare=after, truths=truths, name="Before", compare_name="After", truth_gate=1e6, fix=fix)
    _, meta = open_session(out.read_bytes())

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
