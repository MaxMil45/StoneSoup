import hashlib
import struct
from itertools import islice

from stream import unpack_frame


def test_linear_packet_hashes(packets):
    paired, root = hashlib.sha256(), hashlib.sha256()
    for packet in packets("linear"):
        paired.update(packet)
        root.update(packet[:3216])
    assert paired.hexdigest() == "042f257ab46ddb257fb970f40d9f3fc835f502e852ade2f45c1a4976204c31df"
    assert root.hexdigest() == "2911fd9e895839406ea5ff0eca61fae34b530dca8d2eb6da89715dce0d215f1d"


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
