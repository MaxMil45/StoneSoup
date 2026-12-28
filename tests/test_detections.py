"""Detection capture: the dets block, its decoders, the single read of the detector and unchanged bytes when off."""

import asyncio
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest
from stonesoup.models.measurement.nonlinear import CartesianToBearingRange, CartesianToElevationBearingRange
from stonesoup.types.detection import Detection
from websockets.asyncio.client import connect

from stonesoup_webgpu import detections as dets
from stonesoup_webgpu import monitor
from stonesoup_webgpu.envelope import unwrap
from stonesoup_webgpu.monitor import _frames
from stonesoup_webgpu.reader import decode_message

sys.path.insert(0, str(Path(__file__).parents[1] / "examples"))
import crossing  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"
EXAMPLES = Path(__file__).parents[1] / "examples"


def packets(**options):
    a, truth, b = crossing.crossing()
    return [p for p, _, _ in _frames(a, truth, b, **options)]


def test_capture_is_deterministic_and_the_legacy_bytes_are_unchanged():
    with_dets = packets(extensions=True, detections=True)
    assert with_dets == packets(extensions=True, detections=True)
    plain = packets(extensions=True)
    for full, bare in zip(with_dets, plain):
        legacy, blocks = unwrap(full)
        assert set(blocks) == {"DIMS", "dets"}
        assert legacy == unwrap(bare)[0]
        assert blocks["DIMS"] == unwrap(bare)[1]["DIMS"]
    # With the option off nothing about the stream changes, with or without the envelope.
    assert all(b"dets" not in p for p in plain)
    assert packets() == packets(detections=False)


def test_detections_need_the_envelope():
    a, truth, b = crossing.crossing()
    with pytest.raises(ValueError, match="extensions=True"):
        monitor(a, compare=b, truths=truth, detections=True, extensions=False, block=False)


def test_crossing_links_differ_between_trackers_and_points_match_the_truth():
    frames = [decode_message(p) for p in packets(extensions=True, detections=True)]
    assert len(frames) == crossing.STEPS
    assert sum(not (f.detections.links[0] == f.detections.links[1]).all() for f in frames) > 20
    # Two targets plus two clutter points per scan, and one fewer while truth 1 is missed.
    counts = [len(f.detections.points) for f in frames]
    assert counts[0] == 4 and counts[crossing.MISSED[0]] == 3 and set(counts) == {3, 4}
    a, truth, _ = crossing.crossing()
    near = np.array([np.asarray(p.states[0].state_vector, dtype=float).ravel()[[0, 2, 4]] for p in truth])
    first = frames[0].detections.points
    assert sum(any(np.linalg.norm(point - target) < 5 * crossing.NOISE for target in near) for point in first) == 2
    assert np.isfinite(first).all()
    # Every assigned link names a track that is in that tracker's own rows.
    for f in frames:
        for side, links in zip(f.pair, f.detections.links):
            assert {int(v) for v in links if v != dets.NONE} <= {t.id for t in side.tracks}


def test_expected_decoding_in_the_json_fixture_matches():
    expected = json.loads((FIXTURES / "crossing_dets.json").read_text())["scans"]
    data = (EXAMPLES / "crossing.ssr").read_bytes()
    from stonesoup_webgpu.reader import open_session

    frames, metadata = open_session(data)
    assert metadata["detections"]["max_per_scan"] == dets.MAX_DETECTIONS
    for frame, scan in zip(frames, expected):
        d = frame.detections
        assert [[None if math.isnan(v) else float(v) for v in p] for p in d.points] == scan["points"]
        assert [None if v == dets.NONE else int(v) for v in d.links[0]] == scan["a"]
        assert [None if v == dets.NONE else int(v) for v in d.links[1]] == scan["b"]


def test_shared_vectors_decode_and_invalid_blocks_are_rejected():
    vectors = json.loads((FIXTURES / "detections_vectors.json").read_text())
    for case in vectors["valid"]:
        frame = decode_message(bytes.fromhex(case["message_hex"]))
        d = frame.detections
        assert [[None if math.isnan(v) else float(v) for v in p] for p in d.points] == case["points"]
        assert [[None if v == dets.NONE else int(v) for v in side] for side in d.links] == case["links"]
        assert d.truncated == case["truncated"]
    for case in vectors["invalid"]:
        with pytest.raises(ValueError, match="dets"):
            decode_message(bytes.fromhex(case["message_hex"]))


class Counting:
    """A detector that counts how many times it is iterated and how many scans it yields."""

    def __init__(self, source):
        self.source, self.iterations, self.scans = source, 0, 0

    def __iter__(self):
        self.iterations += 1
        for item in self.source:
            self.scans += 1
            yield item

    def __getattr__(self, name):
        return getattr(self.source, name)


def test_the_detector_is_read_once_per_scan_with_one_tracker():
    a, truth, _ = crossing.crossing()
    detector = Counting(a.detector)
    a.detector = detector
    out = [decode_message(p) for p, _, _ in _frames(a, truth, None, extensions=True, detections=True)]
    assert len(out) == detector.scans == crossing.STEPS and detector.iterations == 1
    assert len(out[0].detections.links) == 1
    assert a.detector is detector  # The tap is removed afterwards.


def test_the_detector_is_read_once_per_scan_with_two_trackers():
    a, truth, b = crossing.crossing()
    detector = Counting(a.detector)
    a.detector = detector
    out = [decode_message(p) for p, _, _ in _frames(a, truth, b, extensions=True, detections=True)]
    assert len(out) == detector.scans == crossing.STEPS and detector.iterations == 1


def stamp():
    return datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=1)


def test_projection_marks_unavailable_coordinates_and_never_invents_them():
    radar = CartesianToElevationBearingRange(
        6, (0, 2, 4), np.diag([0.01, 0.01, 4.0]), translation_offset=np.array([[100.0], [50.0], [0.0]])
    )
    full = Detection(
        radar.function(type("S", (), {"state_vector": np.array([[300.0], [0], [400.0], [0], [20.0], [0]])})),
        timestamp=stamp(),
        measurement_model=radar,
    )
    assert dets.project(full) == pytest.approx([300.0, 400.0, 20.0], abs=1e-6)
    flat = CartesianToBearingRange(4, (0, 2), np.diag([0.01, 4.0]), translation_offset=np.array([[0.0], [0.0]]))
    planar = Detection(np.array([[0.5], [100.0]]), timestamp=stamp(), measurement_model=flat)
    x, y, z = dets.project(planar)
    assert math.isfinite(x) and math.isfinite(y) and math.isnan(z)
    assert all(math.isnan(v) for v in dets.project(Detection(np.array([[1.0]]), timestamp=stamp())))


def test_a_scan_over_the_limit_is_cut_and_flagged():
    from stonesoup.models.measurement.linear import LinearGaussian

    model = LinearGaussian(6, [0, 2, 4], np.eye(3))
    many = dets.ordered(
        {
            Detection(np.array([[i], [0.0], [0.0]]), timestamp=stamp(), measurement_model=model)
            for i in range(dets.MAX_DETECTIONS + 5)
        }
    )
    block = dets.pack(many, [{}])
    points, links, truncated = dets.unpack(block, [set()])
    assert len(points) == dets.MAX_DETECTIONS and truncated and (links[0] == dets.NONE).all()


def test_live_endpoints_carry_one_or_two_link_sets():
    a, truth, b = crossing.crossing()

    async def run():
        handle = monitor(a, compare=b, truths=truth, port=0, rate_hz=200, extensions=True, detections=True, block=False)
        try:
            async with connect(handle.url.removesuffix("/compare")) as root, connect(handle.url) as both:
                single = decode_message(await asyncio.wait_for(root.recv(), 20))
                pair = decode_message(await asyncio.wait_for(both.recv(), 20))
        finally:
            handle.stop()
        return single, pair

    single, pair = asyncio.run(run())
    assert len(single.detections.links) == 1 and len(pair.detections.links) == 2
    assert len(single.detections.points) == len(pair.detections.points) or single.seq != pair.seq
