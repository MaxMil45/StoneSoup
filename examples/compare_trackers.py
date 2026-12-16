"""Compare GNN trackers on one detector. The second requires five hits and
assumes excessive acceleration noise, inflating uncertainty and lowering NEES.
Run with --record to regenerate examples/compare.ssr.
"""
import argparse
import json
import struct
from itertools import islice
from pathlib import Path

import numpy as np
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity

if __package__:
    from .stonesoup_tracker import build_tracker, make_tracker
else:
    from stonesoup_tracker import build_tracker, make_tracker
from stonesoup_webgpu import monitor
from stonesoup_webgpu.monitor import _frames

NAMES = ["Nominal", "High Q"]


def comparison():
    np.random.seed(42)
    first, truth = make_tracker()
    motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(6000.) for _ in range(3)])
    second = build_tracker(first.detector, truth.initial_state, motion, min_points=5)
    return first, truth, second


def record():
    metadata = json.dumps(dict(format_version=1, scenario=" vs ".join(NAMES), filters=NAMES,
                               comparison="trackers", seed=42, rate_hz=20, frame_count=240)).encode()
    with Path(__file__).with_name("compare.ssr").open("wb") as out:
        out.write(b"SSR2" + struct.pack("<I", len(metadata)) + metadata)
        for packet, _, _ in islice(_frames(*comparison()), 240):
            out.write(struct.pack("<I", len(packet)) + packet)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", action="store_true")
    if parser.parse_args().record:
        record()
    else:
        a, truth, b = comparison()
        monitor(a, compare=b, truths=truth, name=NAMES[0], compare_name=NAMES[1])
