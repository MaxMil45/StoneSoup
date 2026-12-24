import struct
from itertools import islice
from math import isnan
from types import SimpleNamespace

import pytest

from examples.compare_trackers import comparison
from stonesoup_webgpu.monitor import _frames
from stream import unpack_frame


def test_truth_gate_and_row_limit():
    tracker, truth, _ = comparison()
    for stamp, rows in tracker:
        scan = [(stamp, rows)]
        packet, count, _ = next(_frames(scan, truth))
        if count and not isnan(struct.unpack_from("<f", packet, 16 + 128 * count)[0]):
            tiny, _, _ = next(_frames(scan, truth, truth_gate=1e-9))
            assert all(isnan(v) for v in struct.unpack_from(f"<{6 * count}f", tiny, 16 + 128 * count))
            update = next(t.state for t in rows if getattr(t.state, "hypothesis", None))
            many = [SimpleNamespace(id=i, state=update) for i in range(1025)]
            with pytest.raises(ValueError) as exc:
                next(_frames([(stamp, many)], strict=True))
            assert "1025" in str(exc.value) and "1,024" in str(exc.value)
            break
    else:
        raise AssertionError("Expected a matched update")


def test_independent_trackers_match_single_stream():
    # Replay A through normal tracker iteration in the same deterministic row order.
    tracker, truth, _ = comparison()
    scans = ((stamp, sorted(rows, key=lambda t: tuple(t.state_vector.ravel())))
             for stamp, rows in tracker)
    singles = [packet for packet, _, _ in islice(_frames(scans, truth, compare=None), 24)]
    a, truth, b = comparison()
    b.detector = None
    different = False
    for tick, (packet, active, totals) in enumerate(islice(_frames(a, truth, b), 24)):
        assert packet[:4] == b"SSP1"
        offset, ids, times = 4, [], []
        for side in range(2):
            size, = struct.unpack_from("<I", packet, offset)
            offset += 4
            frame = packet[offset:offset + size]
            offset += size
            if not side:
                assert frame == singles[tick]
            n = active[side]
            assert len(frame) == size == 16 + 152 * n
            seq, seconds, rows = unpack_frame(frame[:16 + 128 * n])
            assert seq == tick
            times.append(seconds)
            ids.append({row[0] for row in rows})
            assert len(ids[-1]) == n and all(1 <= key <= totals[side] for key in ids[-1])
        assert times[0] == times[1] and offset == len(packet)
        different |= ids[0] != ids[1]
    assert tick == 23 and different and min(totals) > 0
