"""Capture a scan's detections for the optional ``dets`` block of the SSX1 envelope.

Layout (little-endian): u32 count n (at most 4,096), u8 sides (1, or 2 in a comparison), u8 flags
(bit 0: more detections existed than were sent), u16 zero, n x 3 float32 (east, north, up in metres, NaN
where the detection does not determine that coordinate), then ``sides`` x n u32 track IDs (0xFFFFFFFF where
the tracker used the detection in no emitted row). A detection's ID is its index in the scan. An unassigned
detection does not prove it is clutter: a tracker may have gated it or left it for initiation.
"""

import math
import struct
from typing import Any

import numpy as np

MAX_DETECTIONS = 4096
NONE = 0xFFFFFFFF
HEAD = struct.Struct("<IBBH")
# State index to ENU axis for [x, vx, y, vy, z, vz].
_AXIS = {0: 0, 2: 1, 4: 2}


def default_model(tracker):
    """The model with which the tracker reads a detection that has none, or None.

    It is the updater's. A hypothesiser has an updater of its own, and what that one predicts is what gets scored.
    """
    updaters = [getattr(tracker, "updater", None)]
    step = getattr(getattr(tracker, "data_associator", None), "hypothesiser", None)
    while step is not None and len(updaters) < 10:  # A gate wraps another hypothesiser.
        updaters.append(getattr(step, "updater", None))
        step = getattr(step, "hypothesiser", None)
    for updater in reversed(updaters):
        try:
            model = getattr(updater, "measurement_model", None)
        except NotImplementedError:  # A composite updater has one for each part and none of its own.
            continue
        if model is not None:
            return model
    return None


def model_of(detection, default=None):
    """The model the tracker read this detection with: its own, or else ``default`` if that measures as many values."""
    model = getattr(detection, "measurement_model", None)
    if model is not None or default is None:
        return model
    size = np.size(np.asarray(getattr(detection, "state_vector", None)))
    return default if getattr(default, "ndim_meas", size) == size else None


def project(detection, mapping=None, default=None):
    """ENU position of a detection as three floats, NaN for a coordinate it does not determine."""
    out = [math.nan] * 3
    axis = {index: i for i, index in enumerate(mapping[::2])} if mapping else _AXIS
    model = model_of(detection, default)
    if model is None:
        return out
    try:
        z = np.asarray(detection.state_vector, dtype=float).ravel()
        if hasattr(model, "inverse_function"):
            vector = np.asarray(model.inverse_function(detection), dtype=float).ravel()
            for column in getattr(model, "mapping", ()) or ():
                if column in axis and column < vector.size:
                    out[axis[column]] = float(vector[column])
        else:
            matrix = np.atleast_2d(np.asarray(model.matrix(), dtype=float))
            for k, row in enumerate(matrix):
                hot = np.flatnonzero(row)
                if hot.size == 1 and row[hot[0]] == 1 and int(hot[0]) in axis and k < z.size:
                    out[axis[int(hot[0])]] = float(z[k])
    except (NotImplementedError, AttributeError, TypeError, ValueError, np.linalg.LinAlgError):
        return [math.nan] * 3
    limit = float(np.finfo(np.float32).max)
    return [v if math.isfinite(v) and abs(v) <= limit else math.nan for v in out]


def ordered(detections):
    """Detections in a repeatable order (Stone Soup returns sets)."""
    return sorted(detections, key=lambda d: tuple(np.asarray(d.state_vector, dtype=float).ravel()))


def pack(detections, links, mapping=None, default=None):
    """Pack an ordered scan and, per side, a mapping from a detection object to the track ID that used it."""
    sent = detections[:MAX_DETECTIONS]
    points = np.array([project(d, mapping, default) for d in sent], dtype="<f4").reshape(-1, 3)
    parts = [HEAD.pack(len(sent), len(links), int(len(detections) > len(sent)), 0), points.tobytes()]
    for side in links:
        parts.append(np.array([side.get(id(d), NONE) for d in sent], dtype="<u4").tobytes())
    return b"".join(parts)


def pack_used(sides, mapping=None, default=None):
    """Pack only the detections used by tracks, keeping links for shared detections on the same side."""
    by_id: dict[int, tuple[Any, list[list[int]]]] = {}
    for side_index, rows in enumerate(sides):
        for key, detection in sorted(rows, key=lambda pair: pair[0]):
            entry = by_id.get(id(detection))
            if entry is None:
                slots: list[list[int]] = [[] for _ in sides]
                by_id[id(detection)] = (detection, slots)
            else:
                slots = entry[1]
            slots[side_index].append(key)
    expanded: list[tuple[tuple[float, ...], int, Any, list[int]]] = []
    for detection, slots in by_id.values():
        vector = np.asarray(detection.state_vector, dtype=float).ravel()
        order_key = tuple(math.inf if math.isnan(v) else float(v) for v in vector)
        depth = max(len(s) for s in slots)
        for k in range(depth):
            expanded.append((order_key, k, detection, [s[k] if k < len(s) else NONE for s in slots]))
    expanded.sort(key=lambda item: (item[0], item[1]))
    sent = expanded[:MAX_DETECTIONS]
    points = np.array([project(item[2], mapping, default) for item in sent], dtype="<f4").reshape(-1, 3)
    parts = [HEAD.pack(len(sent), len(sides), int(len(expanded) > len(sent)), 0), points.tobytes()]
    for side_index in range(len(sides)):
        parts.append(np.array([item[3][side_index] for item in sent], dtype="<u4").tobytes())
    return b"".join(parts)


def unpack(data, track_ids):
    """Validate a block against each side's track IDs and return points (n, 3), per-side links and the cut flag."""
    if len(data) < HEAD.size:
        raise ValueError("Invalid dets length")
    n, sides, flags, reserved = HEAD.unpack_from(data)
    if n > MAX_DETECTIONS or sides != len(track_ids) or flags > 1 or reserved:
        raise ValueError("Invalid dets header")
    if len(data) != HEAD.size + 12 * n + 4 * n * sides:
        raise ValueError("Invalid dets length")
    points = np.frombuffer(data, dtype="<f4", count=3 * n, offset=HEAD.size).reshape(n, 3)
    if np.isinf(points).any():
        raise ValueError("Invalid dets position")
    start = HEAD.size + 12 * n
    links = []
    for side, ids in enumerate(track_ids):
        values = np.frombuffer(data, dtype="<u4", count=n, offset=start + 4 * n * side)
        if any(int(v) != NONE and int(v) not in ids for v in values):
            raise ValueError("Invalid dets link")
        links.append(values.copy())
    return points.copy(), links, bool(flags & 1)


def first_side(data):
    """The same block with only side 0, for an endpoint that carries one tracker."""
    n, sides = HEAD.unpack_from(data)[:2]
    if sides == 1:
        return data
    return HEAD.pack(n, 1, data[5], 0) + data[HEAD.size : HEAD.size + 12 * n + 4 * n]


class Tap:
    """Stand in for tracker.detector, remember the scan the tracker just read and pass it through unchanged."""

    def __init__(self, tracker):
        source = getattr(tracker, "detector", None)
        if source is None:
            raise TypeError("detections=True needs tracker.detector")
        self.tracker, self.source, self.scan = tracker, source, None
        tracker.detector = self

    def __iter__(self):
        for stamp, scan in self.source:
            self.scan = scan
            yield stamp, scan

    def __getattr__(self, name):
        return getattr(self.source, name)

    def restore(self):
        self.tracker.detector = self.source
