"""examples/latency.ssr is reproducible and tells the story it claims."""

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "examples"))

import latency  # noqa: E402

from stonesoup_webgpu.reader import decode_message, open_session  # noqa: E402

RECORDING = ROOT / "examples" / "latency.ssr"


def claim(info):
    a, b = info["a"], info["b"]
    return b["alerts"] * 3 <= a["alerts"] and a["alerts"] >= 50 and info["gap"] <= info["lag"]


def test_the_script_reproduces_the_committed_file():
    """Byte for byte on the platform that wrote the file (Windows).

    NumPy and LAPACK round differently elsewhere, which changes the low bits of the covariances. So elsewhere
    the regenerated recording must keep the same layout and the same A-versus-B claim, not the same bytes.
    """
    data = latency.build_recording()
    committed = RECORDING.read_bytes()
    if sys.platform == "win32":
        assert data == committed
        return
    frames, meta = open_session(data)
    expected, expected_meta = open_session(committed)
    assert len(frames) == len(expected) == latency.STEPS
    assert {k: v for k, v in meta.items() if k != "story"} == {k: v for k, v in expected_meta.items() if k != "story"}
    assert claim(latency.analysis(frames))


def test_the_recording_is_small_and_has_two_trackers_truth_and_scene_metrics():
    data = RECORDING.read_bytes()
    assert len(data) <= 2 * 1024 * 1024
    frames, meta = open_session(data)
    assert meta["filters"] == latency.NAMES and meta["comparison"] == "trackers"
    assert all(f.pair and f.truth is not None and f.pair[0].scene and f.pair[1].scene for f in frames[3:])


def test_the_trackers_are_the_same_on_straight_legs_and_a_alerts_when_targets_speed_up():
    frames, _ = open_session(RECORDING.read_bytes())
    info = latency.analysis(frames)
    a, b = info["a"], info["b"]
    assert a["alerts"] >= 50 and b["alerts"] * 3 <= a["alerts"]
    # On the straight legs neither alerts, and A's extra position error is within the 6 m the delay moves a target.
    assert a["straight"]["alerts"] == b["straight"]["alerts"] == 0
    assert info["gap"] <= info["lag"] == latency.DELAY * latency.SLOW
    # In the manoeuvres A is clearly further from truth, and the difference is larger than on the straight legs.
    assert a["manoeuvre"]["error"] > 1.5 * b["manoeuvre"]["error"]
    assert a["manoeuvre"]["nees"] > 3 * b["manoeuvre"]["nees"]
    assert a["manoeuvre"]["error"] - b["manoeuvre"]["error"] > 2 * info["gap"]
    # Positions barely show it: A's worst mean error is a small fraction of the picture.
    assert a["manoeuvre"]["worst"] < info["extent"] / 100


def test_a_constant_delay_alone_is_invisible_to_nis():
    """Without jitter A tracks the true path shifted by 0.2 s, so its NIS matches B's while its error does not."""
    frames = [decode_message(p) for p in latency.packets(jitter=0.0)]
    info = latency.analysis(frames)
    a, b = info["a"]["manoeuvre"], info["b"]["manoeuvre"]
    assert info["a"]["alerts"] == info["b"]["alerts"] == 0
    assert abs(a["nis"] - b["nis"]) <= 0.1 * b["nis"]
    assert a["error"] > 1.5 * b["error"] and a["nees"] > 3 * b["nees"]


def test_the_story_numbers_come_from_the_recording():
    frames, meta = open_session(RECORDING.read_bytes())
    info = latency.analysis(frames)
    story = meta["story"]
    captions = story["captions"]
    assert [c["tracker"] for c in captions] == ["a", "a", "a", "b", "a", "a"]
    assert [c["time"] for c in captions] == sorted(c["time"] for c in captions)
    assert all(len(c["text"]) <= 280 for c in captions)
    assert len(story["title"]) <= 80 and len(story["question"]) <= 200
    a, b = info["a"], info["b"]
    assert f"{a['straight']['error']:.1f} m and {b['straight']['error']:.1f} m, are {info['gap']:.1f} m apart" in captions[0]["text"]
    assert captions[2]["time"] == captions[3]["time"] == frames[info["first"]].time
    assert info["sums"][0][info["first"]]["alerts"] >= 1 and info["sums"][1][info["first"]]["alerts"] == 0
    assert captions[4]["time"] == frames[info["peak"]].time
    pa, pb = info["sums"][0][info["peak"]], info["sums"][1][info["peak"]]
    assert f"{pa['error']:.0f} m from truth and B's {pb['error']:.0f} m" in captions[4]["text"]
    assert f"A raised {a['alerts']} alerts and B {b['alerts']}" in captions[5]["text"]
    assert np.isclose(captions[5]["time"], frames[-1].time)
