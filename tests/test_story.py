import json
import struct
from pathlib import Path

import pytest
from stonesoup_webgpu_codec import normalize_story, pack_recording

CASES = json.loads((Path(__file__).parent / "fixtures" / "story_cases.json").read_text(encoding="utf8"))


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_normalize_story_matches_shared_cases(case):
    # frontend/story.test.ts runs the same cases through parseStory.
    assert normalize_story(case["input"]) == case["expected"]


def test_normalize_story_never_raises_on_odd_values():
    for odd in (None, 1, "x", [], {"title": 5}, {"title": "T", "captions": [{"time": float("nan"), "text": "x"}]},
                {"title": "T", "captions": [{"time": float("inf"), "text": "x"}]},
                {"title": "T", "captions": [{"time": True, "text": "x"}]}):
        result = normalize_story(odd)
        assert result is None or result["captions"] == []


def test_pack_recording_stores_a_valid_story_in_ssr2_metadata():
    story = {"title": "T", "captions": [{"time": 1, "text": "x", "tracker": "b"}, {"time": 0, "text": "late"}]}
    data = pack_recording([b"abcd"], {"scenario": "s"}, story=story)
    assert data[:4] == b"SSR2"
    (size,) = struct.unpack_from("<I", data, 4)
    meta = json.loads(data[8 : 8 + size])
    assert meta == {"scenario": "s", "story": {"title": "T", "captions": [{"time": 1, "text": "x", "tracker": "b"}]}}
    assert pack_recording([b"abcd"], story={"title": "T"})[:4] == b"SSR2"


def test_pack_recording_leaves_out_an_invalid_story():
    assert pack_recording([b"abcd"], story={"title": ""}) == pack_recording([b"abcd"])
    assert pack_recording([b"abcd"], {"a": 1}, story=7) == pack_recording([b"abcd"], {"a": 1})
