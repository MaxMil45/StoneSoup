"""Write the seeded crossing recording and the detection vectors shared by the Python and TypeScript tests.

examples/crossing.ssr               the examples/crossing.py comparison with truth, GOSPA, SSX1 and the dets block
tests/fixtures/crossing_dets.json   per scan: points (null for NaN) and the A and B track ID of each detection
tests/fixtures/detections_vectors.json   hand-built blocks with unavailable coordinates, unassigned
                                     detections and a truncated scan, with the bytes and the expected decoding
"""

import json
import struct
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "examples"))

import crossing as crossing_module  # noqa: E402
from crossing import crossing  # noqa: E402

from stonesoup_webgpu import detections as dets  # noqa: E402
from stonesoup_webgpu.envelope import envelope  # noqa: E402
from stonesoup_webgpu.monitor import _frames  # noqa: E402
from stonesoup_webgpu.reader import decode_message  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
NONE = dets.NONE
GATE = crossing_module.GATE


def nulls(array):
    return [None if np.isnan(v) else float(v) for v in np.asarray(array, dtype=float).ravel()]


def write_crossing():
    a, truth, b = crossing()
    packets = [
        p for p, _, _ in _frames(a, truth, b, truth_gate=GATE, gospa=(GATE, 1.0), extensions=True, detections=True)
    ]
    meta = {
        "format_version": 2,
        "scenario": "Wide gate vs Tight gate",
        "filters": ["Wide gate", "Tight gate"],
        "comparison": "trackers",
        "seed": 7,
        "rate_hz": 2,
        "frame_count": len(packets),
        "truth_gate_m": GATE,
        "gospa": {"cutoff_m": GATE, "order": 1, "alpha": 2},
        "detections": {"max_per_scan": dets.MAX_DETECTIONS},
    }
    raw = json.dumps(meta).encode()
    body = b"".join(struct.pack("<I", len(p)) + p for p in packets)
    (ROOT / "examples" / "crossing.ssr").write_bytes(b"SSR2" + struct.pack("<I", len(raw)) + raw + body)
    scans = []
    for packet in packets:
        d = decode_message(packet).detections
        scans.append(
            {
                "points": [nulls(p) for p in d.points],
                "a": [None if v == NONE else int(v) for v in d.links[0]],
                "b": [None if v == NONE else int(v) for v in d.links[1]],
            }
        )
    (FIXTURES / "crossing_dets.json").write_text(json.dumps({"scans": scans}) + "\n", encoding="utf8")


def row(i):
    return {
        "id": i,
        "mean": [10 * i, 0, 20 * i, 0, 0, 0],
        "cov": np.eye(6).tolist(),
        "nis": 1.0,
        "avg": 1.0,
        "limit": 7.0,
        "filter": 1,
    }


def vectors():
    from stonesoup_webgpu_codec import pack_frame

    ss01 = pack_frame(0, 0.0, [row(1), row(2)])
    points = np.array([[1.0, 2.0, 3.0], [4.0, 5.0, np.nan], [np.nan, np.nan, np.nan], [7.0, 8.0, 9.0]], dtype="<f4")
    links = [[1, NONE, NONE, 2]]
    block = dets.HEAD.pack(4, 1, 0, 0) + points.tobytes() + np.array(links[0], dtype="<u4").tobytes()
    out = [
        {
            "name": "unavailable coordinates and an unassigned detection",
            "message_hex": envelope(ss01, dets=block).hex(),
            "points": [nulls(p) for p in points],
            "links": [[None if v == NONE else v for v in links[0]]],
            "truncated": False,
        }
    ]
    cut = (
        dets.HEAD.pack(1, 1, 1, 0)
        + np.array([[1, 2, 3]], dtype="<f4").tobytes()
        + np.array([NONE], dtype="<u4").tobytes()
    )
    out.append(
        {
            "name": "truncated scan",
            "message_hex": envelope(ss01, dets=cut).hex(),
            "points": [[1.0, 2.0, 3.0]],
            "links": [[None]],
            "truncated": True,
        }
    )
    bad = {
        "link to a track that is not in the message": dets.HEAD.pack(1, 1, 0, 0)
        + np.zeros(3, "<f4").tobytes()
        + np.array([9], dtype="<u4").tobytes(),
        "sides do not match the message": dets.HEAD.pack(0, 2, 0, 0),
        "length does not match the count": dets.HEAD.pack(2, 1, 0, 0) + np.zeros(3, "<f4").tobytes(),
        "infinite position": dets.HEAD.pack(1, 1, 0, 0)
        + np.array([np.inf, 0, 0], "<f4").tobytes()
        + np.array([NONE], dtype="<u4").tobytes(),
        "non-zero reserved field": dets.HEAD.pack(0, 1, 0, 1),
        "undefined flag": dets.HEAD.pack(0, 1, 2, 0),
    }
    rejected = [{"name": k, "message_hex": envelope(ss01, dets=v).hex()} for k, v in bad.items()]
    (FIXTURES / "detections_vectors.json").write_text(
        json.dumps({"valid": out, "invalid": rejected}, indent=1) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    write_crossing()
    vectors()
