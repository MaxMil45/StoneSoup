import hashlib
import platform
import struct
import sys
from itertools import islice

import pytest

from stream import unpack_frame


@pytest.mark.skipif(
    sys.platform == "darwin" and platform.machine() == "arm64",
    reason="Apple Accelerate BLAS/LAPACK rounds differently in the last bit from x86_64 OpenBLAS; "
    "values and determinism are checked by test_linear_values_and_determinism",
)
def test_linear_packet_hashes(linear_packets):
    paired, root = hashlib.sha256(), hashlib.sha256()
    for packet in linear_packets:
        paired.update(packet)
        root.update(packet[:3216])
    assert paired.hexdigest() == "042f257ab46ddb257fb970f40d9f3fc835f502e852ade2f45c1a4976204c31df"
    assert root.hexdigest() == "2911fd9e895839406ea5ff0eca61fae34b530dca8d2eb6da89715dce0d215f1d"


def test_linear_values_and_determinism(packets, linear_packets):
    # Cross-platform value and determinism check for the linear demo (including Apple Silicon,
    # where Accelerate BLAS/LAPACK differs in float32 LSBs from x86_64 OpenBLAS).
    assert len(linear_packets) == 800 and all(len(p) == 7032 for p in linear_packets)
    assert linear_packets[:4] == list(islice(packets("linear"), 4))
    checks = {
        (100, 12): {
            "truth": (1568.7579, -12.2484, 1578.9844, -10.2031, 663.7693, -1.9706),
            "state": (1507.5919, -13.1694, 1594.8844, -9.7000, 672.9933, 1.4528),
            "scores": (4.3976, 2.8164, 4.3773),
        },
        (383, 0): {
            "truth": (-207.5000, -50.0000, 352.7500, 85.0000, 640.0000, 0.0000),
            "state": (110.4107, 71.8265, 193.8640, 20.2398, 646.6354, -0.4349),
            "scores": (11.5034, 6.5939, 4.3773),
        },
    }
    for (tick, idx), expected in checks.items():
        packet = linear_packets[tick]
        truth = struct.unpack_from("<6f", packet, 6432 + idx * 24)
        assert truth == pytest.approx(expected["truth"], abs=1e-3)
        for offset, ftype in ((0, 1), (3216, 2)):
            seq, _, rows = unpack_frame(packet[offset : offset + 3216])
            assert seq == tick and rows[idx][1] == ftype
            assert rows[idx][4:10] == pytest.approx(expected["state"], abs=1e-2)
            assert rows[idx][31:34] == pytest.approx(expected["scores"], abs=1e-2)


def test_radar_values_after_100_ticks(radar_packets):
    # Pin the radar stream too: its RNG order is easy to disturb unnoticed.
    # Trig and LAPACK round differently across platforms, so compare values
    # with a tolerance instead of hashing bytes. A reordered draw moves them
    # by metres, not millimetres.
    late = radar_packets[-1]
    rows = [unpack_frame(late[i:i + 3216])[2][12] for i in (0, 3216)]
    truth = struct.unpack_from("<6f", late, 6432 + 12 * 24)
    expected = {
        "truth": (1650.521, 3.708, 1537.405, -14.198, 595.066, -4.301),
        "ekf": (1608.257, -29.465, 1521.626, -34.643, 579.437, -9.248),
        "ukf": (1678.609, 19.600, 1551.518, -14.223, 585.303, -3.862),
    }
    for name, actual in (("truth", truth), ("ekf", rows[0][4:10]), ("ukf", rows[1][4:10])):
        assert all(abs(x - y) < .05 for x, y in zip(actual, expected[name])), (name, actual)


def test_radar_determinism_and_layout(packets, radar_packets):
    radar = radar_packets[:4]
    assert len(radar) == 4 and radar == list(islice(packets("radar"), 4))
    for tick, packet in enumerate(radar):
        assert len(packet) == 7032
        for index in range(2):
            seq, _, rows = unpack_frame(packet[index*3216:(index+1)*3216])
            assert seq == tick and all(row[1] == index + 1 for row in rows)
