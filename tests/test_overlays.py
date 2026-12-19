import json
import struct
from pathlib import Path

import pytest
from stonesoup_webgpu_codec import normalize_overlays, pack_recording

CASES = json.loads((Path(__file__).parent / "fixtures" / "overlay_cases.json").read_text(encoding="utf8"))


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_normalize_overlays_matches_shared_cases(case):
    # frontend/overlays.test.ts runs the same cases through parseOverlays.
    assert normalize_overlays(case["input"], case["origin"]) == case["expected"]


def _line(n=2, kind="line"):
    return {"kind": kind, "points_enu_m": [[i, 0] for i in range(n)]}


def test_at_most_32_entries_are_kept():
    assert len(normalize_overlays([_line()] * 40)) == 32
    # Invalid entries do not use up the 32.
    assert len(normalize_overlays([{"kind": "x"}] * 40 + [_line()] * 40)) == 32


def test_total_points_are_capped_at_4096_and_an_entry_that_does_not_fit_is_skipped():
    out = normalize_overlays([_line(4000), _line(100), _line(96), _line(2)])
    assert [len(o["points_enu_m"]) for o in out] == [4000, 96]
    assert len(normalize_overlays([_line(4097)])) == 0
    assert len(normalize_overlays([_line(4096)])) == 1


def test_non_finite_and_huge_numbers_never_raise():
    nan, inf = float("nan"), float("inf")
    odd = [[nan, 0], [inf, 0], [0, -inf], [10**400, 0], [0, 10**400]]
    for point in odd:
        assert normalize_overlays([{"kind": "line", "points_enu_m": [[0, 0], point]}]) == []
    assert normalize_overlays([{"kind": "line", "points": [[0, 0], [nan, 0]]}], {"lat": 0, "lon": 0}) == []
    assert normalize_overlays([{"kind": "line", "points": [[0, 0], [1, 1]]}], {"lat": 0, "lon": 10**400}) == []
    assert normalize_overlays([_line()], {"lat": nan, "lon": 0}) == [_line()]


def _meta(data):
    (size,) = struct.unpack_from("<I", data, 4)
    return json.loads(data[8 : 8 + size])


def test_pack_recording_stores_valid_overlays_in_ssr2_metadata():
    origin = {"lat": 51.47, "lon": -0.4543, "name": "LHR"}
    overlays = [{"kind": "runway", "name": "09L", "points": [[51.4775, -0.4614], [51.4777, -0.4333]]}, {"kind": "x"}]
    data = pack_recording([b"abcd"], {"origin": origin}, overlays=overlays)
    assert data[:4] == b"SSR2"
    assert _meta(data) == {"origin": origin, "overlays": normalize_overlays(overlays[:1], origin)}
    assert len(_meta(data)["overlays"]) == 1


def test_pack_recording_needs_the_origin_in_metadata_for_lat_lon_points():
    geodetic = [{"kind": "coast", "points": [[1, 2], [3, 4]]}]
    assert pack_recording([b"abcd"], overlays=geodetic) == pack_recording([b"abcd"])
    assert _meta(pack_recording([b"abcd"], overlays=[_line(3, "road")]))["overlays"] == [_line(3, "road")]


def test_pack_recording_leaves_out_invalid_overlays_and_keeps_the_story_path():
    assert pack_recording([b"abcd"], {"a": 1}, overlays=[{"kind": "river"}]) == pack_recording([b"abcd"], {"a": 1})
    both = _meta(pack_recording([b"abcd"], story={"title": "T"}, overlays=[_line()]))
    assert both == {"story": {"title": "T", "captions": []}, "overlays": [_line()]}
