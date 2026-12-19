"""examples/manoeuvre.ssr is reproducible and tells the story it claims."""

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "examples"))

import manoeuvre  # noqa: E402

from stonesoup_webgpu.reader import open_session  # noqa: E402

RECORDING = ROOT / "examples" / "manoeuvre.ssr"


def test_the_script_reproduces_the_committed_file():
    """Byte for byte on the platform that wrote the file (Windows).

    NumPy and LAPACK round differently elsewhere, which changes the low bits of the covariances and, once
    tracker A has lost its tracks in the turn, which detections it uses. So elsewhere the regenerated
    recording must keep the same layout and the same A-versus-B claim, not the same bytes.
    """
    data = manoeuvre.build_recording()
    committed = RECORDING.read_bytes()
    if sys.platform == "win32":
        assert data == committed
        return
    frames, meta = open_session(data)
    expected, expected_meta = open_session(committed)
    assert len(frames) == len(expected) == 180
    assert {k: v for k, v in meta.items() if k != "story"} == {k: v for k, v in expected_meta.items() if k != "story"}
    info = manoeuvre.analysis(frames)
    assert info["b"]["alerts"] * 3 <= info["a"]["alerts"] and info["a"]["mean_nees"] > 50 * info["b"]["mean_nees"]


def test_the_recording_is_small_and_has_two_trackers_truth_and_scene_metrics():
    data = RECORDING.read_bytes()
    assert len(data) <= 2 * 1024 * 1024
    frames, meta = open_session(data)
    assert meta["filters"] == manoeuvre.NAMES and meta["comparison"] == "trackers"
    assert all(f.pair and f.truth is not None and f.pair[0].scene and f.pair[1].scene for f in frames[3:])


def test_the_turn_aware_tracker_alerts_far_less_and_stays_nearer_its_bounds():
    frames, _ = open_session(RECORDING.read_bytes())
    info = manoeuvre.analysis(frames)
    a, b = info["a"], info["b"]
    assert b["alerts"] * 3 <= a["alerts"] and a["alerts"] >= 50
    assert a["in_bounds"] * 4 <= a["scored_frames"]
    assert b["in_bounds"] * 10 >= b["scored_frames"] * 9
    assert a["mean_nees"] > 50 * b["mean_nees"]
    # Straight legs before the turn: neither tracker is overconfident for long.
    before = [s for i, s in enumerate(info["sums"][1]) if frames[i].time < manoeuvre.TURN_START]
    assert sum(s[0] for s in before) == 0


def test_the_story_numbers_come_from_the_recording():
    frames, meta = open_session(RECORDING.read_bytes())
    info = manoeuvre.analysis(frames)
    story = meta["story"]
    captions = story["captions"]
    assert [c["tracker"] for c in captions] == ["a", "a", "b", "a"]
    assert [c["time"] for c in captions] == sorted(c["time"] for c in captions)
    assert captions[0]["time"] == manoeuvre.TURN_START
    first = frames[info["first"]].time
    assert captions[1]["time"] == captions[2]["time"] == first
    sa, sb = info["sums"][0][info["first"]], info["sums"][1][info["first"]]
    assert f"{sa[2]:.0f}" in captions[1]["text"] and f"{sb[2]:.1f}" in captions[2]["text"]
    assert sa[0] >= 1 and sb[0] < sa[0]
    assert np.isclose(captions[3]["time"], frames[info["last"]].time)
    assert str(info["a"]["alerts"]) in captions[3]["text"] and str(info["b"]["alerts"]) in captions[3]["text"]
    assert len(story["title"]) <= 80 and len(story["question"]) <= 200
