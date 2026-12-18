"""Property tests for the Python SS01 encoder and decoder using Hypothesis."""

import math
import struct

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from legacy_reader import decode_message
from stonesoup.types.state import GaussianState

from stonesoup_webgpu.stream import HEADER, ROW, UPPER, StoneSoupWebGPUStream, unpack_frame

FINITE_MEAN = st.floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False, width=32)
FINITE_SECONDS = st.floats(min_value=0.0, max_value=1e7, allow_nan=False, allow_infinity=False, width=32)
POS_DIAG = st.floats(min_value=0.0625, max_value=1024.0, allow_nan=False, allow_infinity=False, width=32)
OFF_DIAG = st.floats(min_value=-5.0, max_value=5.0, allow_nan=False, allow_infinity=False, width=32)
NIS_SCORE = st.floats(min_value=0.0, max_value=1e5, allow_nan=False, allow_infinity=False, width=32)
DOF_VALUE = st.integers(min_value=1, max_value=65535)


def _pd_covar(diags: list[float], off: list[float]) -> np.ndarray:
    lower = np.zeros((6, 6), dtype=float)
    k = 0
    for i in range(6):
        lower[i, i] = diags[i]
        for j in range(i):
            lower[i, j] = off[k] * 0.05 * min(diags[i], diags[j])
            k += 1
    return lower @ lower.T


@st.composite
def valid_scan(draw):
    count = draw(st.integers(min_value=0, max_value=8))
    ids = draw(st.lists(st.integers(min_value=1, max_value=2**32 - 1), min_size=count, max_size=count, unique=True))
    seconds = draw(FINITE_SECONDS)
    tracks = {}
    scores = {}
    dofs = {}
    unscored = set()
    for track_id in ids:
        mean = np.array(draw(st.lists(FINITE_MEAN, min_size=6, max_size=6)), dtype=float).reshape(6, 1)
        diags = draw(st.lists(POS_DIAG, min_size=6, max_size=6))
        off = draw(st.lists(OFF_DIAG, min_size=15, max_size=15))
        tracks[track_id] = GaussianState(mean, _pd_covar(diags, off))
        dofs[track_id] = draw(DOF_VALUE)
        if draw(st.booleans()):
            unscored.add(track_id)
        else:
            scores[track_id] = draw(NIS_SCORE)
    return seconds, tracks, scores, unscored, dofs


@settings(max_examples=80, deadline=None)
@given(scan=valid_scan())
def test_encoder_round_trips_through_unpack_frame_and_legacy_reader(scan):
    seconds, tracks, scores, unscored, dofs = scan
    stream = StoneSoupWebGPUStream()
    packet = stream.plot_tracks(tracks, scores, seconds, unscored=unscored, dofs=dofs)
    assert len(packet) == HEADER.size + ROW.size * len(tracks)

    seq, decoded_time, rows = unpack_frame(packet)
    assert seq == 0
    assert decoded_time == pytest.approx(seconds, rel=1e-6, abs=1e-6)
    assert len(rows) == len(tracks)

    frame = decode_message(packet)
    assert frame.seq == 0 and len(frame.tracks) == len(tracks)

    for (track_id, state), raw_row, decoded_row in zip(tracks.items(), rows, frame.tracks):
        assert raw_row[0] == decoded_row.id == track_id
        assert raw_row[1] == decoded_row.type == 1
        assert raw_row[3] == decoded_row.dof == dofs[track_id]
        expected_mean = np.asarray(state.state_vector, dtype=np.float32).ravel()
        assert np.allclose(raw_row[4:10], expected_mean, rtol=1e-6, atol=1e-6)
        expected_upper = np.asarray(state.covar, dtype=np.float32)[UPPER]
        assert np.allclose(raw_row[10:31], expected_upper, rtol=1e-6, atol=1e-6)
        if track_id in unscored:
            assert raw_row[2] & 4
            assert all(math.isnan(x) for x in raw_row[31:34])
        else:
            assert not (raw_row[2] & 4)
            assert all(math.isfinite(x) for x in raw_row[31:34])
            assert raw_row[31] == pytest.approx(scores[track_id], rel=1e-6, abs=1e-6)


@settings(max_examples=60, deadline=None)
@given(
    delta=st.integers(min_value=-144, max_value=200).filter(lambda x: x != 0),
    pad_byte=st.integers(min_value=0, max_value=255),
)
def test_mutated_lengths_are_rejected_by_unpack_frame(delta, pad_byte):
    stream = StoneSoupWebGPUStream()
    packet = stream.plot_tracks({1: GaussianState(np.zeros((6, 1)), np.eye(6))}, {1: 1.0}, 0.5)
    mutated = packet[: max(0, len(packet) + delta)] if delta < 0 else packet + bytes([pad_byte]) * delta
    with pytest.raises(ValueError):
        unpack_frame(mutated)


@settings(max_examples=80, deadline=None)
@given(
    flags=st.integers(min_value=0, max_value=255),
    scores=st.tuples(
        st.one_of(st.just(math.nan), st.just(math.inf), st.just(-math.inf), NIS_SCORE),
        st.one_of(st.just(math.nan), st.just(math.inf), st.just(-math.inf), NIS_SCORE),
        st.one_of(st.just(math.nan), st.just(math.inf), st.just(-math.inf), NIS_SCORE),
    ),
)
def test_flag_bit2_requires_three_nans_and_scored_rows_require_finite_scores(flags, scores):
    stream = StoneSoupWebGPUStream()
    buf = bytearray(stream.plot_tracks({1: GaussianState(np.zeros((6, 1)), np.eye(6))}, {1: 1.0}, 0.0))
    buf[HEADER.size + 5] = flags
    struct.pack_into("<3f", buf, HEADER.size + 116, *scores)
    packet = bytes(buf)

    unscored = (flags & 4) != 0
    valid = all(math.isnan(x) for x in scores) if unscored else all(math.isfinite(x) for x in scores)
    if valid:
        frame = decode_message(packet)
        assert frame.tracks[0].flags == flags
    else:
        with pytest.raises(ValueError, match="Invalid SS01 state"):
            decode_message(packet)


@settings(max_examples=60, deadline=None)
@given(
    dof=st.integers(min_value=0, max_value=65535),
    bad_offset=st.integers(min_value=0, max_value=3),
    bad_byte=st.integers(min_value=0, max_value=255),
)
def test_mutated_dofs_round_trip_and_corrupted_magic_rejects(dof, bad_offset, bad_byte):
    stream = StoneSoupWebGPUStream()
    buf = bytearray(stream.plot_tracks({1: GaussianState(np.zeros((6, 1)), np.eye(6))}, {1: 1.0}, 0.0))
    struct.pack_into("<H", buf, HEADER.size + 6, dof)
    _, _, rows = unpack_frame(bytes(buf))
    assert rows[0][3] == dof

    if bad_byte != buf[bad_offset]:
        buf[bad_offset] = bad_byte
        with pytest.raises(ValueError):
            unpack_frame(bytes(buf))
