"""Opt-in SSX1 framing. Check all offsets before copying any payload."""

import re
import struct

HEADER = struct.Struct("<4sII")
BLOCK = struct.Struct("<4sI")
LIMIT = 1024 * 1024
NEWER = "Newer format, update the viewer"


def envelope(message: bytes, **blocks: bytes) -> bytes:
    """Wrap one legacy message. Use lowercase initial letters for optional tags."""
    if len(message) + HEADER.size + sum(8 + len(v) for v in blocks.values()) > LIMIT:
        raise ValueError("Oversize SSX1")
    parts = [HEADER.pack(b"SSX1", 1, len(message)), message]
    for tag, payload in blocks.items():
        if not re.fullmatch("[A-Za-z][A-Za-z0-9]{3}", tag):
            raise ValueError("Invalid tag")
        parts.extend([BLOCK.pack(tag.encode(), len(payload)), payload])
    result = b"".join(parts)
    unwrap(result)
    return result


def unwrap(buf: bytes):
    """Return legacy bytes and validated tagged blocks."""
    if buf[:4] != b"SSX1":
        return buf, {}
    if not HEADER.size <= len(buf) <= LIMIT:
        raise ValueError("Invalid SSX1 length")
    _, version, size = HEADER.unpack_from(buf)
    if version != 1:
        raise ValueError(NEWER)
    end = offset = HEADER.size + size
    if size < 16 or end > len(buf) or buf[12:16] not in (b"SS01", b"SSP1"):
        raise ValueError("Invalid legacy length")
    spans: dict[str, tuple[int, int]] = {}
    while offset < len(buf):
        if len(spans) >= 32 or offset + 8 > len(buf):
            raise ValueError("Invalid block header")
        raw, length = BLOCK.unpack_from(buf, offset)
        tag = raw.decode("ascii")
        offset += 8
        if not re.fullmatch("[A-Za-z][A-Za-z0-9]{3}", tag) or tag in spans or offset + length > len(buf):
            raise ValueError("Invalid block")
        if tag[0].isupper() and tag != "DIMS":
            raise ValueError(NEWER)
        spans[tag] = (offset, offset + length)
        offset += length
    return buf[12:end], {k: buf[a:b] for k, (a, b) in spans.items()}
