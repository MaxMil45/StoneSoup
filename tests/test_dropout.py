"""examples/dropout.ssr is reproducible and tells the story it claims."""

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "examples"))

import dropout  # noqa: E402

from stonesoup_webgpu.reader import open_session  # noqa: E402

RECORDING = ROOT / "examples" / "dropout.ssr"


def claim(info):
    """A switches ID on every vehicle, B on none, and B's covariance grows through each gap."""
    return (
        info["switches"][0] >= len(dropout.OFFSETS)
        and info["switches"][1] == 0
        and all(v["a"]["before"] != v["a"]["after"] and v["b"]["same"] and v["b"]["growing"] for v in info["vehicles"])
    )


def test_the_script_reproduces_the_committed_file():
    """Byte for byte on the platform that wrote the file (Windows).

    NumPy and LAPACK round differently elsewhere, which changes the low bits of the covariances. So elsewhere
    the regenerated recording must keep the same layout and the same A-versus-B claim, not the same bytes.
    """
    data = dropout.build_recording()
    committed = RECORDING.read_bytes()
    if sys.platform == "win32":
        assert data == committed
        return
    frames, meta = open_session(data)
    expected, expected_meta = open_session(committed)
    assert len(frames) == len(expected) == dropout.STEPS
    assert {k: v for k, v in meta.items() if k != "story"} == {k: v for k, v in expected_meta.items() if k != "story"}
    assert claim(dropout.analysis(frames))


def test_the_recording_is_small_and_has_two_trackers_truth_scene_metrics_and_the_road():
    data = RECORDING.read_bytes()
    assert len(data) <= 2 * 1024 * 1024
    frames, meta = open_session(data)
    assert meta["filters"] == dropout.NAMES and meta["comparison"] == "trackers"
    assert all(f.pair and f.truth is not None and f.pair[0].scene and f.pair[1].scene for f in frames[3:])
    assert [o["kind"] for o in meta["overlays"]] == ["road", "line", "road"]
    assert all("points_enu_m" in o for o in meta["overlays"])
    tunnel = np.array(meta["overlays"][1]["points_enu_m"])
    length = float(np.sum(np.linalg.norm(np.diff(tunnel, axis=0), axis=1)))
    assert abs(length - dropout.TUNNEL) < 2.0  # the polyline's chords are a little shorter than the arc


def test_detections_stop_for_exactly_the_gap_and_come_back():
    frames, _ = open_session(RECORDING.read_bytes())
    for k in range(len(dropout.OFFSETS)):
        entry, leave = dropout.window(k)
        for f in frames:
            s = dropout.SPEED * (f.time - dropout.OFFSETS[k])
            assert dropout.in_tunnel(s) == (entry < f.time < leave)
        assert leave - entry == dropout.GAP == 15.0
    # The detections in the recording are the same: one per vehicle that is on the road and outside the tunnel.
    for f in frames:
        expected = sum(
            1
            for k in range(len(dropout.OFFSETS))
            if f.time >= dropout.OFFSETS[k] and not dropout.in_tunnel(dropout.SPEED * (f.time - dropout.OFFSETS[k]))
        )
        assert len(f.detections.points) == expected


def test_a_deletes_and_switches_id_and_b_coasts_and_keeps_its_id():
    frames, _ = open_session(RECORDING.read_bytes())
    info = dropout.analysis(frames)
    assert claim(info)
    assert info["switches"] == [len(dropout.OFFSETS), 0]
    for v in info["vehicles"]:
        a, b = v["a"], v["b"]
        assert a["before"] != a["after"] and a["coast"] <= dropout.DELETE_A + 2 * dropout.STEP
        assert v["enter"] < a["gone"] < v["leave"] < frames[a["new"]].time
        assert b["before"] == b["after"] and b["same"]
        assert not b["back"]["coasting"]  # B updates again as soon as the detections return


def test_b_coasts_with_a_covariance_that_grows_every_scan_and_keeps_the_truth_inside_it():
    frames, _ = open_session(RECORDING.read_bytes())
    info = dropout.analysis(frames)
    for v in info["vehicles"]:
        b = v["b"]
        gap = b["gap"]
        assert len(gap) == round(dropout.GAP / dropout.STEP) - 1
        assert b["coasting"] and b["growing"]
        traces = [c["trace"] for c in gap]
        assert all(y > x for x, y in zip(traces, traces[1:]))
        # Position uncertainty (the trace of the east-north-up block) grows from metres to about a hundred metres,
        # and is back to a few metres on the scan that has a detection again.
        assert gap[0]["sd"] < 5 < 50 < gap[-1]["sd"] and b["back"]["sd"] < 5
        # The turn inside the tunnel moves the vehicle away from B's straight-line prediction, but the truth stays
        # inside the 95% ellipse on every scan of the gap.
        assert b["inside"] and b["worst"]["mahalanobis"] <= info["chi"]
        assert b["farthest"]["error"] > 50
    # A has no row for the vehicle at all while B coasts.
    first = info["vehicles"][0]
    inside = range(dropout.index(first["a"]["gone"]), dropout.index(first["leave"]))
    assert all(frames[i].pair[0].tracks == [] or all(r.id != first["a"]["before"] for r in frames[i].pair[0].tracks) for i in inside)


def test_the_story_numbers_come_from_the_recording():
    frames, meta = open_session(RECORDING.read_bytes())
    info = dropout.analysis(frames)
    story = meta["story"]
    captions = story["captions"]
    one = info["vehicles"][0]
    a, b = one["a"], one["b"]
    assert [c["tracker"] for c in captions[1:]] == ["b", "a", "b", "b", "a"]
    assert [c["time"] for c in captions] == sorted(c["time"] for c in captions)
    assert all(len(c["text"]) <= 280 for c in captions)
    assert len(story["title"]) <= 80 and len(story["question"]) <= 200
    texts = [c["text"] for c in captions]
    assert captions[0]["time"] == one["enter"] and f"stop for {dropout.GAP:g} s" in texts[0]
    assert captions[1]["track"] == b["before"] and "No measurement: predicting" in texts[1]
    early = b["gap"][3]
    assert captions[1]["time"] == frames[early["frame"]].time
    assert f"{b['sd_before']:.1f} m (one standard deviation) before the tunnel, {early['sd']:.1f} m now" in texts[1]
    assert captions[2]["time"] == a["gone"] and f"({a['coast']:g} s)" in texts[2]
    assert all(r.id != a["before"] for r in frames[dropout.index(a["gone"])].pair[0].tracks)
    assert any(r.id == a["before"] for r in frames[dropout.index(a["gone"]) - 1].pair[0].tracks)
    assert f"{b['mid']['error']:.0f} m from the truth" in texts[3] and f"all {len(b['gap'])} scans" in texts[3]
    assert captions[4]["time"] == one["leave"] and f"T-{b['before']:02d}" in texts[4]
    assert f"{b['end']['error']:.0f} m" in texts[4] and f"{b['back']['sd']:.1f} m" in texts[4]
    assert captions[5]["time"] == frames[a["new"]].time and captions[5]["track"] == a["after"]
    assert f"A has {info['switches'][0]} ID switches and B {info['switches'][1]}" in texts[5]
