"""examples/harbour.ssr is rebuilt from the committed AIS extract and says what it claims, with no network."""

import csv
import io
import json
import socket
import struct
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "examples"))
sys.path.insert(0, str(ROOT / "scripts"))

import harbour  # noqa: E402
import make_ais  # noqa: E402

from stonesoup_webgpu.reader import open_session  # noqa: E402

RECORDING = ROOT / "examples" / "harbour.ssr"
AIS = ROOT / "examples" / "data" / "harbour_ais.csv"
COAST = ROOT / "examples" / "data" / "harbour_coast.json"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the harbour sample must not touch the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def claim(info):
    """B scores far lower NIS and alerts less than A when ships change speed or course, and also when they don't."""
    change, stops, stopped, steady = info["change"], info["stops"], info["stopped"], info["steady"]
    return (
        change["nis"][0] > 5 * change["nis"][1]
        and change["alerts"][0] > 3 * change["alerts"][1]
        and stops["alerts"][0] > 3 * stops["alerts"][1]
        and stopped["alerts"][0] > stopped["alerts"][1]
        and steady["nis"][0] > steady["nis"][1]
        and steady["sd"][1] > 2 * steady["sd"][0]
        and info["coasting"]["same"]
    )


def test_the_script_rebuilds_the_committed_file_from_the_extract():
    """The same numbers on the platform that wrote the file (Windows); the layout and the claim elsewhere.

    NumPy versions round the last bit of a few numbers differently, so the bytes may differ there too.
    """
    data = harbour.build_recording()
    committed = RECORDING.read_bytes()
    if data == committed:
        return
    frames, meta = open_session(data)
    expected, expected_meta = open_session(committed)
    assert len(frames) == len(expected) == 40
    if sys.platform == "win32":
        assert len(data) == len(committed)
        for new, old in zip(frames, expected):
            for side, other in zip(new.pair, old.pair, strict=True):
                assert [t.id for t in side.tracks] == [t.id for t in other.tracks]
                for row, was in zip(side.tracks, other.tracks):
                    assert row.mean == pytest.approx(was.mean, rel=1e-5, abs=1e-5)
                    assert row.upper == pytest.approx(was.upper, rel=1e-5, abs=1e-5)
                    assert (row.nis, row.avg, row.limit) == pytest.approx((was.nis, was.avg, was.limit), rel=1e-5, abs=1e-5, nan_ok=True)
    assert {k: v for k, v in meta.items() if k != "story"} == {k: v for k, v in expected_meta.items() if k != "story"}
    assert claim(harbour.analysis(frames, meta))


def test_the_recording_is_small_real_and_credited():
    data = RECORDING.read_bytes()
    assert len(data) <= 2 * 1024 * 1024
    frames, meta = open_session(data)
    assert "NOAA" in meta["attribution"] and "public domain" in meta["attribution"] and "Census" in meta["attribution"]
    assert meta["filters"] == harbour.NAMES and meta["comparison"] == "trackers"
    assert meta["origin"] == {"lat": 40.66, "lon": -74.04, "name": "NYC"}
    assert all(f.pair and f.truth is None and f.pair[0].scene is None for f in frames)
    assert len(frames) == meta["frame_count"] == 40 and meta["rate_hz"] == pytest.approx(1 / 30)
    assert len(json.dumps(meta)) < 65536
    # Labels are the broadcast names (or the MMSI), unique per ship, the same ships for both trackers.
    names = list(meta["labels"].values())
    assert len(set(names)) == len(names) == len(meta["compare_labels"]) == 193
    assert set(meta["compare_labels"].values()) == set(names)
    assert all(len(n) <= 16 for n in names)


def test_the_extract_is_small_in_its_box_and_licensed():
    text = AIS.read_text(encoding="utf8")
    assert len(text) < 200_000
    notes = [line for line in text.splitlines() if line.startswith("#")]
    assert any("coast.noaa.gov/htdata/CMSP/AISDataHandler" in line for line in notes)
    assert any("public domain" in line for line in notes)
    rows = list(csv.DictReader(line for line in text.splitlines() if not line.startswith("#")))
    assert len(rows) == 1529 and tuple(rows[0]) == make_ais.COLUMNS
    south, north, west, east = make_ais.BOX
    times = [r["time"] for r in rows]
    assert times == sorted(times) and "2024-09-11T14:15:00" <= times[0] and times[-1] < "2024-09-11T14:35:00"
    assert all(south <= float(r["lat"]) <= north and west <= float(r["lon"]) <= east for r in rows)
    assert all(len(r["mmsi"]) == 9 and r["mmsi"].isdigit() for r in rows)
    assert len({(r["mmsi"], r["time"]) for r in rows}) == len(rows)
    assert len({r["mmsi"] for r in rows}) == 193
    assert harbour.START == datetime(2024, 9, 11, 14, 15, tzinfo=timezone.utc)


def test_the_two_trackers_differ_only_in_process_noise():
    reports = harbour.load()
    a, b = harbour.trackers(reports)
    assert harbour.Q_A < harbour.Q_B and a.names is b.names
    # With equal noise both sides are the same filter, so every row must agree.
    from stonesoup_webgpu.monitor import _frames
    from stonesoup_webgpu.reader import decode_message

    scans = harbour.Scans(reports)
    scans.count = 6
    one = harbour.Ships(harbour.Q_A, scans.names, scans)
    two = harbour.Ships(harbour.Q_A, scans.names)
    for packet, _, _ in _frames(one, compare=two, coast=True):
        frame = decode_message(packet)
        left = sorted((tuple(np.round(r.mean, 3)), r.flags) for r in frame.pair[0].tracks)
        right = sorted((tuple(np.round(r.mean, 3)), r.flags) for r in frame.pair[1].tracks)
        assert left == right


def test_b_changes_nis_and_alerts_for_stops_and_turns_and_the_numbers_are_the_recordings():
    frames, meta = open_session(RECORDING.read_bytes())
    info = harbour.analysis(frames, meta)
    assert claim(info)
    assert info["ships"] == {"all": 193, "stopped": 108, "moving": 80, "changed": 50}
    change, stops, stopped, steady, silent = (info[k] for k in ("change", "stops", "stopped", "steady", "silent"))
    assert (change["scans"], change["tracks"]) == (485, 82)
    assert change["alerts"] == [281, 47] and [round(x, 1) for x in change["nis"]] == [37.2, 2.0]
    assert (stops["scans"], stops["alerts"]) == (59, [41, 7]) and [round(x, 1) for x in stops["nis"]] == [15.4, 0.9]
    assert (stopped["scans"], stopped["alerts"]) == (690, [59, 3])
    assert (steady["scans"], steady["alerts"]) == (151, [38, 6])
    assert [round(x, 2) for x in steady["nis"]] == [9.92, 0.51] and steady["sd"][1] / steady["sd"][0] == pytest.approx(4.2, abs=0.05)
    assert (silent["scans"], silent["alerts"]) == (10, [2, 0])
    assert info["coasting"]["total"] == 4312 and info["track_scans"] == 5841 and info["max_tracks"] == 159
    assert info["report_gap"] == {"median": 88.0, "longest": 901.0} and info["reports"] == 1529
    # Every updated track-scan except a ship's first is in exactly one group.
    assert info["all"]["scans"] == 1336 == sum(info[k]["scans"] for k in ("stopped", "steady", "change", "unknown"))
    assert info["coasting"]["total"] + info["all"]["scans"] + 193 == info["track_scans"]


def test_the_story_numbers_come_from_the_recording():
    frames, meta = open_session(RECORDING.read_bytes())
    info = harbour.analysis(frames, meta)
    story = meta["story"]
    captions = story["captions"]
    assert len(story["title"]) <= 80 and len(story["question"]) <= 200
    assert [c["time"] for c in captions] == sorted(c["time"] for c in captions)
    assert all(len(c["text"]) <= 280 for c in captions)
    assert [c.get("tracker") for c in captions] == [None, None, "a", "a", "a", "b", "a", "b"]
    texts = [c["text"] for c in captions]
    t = info["times"]
    assert "1,529 AIS reports from 193 ships" in texts[0] and "14:15 to 14:35 UTC on 11 Sep 2024" in texts[0]
    ships = info["ships"]
    assert f"{ships['stopped']} ships sent under 0.5 knot" in texts[1] and "median gap between reports is 88 s" in texts[1]
    most = info["coasting"]["most"]
    assert captions[2]["time"] == t[most] and f"{info['coasting']['total']} of {info['track_scans']} track-scans coast" in texts[2]
    gap = info["after_gap"]
    assert captions[3]["time"] == t[gap["frame"]] and gap["name"] in texts[3] and captions[3]["track"] == gap["rows"][0].id
    assert f"NIS on its return: A {gap['rows'][0].nis:.1f}" in texts[3]
    peak = info["peak"]
    ra, rb = peak["rows"]
    assert captions[4]["time"] == captions[5]["time"] == t[peak["frame"]]
    assert captions[4]["track"] == ra.id and captions[5]["track"] == rb.id
    assert peak["name"] in texts[4] and f"NIS {ra.nis:.0f}" in texts[4] and f"NIS {rb.nis:.1f}" in texts[5]
    change, steady, stopped = info["change"], info["steady"], info["stopped"]
    assert f"A alerts on {change['alerts'][0]} (mean NIS {change['nis'][0]:.1f}), B on {change['alerts'][1]}" in texts[6]
    assert f"Stopped ships ({stopped['scans']})" in texts[6]
    assert f"({steady['scans']} track-scans) its mean NIS is {steady['nis'][1]:.2f}" in texts[7]


def test_a_stop_is_what_the_ship_broadcast_and_a_ships_row_is_its_own():
    """The example the story picks stopped in its own reports, and its two rows are the same ship's."""
    frames, meta = open_session(RECORDING.read_bytes())
    peak = harbour.analysis(frames, meta)["peak"]
    assert peak["before"]["sog"] >= harbour.MOVING and peak["report"]["sog"] <= harbour.STOPPED
    assert peak["before"]["mmsi"] == peak["report"]["mmsi"] == peak["mmsi"]
    assert meta["labels"][str(peak["rows"][0].id)] == meta["compare_labels"][str(peak["rows"][1].id)] == peak["name"]


def test_the_shoreline_is_public_domain_small_and_valid_for_the_codec():
    from stonesoup_webgpu_codec import normalize_overlays

    coast = json.loads(COAST.read_text(encoding="utf8"))
    assert "Census" in coast["source"] and "TIGER" in coast["source"] and "Public domain" in coast["licence"]
    assert len(coast["lines"]) == 25 and sum(map(len, coast["lines"])) == 1298 <= 4096
    overlays = harbour.overlays()
    assert len(overlays) == 25 and {o["kind"] for o in overlays} == {"coast"}
    assert len(normalize_overlays(overlays, {"lat": 40.66, "lon": -74.04})) == 25
    assert COAST.stat().st_size < 40_000


def test_the_shoreline_lines_up_with_the_ships():
    """Berthed ships sit along the drawn shore and ships under way are not on it. Natural Earth's 10 m line was km off."""
    near = harbour.alignment()
    assert near["stopped"] == 108 and near["stopped_near"] >= 0.8
    assert near["fast"] == 381 and near["fast_close"] <= 0.01 * near["fast"]


# --- scripts/make_ais.py, on small made-up inputs -----------------------------------------------------------------


def ais_csv(rows):
    head = "MMSI,BaseDateTime,LAT,LON,SOG,COG,Heading,VesselName,IMO,CallSign,VesselType,Status,Length,Width,Draft,Cargo,TransceiverClass"
    return head + "\n" + "\n".join(rows) + "\n"


def test_make_ais_keeps_only_valid_rows_in_the_box_and_window(tmp_path):
    rows = [
        "366000001,2024-09-11T14:15:00,40.66,-74.04,5.0,90.0,90,GOOD ONE,,,60,0,10,5,2,0,A",
        "366000001,2024-09-11T14:15:00,40.66,-74.04,5.0,90.0,90,GOOD ONE,,,60,0,10,5,2,0,A",  # duplicate
        "366000002,2024-09-11T14:34:59,40.61,-74.11,102.3,360.0,511,\x01ODD\u00e9 NAME,,,,0,0,0,0,0,B",
        "366000003,2024-09-11T14:35:00,40.66,-74.04,5.0,90.0,90,TOO LATE,,,60,0,10,5,2,0,A",
        "366000004,2024-09-11T14:14:59,40.66,-74.04,5.0,90.0,90,TOO EARLY,,,60,0,10,5,2,0,A",
        "366000005,2024-09-11T14:20:00,41.66,-74.04,5.0,90.0,90,OUTSIDE,,,60,0,10,5,2,0,A",
        "36600006,2024-09-11T14:20:00,40.66,-74.04,5.0,90.0,90,SHORT MMSI,,,60,0,10,5,2,0,A",
        "366000007,2024-09-11T14:20:00,nan,-74.04,5.0,90.0,90,NAN LAT,,,60,0,10,5,2,0,A",
        "366000008,2024-09-11T14:20:00,40.66,-74.04,abc,90.0,90,BAD SOG,,,60,0,10,5,2,0,A",
        "366000009,not a time,40.66,-74.04,5.0,90.0,90,BAD TIME,,,60,0,10,5,2,0,A",
        "short,row",
    ]
    path = tmp_path / "AIS_test.csv"
    path.write_text(ais_csv(rows), encoding="utf8")
    got = make_ais.extract(path)
    assert [r[0] for r in got] == ["366000001", "366000002"]
    assert got[1][6] == "ODD NAME"  # the control and non-ASCII characters are dropped
    assert got[1][5] == "360" and got[1][4] == "102.3"
    # The same data inside a zip gives the same rows, and a zip with two files is refused.
    zpath = tmp_path / "AIS_test.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr("AIS_test.csv", ais_csv(rows))
    assert make_ais.extract(zpath) == got
    two = tmp_path / "two.zip"
    with zipfile.ZipFile(two, "w") as z:
        z.writestr("a.csv", ais_csv(rows))
        z.writestr("b.csv", ais_csv(rows))
    with pytest.raises(SystemExit):
        make_ais.extract(two)
    out = tmp_path / "out.csv"
    make_ais.write_ais(got, out)
    text = out.read_text(encoding="utf8")
    assert text.startswith("# Source: NOAA") and "public domain" in text.splitlines()[1]
    assert list(csv.reader(io.StringIO("\n".join(text.splitlines()[4:]))))[0] == list(make_ais.COLUMNS)


def square(x0, y0, x1, y1):
    return [(x0, y0), (x0, y1), (x1, y1), (x1, y0), (x0, y0)]  # x is longitude, y is latitude


def polygon_shp(rings):
    """A minimal polygon .shp with one record per ring: enough for make_ais.rings, in the layout of the spec."""
    body = b""
    for number, ring in enumerate(rings, 1):
        xs, ys = [p[0] for p in ring], [p[1] for p in ring]
        record = struct.pack("<i4d2i", 5, min(xs), min(ys), max(xs), max(ys), 1, len(ring)) + struct.pack("<i", 0)
        record += b"".join(struct.pack("<2d", *p) for p in ring)
        body += struct.pack(">2i", number, len(record) // 2) + record
    return struct.pack(">i20xi", 9994, 50 + len(body) // 2) + struct.pack("<2i", 1000, 5) + bytes(64) + body


def test_make_ais_drops_the_edge_two_polygons_share_and_keeps_the_shore(tmp_path):
    south, north, west, east = make_ais.BOX
    mid = (west + east) / 2
    # Two water polygons side by side, cut by a county line at `mid`: only their outer edges are shoreline.
    left = square(west + 0.01, south + 0.01, mid, north - 0.01)
    right = square(mid, south + 0.01, east - 0.01, north - 0.01)
    path = tmp_path / "water.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("water.shp", polygon_shp([left, right]))
    lines = make_ais.shoreline([path])
    assert len(lines) == 1
    points = {tuple(p) for p in lines[0]}
    assert (round(south + 0.01, 6), round(west + 0.01, 6)) in points
    assert not any(abs(p[1] - mid) < 1e-9 and south + 0.02 < p[0] < north - 0.02 for p in lines[0])  # no line down the middle
    assert len(lines[0]) == 5  # the outline closed on itself, with the collinear joins simplified away
    out = tmp_path / "coast.json"
    make_ais.write_coast(lines, [path], out)
    data = json.loads(out.read_text(encoding="utf8"))
    assert "TIGER" in data["source"] and "Public domain" in data["licence"] and data["lines"] == lines
