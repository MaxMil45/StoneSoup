"""Freeze legacy wire and recording vectors in Python through the test-only reader."""

import hashlib
import json
import math
from pathlib import Path

import pytest
from legacy_reader import decode_message, open_session

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "tests" / "fixtures" / "legacy_vectors.json").read_text(encoding="utf-8"))


def test_bare_ss01_hex_vector():
    v = MANIFEST["vectors"]["bareSs01"]
    raw = bytes.fromhex(v["hex"])
    assert len(raw) == v["bytes"]
    frame = decode_message(raw)
    assert frame.seq == v["seq"]
    assert frame.time == pytest.approx(v["time"])
    assert len(frame.tracks) == 1
    row = frame.tracks[0]
    assert (row.id, row.flags, row.dof) == (v["trackId"], v["flags"], v["dof"])
    assert list(row.mean) == pytest.approx(v["mean"])
    assert row.nis == pytest.approx(v["nis"])
    assert frame.truth is None and frame.scene is None


def test_sm01_single_hex_vector():
    v = MANIFEST["vectors"]["sm01Single"]
    raw = bytes.fromhex(v["hex"])
    assert len(raw) == v["bytes"]
    frame = decode_message(raw)
    assert (frame.seq, len(frame.tracks)) == (v["seq"], v["trackCount"])
    assert frame.truth is not None and frame.truth[0] is not None and frame.truth[1] is None
    assert frame.tracks[0].nees == pytest.approx(v["matchedNees"], rel=1e-9)
    assert math.isnan(frame.tracks[1].nees)
    assert frame.scene is not None
    assert {
        "gospa": frame.scene.gospa,
        "localisation": frame.scene.localisation,
        "missed": frame.scene.missed,
        "false": frame.scene.false,
        "switches": frame.scene.switches,
    } == v["scene"]


def test_no_score_hex_vector():
    v = MANIFEST["vectors"]["noScoreSingle"]
    raw = bytes.fromhex(v["hex"])
    assert len(raw) == v["bytes"]
    frame = decode_message(raw)
    assert len(frame.tracks) == v["trackCount"]
    unscored, scored = frame.tracks
    assert (unscored.flags, unscored.dof) == (v["unscoredFlags"], v["unscoredDof"])
    assert all(math.isnan(x) for x in (unscored.nis, unscored.avg, unscored.limit))
    assert math.isfinite(scored.nis)


def test_ssp1_and_ssr_hex_vectors():
    ssp = MANIFEST["vectors"]["ssp1Pair"]
    raw_ssp = bytes.fromhex(ssp["hex"])
    assert len(raw_ssp) == ssp["bytes"]
    frame = decode_message(raw_ssp)
    assert frame.pair is not None
    assert (len(frame.pair[0].tracks), len(frame.pair[1].tracks)) == (ssp["sideACount"], ssp["sideBCount"])
    assert frame.pair[0].tracks[0].nees == pytest.approx(ssp["sideANees"], rel=1e-9)

    ssr1 = MANIFEST["vectors"]["ssr1Recording"]
    frames1, meta1 = open_session(bytes.fromhex(ssr1["hex"]))
    assert len(frames1) == ssr1["frameCount"] and meta1 == {}

    ssr2 = MANIFEST["vectors"]["ssr2Recording"]
    frames2, meta2 = open_session(bytes.fromhex(ssr2["hex"]))
    assert len(frames2) == ssr2["frameCount"] and meta2 == ssr2["metadata"]


def test_documented_length_ambiguity_hazard():
    # Appending ASCII 'TEST', little-endian u32(16), and 16 zero bytes (24 bytes total) to a
    # 1-row bare SS01 message gives 168 bytes, which legacy decoders interpret as truth.
    v = MANIFEST["vectors"]["lengthAmbiguityHazard"]
    raw = bytes.fromhex(v["hex"])
    assert len(raw) == v["bytes"] == 168
    frame = decode_message(raw)
    assert frame.truth is not None and frame.truth[0] is not None
    assert frame.truth[0][0] == pytest.approx(v["firstTruthFloat"], rel=1e-6)
    assert frame.tracks[0].nees == pytest.approx(v["nees"], rel=1e-6)
    assert frame.tracks[0].nees > 1.3e25


@pytest.mark.parametrize("name", list(MANIFEST["goldenFiles"]))
def test_golden_recording_decodes_to_expected_fields(name):
    spec = MANIFEST["goldenFiles"][name]
    raw = (ROOT / spec["path"]).read_bytes()
    assert len(raw) == spec["bytes"]
    assert raw[:4].decode("ascii") == spec["magic"]
    if "sha256" in spec:
        assert hashlib.sha256(raw).hexdigest() == spec["sha256"]
    frames, meta = open_session(raw)
    assert len(frames) == spec["frameCount"]
    assert meta == spec["metadata"]
    first, last = frames[0], frames[-1]
    assert (first.seq, last.seq) == (spec["firstSeq"], spec["lastSeq"])
    assert first.time == pytest.approx(spec["firstTime"], abs=1e-6)
    assert last.time == pytest.approx(spec["lastTime"], abs=1e-6)
    assert (len(first.tracks), len(last.tracks)) == (spec["firstTrackCount"], spec["lastTrackCount"])
    assert (first.sigma is not None) == spec["paired"]
    assert (first.pair is not None) == spec["ssp1"]
    if "firstTrackId" in spec:
        assert (first.tracks[0].id, first.tracks[0].flags, first.tracks[0].dof) == (
            spec["firstTrackId"],
            spec["firstTrackFlags"],
            spec["firstTrackDof"],
        )
    if "firstTrackNees" in spec:
        assert first.tracks[0].nees == pytest.approx(spec["firstTrackNees"], rel=1e-9)
    if "firstScene" in spec:
        assert first.scene is not None
        assert vars(first.scene) == spec["firstScene"]
    if "lastScene" in spec:
        assert last.scene is not None
        assert vars(last.scene) == spec["lastScene"]
    if "frame100Ekf0Nees" in spec:
        assert frames[100].ekf[0].nees == pytest.approx(spec["frame100Ekf0Nees"], rel=1e-9)
        assert frames[100].sigma is not None
        assert frames[100].sigma[0].nees == pytest.approx(spec["frame100Ukf0Nees"], rel=1e-9)
    if "frame120SideACount" in spec:
        assert frames[120].pair is not None
        assert len(frames[120].pair[0].tracks) == spec["frame120SideACount"]
        assert len(frames[120].pair[1].tracks) == spec["frame120SideBCount"]
    if name == "no_score.ssr":
        assert all(math.isnan(x) for x in (first.tracks[0].nis, first.tracks[0].avg, first.tracks[0].limit))
        assert last.tracks[0].flags == 6 and math.isnan(last.tracks[0].nis)
