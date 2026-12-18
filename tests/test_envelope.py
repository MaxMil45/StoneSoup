import struct

import pytest

from stonesoup_webgpu.envelope import envelope
from stonesoup_webgpu.reader import decode_message

EMPTY = struct.pack("<4sIIf", b"SS01", 7, 0, 1.5)
SIDE = struct.pack("<I", len(EMPTY)) + EMPTY


@pytest.mark.parametrize("message", [EMPTY, b"SSP1" + SIDE + SIDE])
def test_extensions(message):
    buf = envelope(message, note=b"ok")
    f = decode_message(buf)
    assert f.raw == buf and f.seq == 7 and f.time == 1.5 and not f.tracks
    assert f.blocks == {"note": b"ok"}
    assert bool(f.pair) == message.startswith(b"SSP1")
    for bad in (buf[:-1], buf + buf[-10:], buf.replace(b"note", b"NOPE"), buf[:4] + b"0000" + buf[8:]):
        with pytest.raises(ValueError):
            decode_message(bad)
