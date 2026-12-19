"""Write the named golden frame shared by the Python codec and the TypeScript producer.

The inputs live in tests/fixtures/golden_frame.json (plain numbers, no Stone Soup). Run this after an
intentional change to the SS01 layout; the codec tests fail while the files disagree with the codec.
"""

import json
from pathlib import Path

from stonesoup_webgpu_codec import FILTER_GENERIC, FILTER_PARTICLE, _bound, pack_frame, pack_recording

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
COV = [
    [25, 1.5, 0, 0, 0, 0],
    [1.5, 4, 0, 0, 0, 0],
    [0, 0, 25, 0, 0, 0],
    [0, 0, 0, 4, 0, 0],
    [0, 0, 0, 0, 16, 0],
    [0, 0, 0, 0, 0, 1],
]
ROWS = [
    {
        "id": 1,
        "filter": FILTER_GENERIC,
        "dof": 3,
        "flags": 0,
        "mean": [100, 5, 200, -3, 50, 0.25],
        "cov": COV,
        "nis": 2.5,
        "avg": 3.0,
        "limit": _bound(3, 1),
    },
    {
        "id": 2,
        "filter": FILTER_PARTICLE,
        "dof": 3,
        "flags": 1,
        "mean": [-40, 0.5, 15, 2, 8, 0],
        "cov": COV,
        "nis": 9.0,
        "avg": 8.5,
        "limit": _bound(3, 1),
    },
    {"id": 3, "filter": FILTER_GENERIC, "dof": 3, "flags": 0, "mean": [0, 0, 0, 0, 0, 0], "cov": COV},
]


def main():
    frame = pack_frame(7, 1.5, ROWS)
    spec = {"name": "golden", "seq": 7, "seconds": 1.5, "rows": ROWS, "frame_hex": frame.hex()}
    (FIXTURES / "golden_frame.json").write_text(json.dumps(spec, indent=1) + "\n", encoding="utf8")
    (FIXTURES / "golden.ssr").write_bytes(pack_recording([frame], {"scenario": "golden", "seed": 0}))


if __name__ == "__main__":
    main()
