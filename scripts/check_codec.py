"""Check, in an environment without Stone Soup, that the codec writes the named golden frame.

Usage: python scripts/check_codec.py tests/fixtures
"""

import importlib.util
import json
import sys
from pathlib import Path

from stonesoup_webgpu_codec import pack_frame, pack_recording

assert importlib.util.find_spec("stonesoup") is None, "this check needs an environment without Stone Soup"
fixtures = Path(sys.argv[1])
spec = json.loads((fixtures / "golden_frame.json").read_text(encoding="utf8"))
frame = pack_frame(spec["seq"], spec["seconds"], spec["rows"])
assert frame.hex() == spec["frame_hex"], "golden frame differs"
assert pack_recording([frame], {"scenario": "golden", "seed": 0}) == (fixtures / "golden.ssr").read_bytes()
print("golden frame ok,", len(frame), "bytes")
