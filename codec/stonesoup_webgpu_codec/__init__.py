"""SS01 frame codec with no Stone Soup dependency.

Pack tracker output into SS01 frames and SSR2 recordings from plain arrays and scores, so a producer
that does not use Stone Soup can feed the viewer. ``pack_frame`` writes explicit scores with numpy
only. ``FrameEncoder`` also keeps the sliding ANIS window (it needs scipy for the chi-square bound).
"""

import json
import struct
import unicodedata
from collections import deque
from collections.abc import Mapping
from functools import lru_cache
from math import isfinite

import numpy as np

__all__ = [
    "FILTER_EKF",
    "FILTER_GENERIC",
    "FILTER_PARTICLE",
    "FILTER_UKF",
    "FLAG_ALERT",
    "FLAG_COASTING",
    "FLAG_UNSCORED",
    "HEADER",
    "ROW",
    "UPPER",
    "FrameEncoder",
    "PlainState",
    "pack_frame",
    "normalize_overlays",
    "normalize_story",
    "pack_recording",
    "unpack_frame",
]

HEADER = struct.Struct("<4sIIf")
ROW = struct.Struct("<IBBH30f")
UPPER = np.triu_indices(6)

# Row byte 4 names the filter. The viewer labels 0 to 3 itself and shows FILTER n for others, unless the
# producer's metadata ``filter_labels`` maps the code to a name.
FILTER_GENERIC = 0
FILTER_EKF = 1
FILTER_UKF = 2
FILTER_PARTICLE = 3

FLAG_ALERT = 1
FLAG_COASTING = 2
FLAG_UNSCORED = 4


def unpack_frame(buf):
    """Return sequence, elapsed seconds and row tuples from one bare SS01 packet."""
    if len(buf) < HEADER.size:
        raise ValueError("Invalid SS01 frame")
    magic, seq, count, seconds = HEADER.unpack_from(buf)
    if magic != b"SS01" or len(buf) != HEADER.size + count * ROW.size:
        raise ValueError("Invalid SS01 frame")
    return seq, seconds, list(ROW.iter_unpack(buf[HEADER.size :]))


@lru_cache(maxsize=4096)
def _bound(total_dof, count):
    # Sum of `count` independent NIS values with `total_dof` degrees of freedom in all
    # is chi-square(total_dof), so the average has a one-sided 95% bound of that over count.
    from scipy.stats import chi2

    return float(chi2.ppf(0.95, total_dof) / count)


class PlainState:
    """A state from plain arrays: a mean of 6 values (E, vE, N, vN, U, vU) and a 6 x 6 covariance."""

    def __init__(self, mean, covar):
        self.state_vector = np.asarray(mean, dtype=float).reshape(6)
        self.covar = np.asarray(covar, dtype=float).reshape(6, 6)


def pack_frame(seq, seconds, rows):
    """Pack explicit rows into one bare SS01 packet, using numpy only.

    Each row is a mapping with ``id``, ``mean`` (6), ``cov`` (6 x 6 or its 21 upper-triangle values in
    row-major order), ``nis``, ``avg`` and ``limit`` (all NaN, or omitted, for an unscored row), and
    optionally ``filter`` (default FILTER_GENERIC), ``flags`` and ``dof`` (default 3). An unscored row sets
    flag bit 2, which is required whenever the scores are NaN.
    """
    buf = bytearray(HEADER.size + ROW.size * len(rows))
    HEADER.pack_into(buf, 0, b"SS01", seq, len(rows), seconds)
    body = np.frombuffer(buf, dtype="<f4", offset=HEADER.size).reshape(-1, 32)
    for i, row in enumerate(rows):
        scores = [float(row.get(k, np.nan)) for k in ("nis", "avg", "limit")]
        scored = not any(np.isnan(scores))
        flags = int(row.get("flags", 0)) | (0 if scored else FLAG_UNSCORED)
        struct.pack_into(
            "<IBBH",
            buf,
            HEADER.size + i * ROW.size,
            row["id"],
            row.get("filter", FILTER_GENERIC),
            flags,
            row.get("dof", 3),
        )
        cov = np.asarray(row["cov"], dtype=float)
        body[i, 2:8] = np.asarray(row["mean"], dtype=float).reshape(6)
        body[i, 8:29] = cov.reshape(6, 6)[UPPER] if cov.size == 36 else cov.reshape(21)
        body[i, 29:] = scores if scored else np.nan
    return bytes(buf)


STORY_LIMITS = {"title": 80, "question": 200, "captions": 16, "text": 280}


def _clean(value):
    """Strip control and separator characters like the viewer's ``clean``; None unless value is a string."""
    if not isinstance(value, str):
        return None
    kept = (c for c in value if unicodedata.category(c)[0] != "C" and unicodedata.category(c) not in ("Zl", "Zp"))
    return "".join(kept).strip()


def _caption(raw, after):
    if not isinstance(raw, Mapping):
        return None
    time, tracker, track = raw.get("time"), raw.get("tracker"), raw.get("track")
    text = _clean(raw.get("text"))
    if isinstance(time, bool) or not isinstance(time, (int, float)) or not 0 <= time < float("inf"):
        return None
    if time < after or not text or len(text) > STORY_LIMITS["text"]:
        return None
    out = {"time": time, "text": text}
    if tracker is not None:
        if tracker not in ("a", "b"):
            return None
        out["tracker"] = tracker
    if track is not None:
        if isinstance(track, float) and track.is_integer():
            track = int(track)
        if isinstance(track, bool) or not isinstance(track, int) or not 0 <= track <= 0xFFFFFFFF:
            return None
        out["track"] = track
    return out


def normalize_story(story):
    """Return the story metadata the viewer will accept, or None when there is no valid story.

    ``story`` is ``{"title": str, "question": str, "captions": [{"time": seconds, "text": str,
    "tracker": "a" | "b", "track": id}]}``. The title is required (1 to 80 characters). The question
    (up to 200 characters) is dropped when invalid. A caption needs a finite time of at least 0 and text of
    1 to 280 characters. Its ``tracker`` and ``track`` are optional, and one that is present but invalid
    drops the caption. Captions must be in time order, and the first 16 valid ones are kept. Control
    characters are removed, as the viewer does. Nothing here raises.
    """
    if not isinstance(story, Mapping):
        return None
    title = _clean(story.get("title"))
    if not title or len(title) > STORY_LIMITS["title"]:
        return None
    question = _clean(story.get("question"))
    captions = []
    raw = story.get("captions")
    for item in raw if isinstance(raw, (list, tuple)) else ():
        if len(captions) >= STORY_LIMITS["captions"]:
            break
        caption = _caption(item, captions[-1]["time"] if captions else 0)
        if caption:
            captions.append(caption)
    out = {"title": title}
    if question and len(question) <= STORY_LIMITS["question"]:
        out["question"] = question
    out["captions"] = captions
    return out


OVERLAY_KINDS = ("runway", "coast", "road", "boundary", "line")
OVERLAY_LIMITS = {"entries": 32, "points": 4096, "name": 80, "enu_m": 1e7}


def _number(value):
    return not isinstance(value, bool) and (isinstance(value, int) or isinstance(value, float) and isfinite(value))


def _valid_origin(origin):
    return (
        isinstance(origin, Mapping)
        and _number(origin.get("lat"))
        and _number(origin.get("lon"))
        and abs(origin["lat"]) <= 90
        and abs(origin["lon"]) <= 180
    )


def _line(raw, geodetic):
    """Return the points of one overlay as lists, or None when any of them is not a valid [a, b] pair."""
    if not isinstance(raw, (list, tuple)) or len(raw) < 2:
        return None
    limits = (90, 180) if geodetic else (OVERLAY_LIMITS["enu_m"],) * 2
    out = []
    for point in raw:
        if not isinstance(point, (list, tuple)) or len(point) != 2 or not all(_number(v) for v in point):
            return None
        if any(abs(v) > limit for v, limit in zip(point, limits)):
            return None
        out.append([point[0], point[1]])
    return out


def normalize_overlays(overlays, origin=None):
    """Return the ground overlays the viewer will accept as a list, skipping invalid entries. Never raises.

    ``overlays`` is a list of ``{"kind": "runway" | "coast" | "road" | "boundary" | "line", "name": str,
    "points": [[lat, lon], ...]}`` or the same with ``"points_enu_m": [[east, north], ...]`` in metres from
    the scene origin. An entry needs a kind and exactly one of the two point lists with at least 2 valid
    points. ``points`` also needs a valid ``origin`` (``{"lat", "lon"}``), and lat and lon must be in
    [-90, 90] and [-180, 180]. ENU values must be finite with magnitude at most 1e7. A name is optional (1 to
    80 characters after control characters are removed) and an invalid one is left out. Entries are taken
    in order: the first 32 valid ones are kept, and one that would take the total past 4,096 points is skipped.
    """
    out, used = [], 0
    for item in overlays if isinstance(overlays, (list, tuple)) else ():
        if len(out) >= OVERLAY_LIMITS["entries"]:
            break
        if not isinstance(item, Mapping) or item.get("kind") not in OVERLAY_KINDS:
            continue
        geodetic, enu = item.get("points"), item.get("points_enu_m")
        if (geodetic is None) == (enu is None) or (geodetic is not None and not _valid_origin(origin)):
            continue
        key = "points" if geodetic is not None else "points_enu_m"
        points = _line(geodetic if geodetic is not None else enu, geodetic is not None)
        if points is None or used + len(points) > OVERLAY_LIMITS["points"]:
            continue
        entry = {"kind": item["kind"]}
        name = _clean(item.get("name"))
        if name and len(name) <= OVERLAY_LIMITS["name"]:
            entry["name"] = name
        entry[key] = points
        out.append(entry)
        used += len(points)
    return out


def pack_recording(packets, metadata=None, *, story=None, overlays=None):
    """Return an SSR2 recording (or SSR1 without metadata) holding the given wire messages.

    ``story`` (see ``normalize_story``) is validated and stored as ``metadata["story"]``, which makes the
    recording SSR2 even without other metadata. An invalid story is left out. ``overlays`` (see
    ``normalize_overlays``) is validated against ``metadata["origin"]`` and stored as ``metadata["overlays"]``
    when any entry is valid.
    """
    head = b"SSR1"
    story = normalize_story(story)
    if story is not None:
        metadata = {**(metadata or {}), "story": story}
    overlays = normalize_overlays(overlays, (metadata or {}).get("origin"))
    if overlays:
        metadata = {**(metadata or {}), "overlays": overlays}
    if metadata is not None:
        raw = json.dumps(metadata, separators=(",", ":")).encode()
        if len(raw) > 65536:
            raise ValueError("Recording metadata is limited to 65,536 bytes")
        head = b"SSR2" + struct.pack("<I", len(raw)) + raw
    return head + b"".join(struct.pack("<I", len(p)) + bytes(p) for p in packets)


class FrameEncoder:
    """Call plot_tracks with {id: state} and fresh NIS scores.

    A state is any object with ``state_vector`` and ``covar`` (a Stone Soup GaussianState, a Track or a
    ``PlainState``). ``dof`` is the default measurement DOF of a row. plot_tracks(dofs={id: dof}) overrides
    it per track and update. A window can mix DOFs: its ANIS is sum(NIS)/n against
    chi-square(sum of the DOFs, 0.95)/n. ``filter_type`` is one code for every row or a mapping from id to
    code (see FILTER_*); the default 1 keeps older producers' bytes unchanged.
    """

    def __init__(self, window=10, dof=3):
        self.window = window
        self.dof = dof
        self.history = {}
        self.seq = 0

    def encode(self, tracks, nis, seconds, filter_type=FILTER_GENERIC, **kwargs):
        """plot_tracks for plain arrays: ``tracks`` maps id to (mean, covariance). Defaults to a generic filter."""
        states = {key: PlainState(*value) for key, value in tracks.items()}
        return self.plot_tracks(states, nis, seconds, filter_type, **kwargs)

    def plot_tracks(self, tracks, nis, seconds, filter_type=1, *, coasting=(), unscored=(), dofs=None):
        # dofs maps a track to its measurement DOF for this scan. A coasting track repeats
        # the DOF of its last update.
        dofs = dofs or {}
        # Rows in unscored carry no NIS: flag bit 2 is set and the three scores are NaN.
        for key in tracks:
            if key not in unscored and key not in (self.history if key in coasting else nis):
                raise ValueError(f"Missing NIS for track {key}")
        for key in self.history.keys() - tracks.keys():
            del self.history[key]
        buf = bytearray(HEADER.size + ROW.size * len(tracks))
        HEADER.pack_into(buf, 0, b"SS01", self.seq, len(tracks), seconds)
        # Keep struct range checks for integer fields and write floats in place.
        rows = np.frombuffer(buf, dtype="<f4", offset=HEADER.size).reshape(-1, 32)
        for i, (key, state) in enumerate(tracks.items()):
            history = self.history.get(key)
            dof = dofs.get(key, history[-1][1] if key in coasting and history else self.dof)
            kind = filter_type[key] if isinstance(filter_type, Mapping) else filter_type
            if key in unscored:
                struct.pack_into("<IBBH", buf, HEADER.size + i * ROW.size, key, kind, 6 if key in coasting else 4, dof)
                rows[i, 2:8] = np.asarray(state.state_vector).reshape(6)
                rows[i, 8:29] = np.asarray(state.covar)[UPPER]
                rows[i, 29:] = np.nan
                continue
            scores = self.history.get(key)
            if scores is None:
                scores = self.history[key] = deque(maxlen=self.window)
            if key not in coasting:
                scores.append((float(nis[key]), dof))
            avg = sum(score for score, _ in scores) / len(scores)
            limit = _bound(sum(d for _, d in scores), len(scores))
            struct.pack_into(
                "<IBBH",
                buf,
                HEADER.size + i * ROW.size,
                key,
                kind,
                2 if key in coasting else int(avg > limit),
                dof,
            )
            rows[i, 2:8] = np.asarray(state.state_vector).reshape(6)
            rows[i, 8:29] = np.asarray(state.covar)[UPPER]
            rows[i, 29:] = scores[-1][0], avg, limit
        self.seq += 1
        return bytes(buf)
