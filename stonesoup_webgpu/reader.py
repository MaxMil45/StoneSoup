"""Python reader for legacy SS01, paired EKF/UKF, SM01, SSP1, SSR1 and SSR2 bytes.

Reuses ``stonesoup_webgpu.stream.unpack_frame`` for bare SS01 rows and mirrors the decoding
rules of ``frontend/frame.ts`` so golden files and hex vectors are verified in both languages.
"""

import json
import math
import struct
from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy.linalg import solve_triangular

from stonesoup_webgpu.monitor import _cholesky, _factor_position
from stonesoup_webgpu.stream import HEADER, ROW, unpack_frame

MAX_TRACKS = 1024
MAX_METADATA = 64 * 1024
MAX_RECORDING = 32 * 1024 * 1024
MAX_FRAMES = 1600
MAX_COUNT = 2**24
TOO_MANY = "Too many frames"

SCENE = struct.Struct("<4s5f")
TRUTH_ROW = struct.Struct("<6f")
U32 = struct.Struct("<I")


@dataclass
class TrackRow:
    id: int
    type: int
    flags: int
    dof: int
    mean: tuple[float, ...]
    upper: tuple[float, ...]
    cov: tuple[float, ...]
    lower: tuple[float, ...]
    nis: float
    avg: float
    limit: float
    nees: float = math.nan
    state_dim: int = 6
    truth_dim: int = 6
    jitter: float = 0


@dataclass
class Scene:
    gospa: float
    localisation: float
    missed: int
    false: int
    switches: int


@dataclass
class Detections:
    points: np.ndarray  # (n, 3) float32 east, north, up in metres; NaN where unavailable
    links: list[np.ndarray]  # per side: track ID per detection, 0xFFFFFFFF where unassigned
    truncated: bool = False


@dataclass
class Frame:
    seq: int
    time: float
    tracks: list[TrackRow]
    ekf: list[TrackRow]
    sigma: list[TrackRow] | None = None
    truth: list[tuple[float, ...] | None] | None = None
    scene: Scene | None = None
    pair: list["Frame"] | None = None
    blocks: dict[str, bytes] | None = None
    detections: Detections | None = None
    raw: bytes = b""


def _upper_to_matrix(upper: tuple[float, ...]) -> np.ndarray:
    matrix = np.zeros((6, 6), dtype=float)
    k = 0
    for r in range(6):
        for c in range(r, 6):
            matrix[r, c] = matrix[c, r] = upper[k]
            k += 1
    return matrix


def _nees(mean: tuple[float, ...], truth: tuple[float, ...], upper: tuple[float, ...]) -> float:
    factor = _cholesky(_upper_to_matrix(upper))
    if factor is None:
        return math.nan
    error = np.array([m - t for m, t in zip(mean, truth)], dtype=float)
    solved = solve_triangular(factor, error, lower=True)
    return float(solved @ solved)


def _unpack_bare(buf: bytes) -> tuple[int, float, list[TrackRow]]:
    seq, seconds, raw_rows = unpack_frame(buf)
    if not math.isfinite(seconds):
        raise ValueError("Invalid SS01 state")
    tracks: list[TrackRow] = []
    seen: set[int] = set()
    for values in raw_rows:
        track_id, filter_type, flags, dof = values[0], values[1], values[2], values[3]
        if track_id in seen:
            raise ValueError("Invalid SS01 state")
        seen.add(track_id)
        mean = tuple(float(x) for x in values[4:10])
        upper = tuple(float(x) for x in values[10:31])
        nis, avg, limit = float(values[31]), float(values[32]), float(values[33])
        unscored = (flags & 4) != 0
        if not all(math.isfinite(x) for x in mean + upper):
            raise ValueError("Invalid SS01 state")
        scores = (nis, avg, limit)
        if unscored:
            if not all(math.isnan(x) for x in scores):
                raise ValueError("Invalid SS01 state")
        elif not all(math.isfinite(x) for x in scores):
            raise ValueError("Invalid SS01 state")
        cov = (upper[0], upper[2], upper[4], upper[11], upper[13], upper[18])
        lower = _factor_position(cov)
        if lower is None:
            raise ValueError("Invalid SS01 state")
        tracks.append(
            TrackRow(
                id=track_id,
                type=filter_type,
                flags=flags,
                dof=dof,
                mean=mean,
                upper=upper,
                cov=cov,
                lower=lower,
                nis=nis,
                avg=avg,
                limit=limit,
            )
        )
    return seq, float(seconds), tracks


def _unpack_scene(buf: bytes, offset: int) -> Scene:
    magic, gospa, localisation, missed, false_tracks, switches = SCENE.unpack_from(buf, offset)
    if magic != b"SM01":
        raise ValueError("Invalid scene trailer")
    if not all(math.isfinite(x) and x >= 0 for x in (gospa, localisation)):
        raise ValueError("Invalid scene trailer")
    counts = (missed, false_tracks, switches)
    if not all(math.isfinite(x) and x >= 0 and x <= MAX_COUNT and x.is_integer() for x in counts):
        raise ValueError("Invalid scene trailer")
    return Scene(
        gospa=float(gospa),
        localisation=float(localisation),
        missed=int(missed),
        false=int(false_tracks),
        switches=int(switches),
    )


def decode_ss01(buf: bytes, *, single_only: bool = False) -> Frame:
    if len(buf) < HEADER.size:
        raise ValueError("Missing header")
    magic, _seq, count, _seconds = HEADER.unpack_from(buf)
    if magic != b"SS01":
        raise ValueError("Invalid SS01 frame")
    size = HEADER.size + ROW.size * count
    paired = len(buf) == 2 * size + 24 * count
    scened = len(buf) == size + 24 * count + 24
    single_truth = scened or len(buf) == size + 24 * count
    if (single_only and paired) or count > MAX_TRACKS or (not paired and not single_truth and len(buf) != size):
        raise ValueError("Invalid frame size")
    scene = _unpack_scene(buf, size + 24 * count) if scened else None
    seq, seconds, ekf = _unpack_bare(buf[:size])
    sigma: list[TrackRow] | None = None
    if paired:
        other_seq, other_seconds, sigma = _unpack_bare(buf[size : 2 * size])
        if (
            other_seq != seq
            or other_seconds != seconds
            or any(b.id != a.id or b.type != 2 or a.type != 1 for a, b in zip(ekf, sigma))
        ):
            raise ValueError("Unmatched filter frames")
    truth: list[tuple[float, ...] | None] | None = None
    if paired or single_truth:
        truth = []
        base_offset = (2 if paired else 1) * size
        for i, row in enumerate(ekf):
            values = TRUTH_ROW.unpack_from(buf, base_offset + i * 24)
            if not paired and all(math.isnan(x) for x in values):
                truth.append(None)
                continue
            if not all(math.isfinite(x) for x in values):
                raise ValueError("Invalid ground truth")
            row.nees = _nees(row.mean, values, row.upper)
            if sigma is not None:
                sigma[i].nees = _nees(sigma[i].mean, values, sigma[i].upper)
            truth.append(values)
    return Frame(seq=seq, time=seconds, tracks=ekf, ekf=ekf, sigma=sigma, truth=truth, scene=scene, raw=buf)


def decode_message(buf: bytes) -> Frame:
    from .envelope import unwrap

    message, blocks = unwrap(buf)
    frame = _legacy(message)
    frame.raw = buf
    frame.blocks = blocks
    if "DIMS" in blocks:
        data = blocks["DIMS"]
        sides = [(s.tracks, s.truth) for s in frame.pair] if frame.pair else [(frame.ekf, frame.truth)]
        if frame.sigma is not None:
            sides.append((frame.sigma, frame.truth))
        if len(data) != sum(len(rows) * 10 for rows, _ in sides):
            raise ValueError("Invalid DIMS length")
        dims = struct.iter_unpack("<BBd", data)
        for rows, truth in sides:
            for i, t in enumerate(rows):
                n, m, jitter = next(dims)
                y = truth[i] if truth else None
                if n not in (4, 6) or m not in ((4, 6) if y else (0,)) or not math.isfinite(jitter) or jitter < 0:
                    raise ValueError("Invalid DIMS row")
                t.state_dim, t.truth_dim, t.jitter = n, m, jitter
                t.nees = math.nan
                if n == m and y:
                    L = _cholesky(_upper_to_matrix(t.upper)[:n, :n])
                    if L is not None:
                        z = solve_triangular(L, np.subtract(t.mean, y)[:n], lower=True)
                        t.nees = float(z @ z)
    if "dets" in blocks:
        from .detections import unpack

        owners = [{t.id for t in s.tracks} for s in frame.pair] if frame.pair else [{t.id for t in frame.tracks}]
        frame.detections = Detections(*unpack(blocks["dets"], owners))
    return frame


def _legacy(buf: bytes) -> Frame:
    if len(buf) < 4 or buf[:4] != b"SSP1":
        return decode_ss01(buf)
    if len(buf) < 44:
        raise ValueError("Incomplete SSP1 frame")
    size_a = U32.unpack_from(buf, 4)[0]
    end = 8 + size_a
    if end + 4 > len(buf) or end + 4 + U32.unpack_from(buf, end)[0] != len(buf):
        raise ValueError("Invalid SSP1 lengths")
    a = decode_ss01(buf[8:end], single_only=True)
    b = decode_ss01(buf[end + 4 :], single_only=True)
    if a.seq != b.seq or a.time != b.time:
        raise ValueError("Unmatched tracker frames")
    return Frame(
        seq=a.seq,
        time=a.time,
        tracks=a.tracks,
        ekf=a.ekf,
        truth=a.truth,
        scene=a.scene,
        pair=[a, b],
        raw=buf,
    )


def open_session(buf: bytes) -> tuple[list[Frame], dict[str, Any]]:
    if len(buf) < 8 or len(buf) > MAX_RECORDING:
        raise ValueError("Invalid recording size")
    magic = buf[:4]
    if magic not in (b"SSR1", b"SSR2"):
        raise ValueError("Invalid recording")
    offset = 4
    metadata: dict[str, Any] = {}
    if magic == b"SSR2":
        meta_size = U32.unpack_from(buf, offset)[0]
        offset += 4
        if meta_size > MAX_METADATA or offset + meta_size > len(buf):
            raise ValueError("Invalid metadata length")
        parsed = json.loads(buf[offset : offset + meta_size].decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("Invalid metadata")
        metadata = parsed
        offset += meta_size
    frames: list[Frame] = []
    while offset < len(buf):
        if offset + 4 > len(buf):
            raise ValueError("Missing frame length")
        size = U32.unpack_from(buf, offset)[0]
        offset += 4
        if len(frames) >= MAX_FRAMES:
            raise ValueError(TOO_MANY)
        if size == 0 or offset + size > len(buf):
            raise ValueError("Invalid recording length")
        frames.append(decode_message(buf[offset : offset + size]))
        offset += size
    if not frames:
        raise ValueError("Invalid recording size")
    return frames, metadata
