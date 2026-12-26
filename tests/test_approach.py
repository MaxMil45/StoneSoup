"""examples/approach.ssr is rebuilt from the committed adsb.lol capture and says what it claims."""

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "examples"))

import adsb_live  # noqa: E402
import approach  # noqa: E402

from stonesoup_webgpu.monitor import _frames  # noqa: E402
from stonesoup_webgpu.reader import decode_message, open_session  # noqa: E402

RECORDING = ROOT / "examples" / "approach.ssr"
CAPTURE = ROOT / "examples" / "data" / "approach_capture.json"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the approach sample must not touch the network")

    monkeypatch.setattr(adsb_live, "urlopen", refuse)


def claim(info):
    """B scores far lower NIS than A in turns and alerts less, and it does so in straight flight too."""
    turn, final, straight = info["turn"], info["final"], info["straight"]
    return (
        turn["nis"][0] > 5 * turn["nis"][1]
        and turn["alerts"][0] > turn["alerts"][1]
        and final["nis"][0] > 3 * final["nis"][1]
        and final["alerts"][0] > final["alerts"][1]
        and straight["nis"][0] > straight["nis"][1]
        and straight["sd"][1] > straight["sd"][0]
        and info["coasting"]["same"]
    )


def test_the_script_rebuilds_the_committed_file_from_the_capture():
    """Byte for byte on the platform that wrote the file (Windows); the layout and the claim elsewhere."""
    data = approach.build_recording()
    committed = RECORDING.read_bytes()
    if sys.platform == "win32":
        assert data == committed
        return
    frames, meta = open_session(data)
    expected, expected_meta = open_session(committed)
    assert len(frames) == len(expected) == 50
    assert {k: v for k, v in meta.items() if k != "story"} == {k: v for k, v in expected_meta.items() if k != "story"}
    assert claim(approach.analysis(frames, meta))


def test_the_recording_is_small_real_and_credited():
    data = RECORDING.read_bytes()
    assert len(data) <= 2 * 1024 * 1024
    frames, meta = open_session(data)
    assert meta["attribution"] == "Data: adsb.lol (ODbL)"
    assert meta["filters"] == approach.NAMES and meta["comparison"] == "trackers"
    assert meta["origin"] == {"lat": 51.47, "lon": -0.4543, "name": "LHR"}
    assert all(f.pair and f.truth is None and f.pair[0].scene is None for f in frames)
    assert len(frames) == meta["frame_count"] == 50 and meta["rate_hz"] == 0.2
    assert [o["kind"] for o in meta["overlays"]] == ["runway", "runway"]
    # Callsigns are as broadcast: upper case letters and digits, or a registration, never altered or invented.
    names = set(meta["labels"].values())
    assert len(names) == len(meta["labels"]) == len(meta["compare_labels"]) == 71
    assert set(meta["compare_labels"].values()) == names
    capture = json.loads(CAPTURE.read_text(encoding="utf8"))
    broadcast = {(a.get("flight") or "").strip() or a.get("r") or a["hex"] for p in capture["polls"] for a in p["ac"]}
    assert names <= broadcast


def test_the_capture_is_small_trimmed_and_licensed():
    text = CAPTURE.read_text(encoding="utf8")
    assert len(text) < 1_000_000
    capture = json.loads(text)
    assert "api.adsb.lol" in capture["source"] and "ODbL" in capture["licence"] and "opendatacommons" in capture["licence"]
    assert capture["airport"] == "LHR" and capture["captured_utc"].startswith("2026-12-19T13:")
    polls = capture["polls"]
    assert len(polls) == 50
    nows = [p["now"] for p in polls]
    assert all(b > a for a, b in zip(nows, nows[1:]))
    seconds = np.diff(nows) / 1000
    assert 3 * 60 <= (nows[-1] - nows[0]) / 1000 <= 5 * 60
    assert sorted(set(np.round(seconds)))[0] == capture["interval_s"] and seconds.max() <= 25
    keep = set(approach.KEEP)
    rows = [a for p in polls for a in p["ac"]]
    assert all(set(a) <= keep and "lat" in a and "lon" in a for a in rows)
    assert all(a.get("alt_baro") != "ground" and a.get("alt_geom") != "ground" for a in rows)


def test_tracker_a_is_adsb_live_unchanged():
    """A's rows are the rows adsb_live's own tracker gives for these polls, and B only changes the noise."""
    data = approach.load()
    polls, origin = data["polls"], tuple(data["origin"])
    alone = [decode_message(p) for p, _, _ in _frames(adsb_live.scans(polls, origin, 5), coast=True)]
    both = [decode_message(p) for p in approach.packets(data)]
    assert len(alone) == len(both)
    for single, pair in zip(alone, both):
        key = lambda r: tuple(np.round(r.mean, 3))  # noqa: E731
        assert sorted(map(key, single.tracks)) == sorted(map(key, pair.pair[0].tracks))
        assert sorted(r.flags for r in single.tracks) == sorted(r.flags for r in pair.pair[0].tracks)
    assert approach.Q_A == (1.0, 1.0, 0.2) and approach.Q_B[2] == approach.Q_A[2] and approach.Q_B[0] > approach.Q_A[0]


def test_b_changes_nis_and_alerts_in_the_turns_and_the_numbers_are_the_recordings():
    frames, meta = open_session(RECORDING.read_bytes())
    info = approach.analysis(frames, meta)
    assert claim(info)
    turn, final, straight = info["turn"], info["final"], info["straight"]
    assert (turn["scans"], final["scans"], straight["scans"]) == (155, 16, 793)
    assert turn["alerts"] == [125, 49] and final["alerts"] == [10, 6] and straight["alerts"] == [214, 43]
    assert [round(x, 1) for x in turn["nis"]] == [47.3, 5.0]
    assert [round(x, 1) for x in final["nis"]] == [18.3, 4.3]
    assert [round(x, 1) for x in straight["nis"]] == [2.9, 1.4]
    assert [g["frame"] for g in info["after_gap"]] == info["gaps"] == [10, 31]
    for g in info["after_gap"]:
        assert g["seconds"] == pytest.approx(20, abs=0.1) and g["nis"][0] > 2 * info["ordinary_nis"] and g["nis"][1] < 3
    assert info["coasting"]["total"] == 203 and info["track_scans"] == 2602 and info["max_tracks"] == 57
    # Fewer alerts, for more position uncertainty.
    assert info["alerts"] == [617, 120]
    assert [round(x, 1) for x in info["uncertainty"]["updated"]] == [19.2, 22.7]
    assert [round(x) for x in info["uncertainty"]["coasting"]] == [161, 587]


def test_the_story_numbers_come_from_the_recording():
    frames, meta = open_session(RECORDING.read_bytes())
    info = approach.analysis(frames, meta)
    story = meta["story"]
    captions = story["captions"]
    assert len(story["title"]) <= 80 and len(story["question"]) <= 200
    assert [c["time"] for c in captions] == sorted(c["time"] for c in captions)
    assert all(len(c["text"]) <= 280 for c in captions)
    assert [c.get("tracker") for c in captions] == [None, "a", "a", "b", "a", "a", "b", "b"]
    texts = {i: c["text"] for i, c in enumerate(captions)}
    t = info["times"]
    assert "adsb.lol (ODbL)" in texts[0] and "13:11 UTC on 19 Dec 2026" in texts[0] and "71 aircraft" in texts[0]
    gap = info["after_gap"][0]
    assert captions[1]["time"] == t[gap["frame"]] and f"A has {gap['alerts'][0]} alerting of {gap['updated']}" in texts[1]
    peak = info["peak"]
    ra, rb = peak["rows"]
    assert captions[2]["time"] == captions[3]["time"] == t[peak["frame"]]
    assert captions[2]["track"] == ra.id == info["peak_a"] and captions[3]["track"] == rb.id == info["peak_b"]
    assert peak["track"] in texts[2] and f"NIS {ra.nis:.0f}" in texts[2] and f"NIS {rb.nis:.1f}" in texts[3]
    most = info["coasting"]["most"]
    assert captions[4]["time"] == t[most] and f"{info['coasting']['total']} track-scans coast" in texts[4]
    turn, final, straight = info["turn"], info["final"], info["straight"]
    assert f"A alerts on {turn['alerts'][0]} of {turn['scans']} track-scans" in texts[5]
    assert f"A {final['alerts'][0]} of {final['scans']}" in texts[5]
    assert f"{straight['alerts'][0]} of {straight['scans']} to {straight['alerts'][1]}" in texts[6]
    sure, blind = info["uncertainty"]["updated"], info["uncertainty"]["coasting"]
    assert f"A alerts {info['alerts'][0]} times and B {info['alerts'][1]}" in texts[7]
    assert f"is {sure[1]:.0f} m, not {sure[0]:.0f} m, and {blind[1]:.0f} m, not {blind[0]:.0f} m" in texts[7]
    assert "fewer alerts do not prove B right" in texts[7]


def test_the_runway_overlays_sit_on_the_runways():
    """Thresholds from OurAirports, projected from the origin, agree with where the capture's aircraft touch down."""
    capture = json.loads(CAPTURE.read_text(encoding="utf8"))
    origin = tuple(capture["origin"])
    lines = {}
    for overlay in approach.overlays():
        a, b = (adsb_live.enu(origin, *p, 0)[:2] for p in overlay["points"])
        length, heading = np.linalg.norm(b - a), np.degrees(np.arctan2(*(b - a)))
        assert 3500 < length < 4000, overlay["name"]
        assert abs(abs(heading) - 90) < 1  # the 27 end is first, so the line points west: 270 degrees
        lines[overlay["name"]] = a, b
    (a1, b1), (a2, b2) = lines.values()
    assert 1200 < abs(a1[1] - a2[1]) < 1600  # the two runways are about 1.4 km apart, 27L to the south
    assert abs(a1[0] - a2[0]) < 100 and all(abs(p[0]) < 3000 for p in (a1, b1, a2, b2))  # either side of the origin
    # Aircraft below 350 ft and faster than 90 kn are on a runway or its last metres: they lie along a centreline.
    hits = 0
    for poll in capture["polls"]:
        for ac in poll["ac"]:
            alt = ac.get("alt_geom", ac.get("alt_baro"))
            if alt is None or alt > 350 or ac.get("gs", 0) <= 90:
                continue
            point = adsb_live.enu(origin, ac["lat"], ac["lon"], 0)[:2]
            offsets = []
            for a, b in lines.values():
                along = np.dot(point - a, b - a) / np.dot(b - a, b - a)
                cross = (point - a)[0] * (b - a)[1] - (point - a)[1] * (b - a)[0]
                if 0 <= along <= 1:
                    offsets.append(abs(cross / np.linalg.norm(b - a)))
            if offsets:
                assert min(offsets) < 20
                hits += 1
    assert hits > 10


def test_the_overlays_are_valid_for_the_codec():
    from stonesoup_webgpu_codec import normalize_overlays

    assert len(normalize_overlays(approach.overlays(), {"lat": 51.47, "lon": -0.4543})) == 2
