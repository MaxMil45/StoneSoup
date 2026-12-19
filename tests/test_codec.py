"""The Stone Soup-free codec: golden frame, plain-array encoding, filter codes and import independence."""

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import numpy as np
import pytest
from stonesoup_webgpu_codec import (
    FILTER_GENERIC,
    FILTER_PARTICLE,
    FrameEncoder,
    pack_frame,
    pack_recording,
    unpack_frame,
)

FIXTURES = Path(__file__).parent / "fixtures"
GOLDEN = json.loads((FIXTURES / "golden_frame.json").read_text(encoding="utf8"))


def golden_frame():
    return pack_frame(GOLDEN["seq"], GOLDEN["seconds"], GOLDEN["rows"])


def test_named_golden_frame_bytes():
    assert golden_frame().hex() == GOLDEN["frame_hex"]
    assert len(golden_frame()) == 16 + 3 * 128


def test_golden_recording_bytes():
    assert (FIXTURES / "golden.ssr").read_bytes() == pack_recording([golden_frame()], {"scenario": "golden", "seed": 0})


def test_golden_rows_round_trip_with_distinct_filters_and_an_unscored_row():
    seq, seconds, rows = unpack_frame(golden_frame())
    assert (seq, seconds) == (7, 1.5)
    assert [r[1] for r in rows] == [FILTER_GENERIC, FILTER_PARTICLE, FILTER_GENERIC]
    assert [r[2] for r in rows] == [0, 1, 4]
    assert np.isnan(rows[2][-3:]).all()
    assert rows[0][-3] == 2.5 and rows[1][-3] == 9.0


def test_plain_arrays_encode_like_explicit_rows():
    enc = FrameEncoder()
    first = GOLDEN["rows"][0]
    packet = enc.encode({1: (first["mean"], first["cov"])}, {1: first["nis"]}, 0.0)
    explicit = pack_frame(0, 0.0, [{**first, "avg": first["nis"], "flags": 0, "filter": FILTER_GENERIC}])
    _, _, got = unpack_frame(packet)
    _, _, want = unpack_frame(explicit)
    # Window of one: the average is the score itself, and the limit is chi-square(3)/1.
    assert np.allclose(got[0][4:], want[0][4:], equal_nan=True)
    assert got[0][1] == FILTER_GENERIC


def test_encoder_accepts_a_filter_code_per_track():
    enc = FrameEncoder()
    cov = np.eye(6)
    packet = enc.encode(
        {1: ([0] * 6, cov), 2: ([0] * 6, cov)}, {1: 1.0, 2: 1.0}, 0.0, {1: FILTER_GENERIC, 2: FILTER_PARTICLE}
    )
    assert [r[1] for r in unpack_frame(packet)[2]] == [FILTER_GENERIC, FILTER_PARTICLE]


def test_existing_imports_still_resolve_to_the_codec():
    import stonesoup_webgpu_codec as codec

    import stonesoup_webgpu
    import stonesoup_webgpu.stream as stream

    assert stonesoup_webgpu.unpack_frame is codec.unpack_frame
    assert stream.HEADER is codec.HEADER and stream.ROW is codec.ROW
    assert issubclass(stonesoup_webgpu.StoneSoupWebGPUStream, codec.FrameEncoder)
    # The legacy default is still the EKF code, so existing producers' bytes do not change.
    cov = np.eye(6)
    state = type("S", (), {"state_vector": np.zeros(6), "covar": cov})
    assert unpack_frame(stream.StoneSoupWebGPUStream().plot_tracks({1: state}, {1: 1.0}, 0.0))[2][0][1] == 1


def test_codec_runs_without_stonesoup(tmp_path):
    code = textwrap.dedent(
        """
        import importlib.abc, json, sys

        class Block(importlib.abc.MetaPathFinder):
            def find_spec(self, name, path=None, target=None):
                if name.split(".")[0] in ("stonesoup", "stonesoup_webgpu"):
                    raise ImportError("blocked " + name)

        sys.meta_path.insert(0, Block())
        sys.path.insert(0, sys.argv[2])
        from stonesoup_webgpu_codec import pack_frame

        spec = json.load(open(sys.argv[1], encoding="utf8"))
        assert pack_frame(spec["seq"], spec["seconds"], spec["rows"]).hex() == spec["frame_hex"]
        assert "stonesoup" not in sys.modules and "stonesoup_webgpu" not in sys.modules
        """
    )
    script = tmp_path / "probe.py"
    script.write_text(code, encoding="utf8")
    codec_dir = str(Path(__file__).parents[1] / "codec")
    result = subprocess.run(
        [sys.executable, "-I", str(script), str(FIXTURES / "golden_frame.json"), codec_dir],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_unscored_rows_need_no_scores_and_cannot_claim_them():
    row = {"id": 1, "mean": [0] * 6, "cov": np.eye(6), "nis": 1.0}  # a missing avg and limit
    _, _, rows = unpack_frame(pack_frame(0, 0.0, [row]))
    assert rows[0][2] & 4 and np.isnan(rows[0][-3:]).all()


@pytest.mark.parametrize("size", [21, 36])
def test_covariance_may_be_given_as_matrix_or_upper_triangle(size):
    full = np.diag([1.0, 2, 3, 4, 5, 6])
    cov = full if size == 36 else full[np.triu_indices(6)]
    row = {"id": 1, "mean": [0] * 6, "cov": cov, "nis": 1.0, "avg": 1.0, "limit": 7.0}
    assert pack_frame(0, 0.0, [row]) == pack_frame(0, 0.0, [{**row, "cov": full}])
