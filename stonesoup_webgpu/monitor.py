"""Adapt Stone Soup trackers to a shared SS01 feed."""

import asyncio
import errno
import json
import re
import struct
import sys
import warnings
from collections import deque
from datetime import datetime
from html import escape
from math import isfinite, pi, sqrt
from queue import SimpleQueue
from threading import Event, Thread
from urllib.parse import quote
from uuid import uuid4

import numpy as np
from scipy.linalg import solve_triangular
from scipy.optimize import linear_sum_assignment
from scipy.spatial.distance import cdist
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.reader.base import GroundTruthReader
from stonesoup.types.groundtruth import GroundTruthPath
from stonesoup.types.multihypothesis import MultipleHypothesis
from stonesoup.types.prediction import Prediction
from stonesoup.types.state import GaussianState, ParticleState
from stonesoup.types.track import Track
from stonesoup.types.update import Update
from stonesoup_webgpu_codec import normalize_overlays, normalize_story

from . import detections as dets
from .detections import Tap
from .diagnosis import diagnose, sample
from .stream import HEADER, ROW, SharedFeed, StoneSoupWebGPUStream, frame_server, radar_residual

MAX_TRACKS = 1024
DEFAULT_GATE = 200.0  # metres
FLOAT32_MAX = float(np.finfo(np.float32).max)
# Aggregate GOSPA is at most cutoff x (tracks + truths) / 2 for order 1, so this leaves room for 3e7 of them.
MAX_GOSPA_CUTOFF = 1e30
# Stone Soup users normally use p = 1 or 2; capping at 10 keeps single-solve (min(d, c) / c)**p
# from underflowing until d < c * 1e-30 while staying fast at 1,024 x 1,024.
MAX_GOSPA_ORDER = 10.0
SCENE = struct.Struct("<4s5f")  # SM01 trailer: GOSPA, localisation, missed, false, switches


def _truth_vectors(source, stamp, dimensions=None, mapping=None):
    if isinstance(source, GroundTruthReader):
        paths = source.groundtruth_paths  # Never advance the detector's simulator.
    else:
        paths = source(stamp) if callable(source) else source
    vectors = {}
    for path in paths:
        try:
            state = path[stamp]
        except IndexError:
            continue
        v = np.asarray(state.state_vector, dtype="<f4").ravel()
        if mapping is not None and v.size > max(mapping):
            v = v[list(mapping)]
        if v.size not in (4, 6) or not np.isfinite(v).all():
            raise ValueError("Expected a finite 4D or 6D ground truth state")
        if dimensions is not None:
            dimensions[path.id] = v.size
        if v.size == 4:
            padded = np.zeros(6, dtype="<f4")
            padded[:4] = v
            v = padded
        vectors[path.id] = v
    return vectors


def _truth_rows(vectors, states, links, gate, stamp):
    rows = np.full((len(states), 6), np.nan, dtype="<f4")
    keys, ids = list(states), list(vectors)
    previous = links.copy()
    links.clear()
    # Only states stamped at the scan time can be scored against truth at that scan time.
    eligible = [i for i, key in enumerate(keys) if states[key].timestamp == stamp]
    if not eligible or not ids:
        return rows.tobytes()
    estimates = [np.asarray(states[keys[i]].state_vector).ravel()[::2] for i in eligible]
    distances = cdist(estimates, np.asarray(list(vectors.values()))[:, ::2])
    columns = {key: j for j, key in enumerate(ids)}
    free = []
    for pos, i in enumerate(eligible):
        key = keys[i]
        j = columns.get(previous.get(key))
        if j is not None and distances[pos, j] <= gate:
            links[key] = ids[j]
            rows[i] = vectors[ids[j]]
            distances[:, j] = np.inf
        else:
            free.append((pos, i))

    if not free:
        return rows.tobytes()

    # One forbidden edge costs more than all feasible edges combined.
    cost = distances[[pos for pos, _ in free]]
    cost[cost > gate] = gate * (len(free) + 1)
    for r, j in zip(*linear_sum_assignment(cost)):
        if cost[r, j] <= gate:
            i = free[r][1]
            links[keys[i]] = ids[j]
            rows[i] = vectors[ids[j]]
    return rows.tobytes()


def _gospa(estimates, truths, cutoff, order):
    """GOSPA with alpha = 2 between position arrays, split into its parts.

    Returns (distance, localisation, missed, false). distance**order equals
    localisation**order + cutoff**order / 2 * (missed + false). Assignment costs are
    (min(d, cutoff) / cutoff) ** order in float64 and solved once with linear_sum_assignment.
    With order in [1, 10], a cost only underflows to 0 when d < cutoff * 1e-30, so any
    mis-ordering among such pairs changes localisation by under cutoff * 1e-30 and cannot
    change missed or false counts (all such pairs lie inside the cut-off). Among assignments
    with the same total distance, which one is chosen is arbitrary; for ordinary orders that
    can change the localisation and the missed and false counts (for example matching two
    pairs at 5 and 5.5 m ties matching one at 0.5 m and leaving the other unmatched at a
    10 m cut-off).
    """
    if not isfinite(order) or not 1 <= order <= MAX_GOSPA_ORDER:
        raise ValueError(f"gospa_order must be finite and between 1 and {MAX_GOSPA_ORDER:g}")
    m, n = len(estimates), len(truths)
    pairs = np.zeros(0)
    if m and n:
        distances = cdist(estimates, truths)
        cost = (np.minimum(distances, cutoff) / cutoff) ** order
        rows, cols = linear_sum_assignment(cost)
        pairs = distances[rows, cols]
        pairs = pairs[pairs < cutoff]
    matched = pairs.size
    missed, false = n - matched, m - matched
    # The largest pair scales the sum, so that terms that underflow are the negligible ones.
    largest = float(np.max(pairs)) if matched else 0.0
    local = largest * float(np.sum((pairs / largest) ** order)) ** (1 / order) if largest else 0.0
    if missed + false:
        total = float(np.sum((pairs / cutoff) ** order)) + (missed + false) / 2
        distance = cutoff * total ** (1 / order)
    else:
        distance = local
    return distance, local, missed, false


def _moments(state):
    """Mean (column) and covariance of a Gaussian state, or of a particle state by moment matching."""
    if isinstance(state, ParticleState):
        mean = np.asarray(state.mean, dtype=float).reshape(-1, 1)
        return mean, np.asarray(state.covar, dtype=float).reshape(mean.size, mean.size)
    return state.state_vector, state.covar


# Unpivoted float64 Cholesky rejects a matrix unless every pre-sqrt pivot d_k satisfies
# d_k > PIVOT_RATIO * max_i A_ii (the largest diagonal entry of the whole matrix, not of the
# current row). In float64 (eps = 2^-52 ~= 2.22e-16), backward error is O(n * eps * max_i A_ii)
# and forward pivot error reaches O(n * eps * cond * max_i A_ii). For n <= 6 and well-conditioned
# inputs (cond <= 1e3), n * eps * cond <= 1.3e-12; rejecting d_k <= 1e-12 * max_i A_ii catches
# singular and indefinite matrices whose rounding leaves spurious positive pivots (such as R1's
# 1e6-scaled 3x3 cases at ~1e-16 * max_i A_ii and k=4013 at ~6e-17 * max_i A_ii) while accepting
# valid covariances up to cond ~ 1e8 (where n * eps * cond ~= 1e-7, matching the 1e-6 NIS
# tolerance) and well-conditioned matrices at any scale from 1e-30 to 1e30. Must match
# `pivotRatio` in frontend/consistency.ts, and the shared fixture checks that it does.
PIVOT_RATIO = 1e-12


def _shifted_positive_definite(rows, n, max_diag):
    """True when A / max_i A_ii - PIVOT_RATIO * I has a Cholesky factor with positive pivots.

    The pivot test alone can pass a singular or indefinite matrix whose rounding leaves one
    spurious final pivot just above the limit (for example [[1000001, 1e6, 1e3], [1e6, 1e6, 0],
    [1e3, 0, 1e6]]). Shifting the normalised matrix down by the limit before factoring makes such
    a matrix fail. Must match `shiftedPositiveDefinite` in frontend/consistency.ts.
    """
    work = [[rows[i][j] / max_diag - (PIVOT_RATIO if i == j else 0.0) for j in range(n)] for i in range(n)]
    lower = [[0.0] * n for _ in range(n)]
    for j in range(n):
        for i in range(j, n):
            x = work[j][i]
            for k in range(j):
                x -= lower[i][k] * lower[j][k]
            if i == j:
                if not x > 0.0:
                    return False
                lower[j][j] = sqrt(x)
            else:
                lower[i][j] = x / lower[j][j]
    return True


def _cholesky(covar):
    """Unpivoted float64 lower Cholesky factor of a symmetric matrix, or None.

    Rejects any matrix with non-finite entries or any pre-sqrt pivot d_k <= PIVOT_RATIO * max_i A_ii.
    Uses the same scalar column-by-column loop as `cholesky` in frontend/consistency.ts so Python
    and TypeScript agree bit-for-bit on validity and factors.
    """
    arr = np.asarray(covar, dtype=float)
    if arr.ndim != 2 or arr.shape[0] != arr.shape[1] or arr.shape[0] == 0:
        return None
    if not np.isfinite(arr).all():
        return None
    n = arr.shape[0]
    rows = arr.tolist()
    max_diag = max(rows[i][i] for i in range(n))
    if not (max_diag > 0.0 and isfinite(max_diag)):
        return None
    if not _shifted_positive_definite(rows, n, max_diag):
        return None
    limit = PIVOT_RATIO * max_diag
    lower = [[0.0] * n for _ in range(n)]
    for j in range(n):
        col_j = rows[j]
        for i in range(j, n):
            x = col_j[i]  # Upper triangle in row order, matching SS01 wire packing.
            row_i = lower[i]
            row_j = lower[j]
            for k in range(j):
                x -= row_i[k] * row_j[k]
            if i == j:
                if not (x > limit and isfinite(x)):
                    return None
                row_j[j] = sqrt(x)
            else:
                v = x / row_j[j]
                if not isfinite(v):
                    return None
                row_i[j] = v
    return np.array(lower, dtype=float)


def _factor_position(upper):
    """Cholesky factor [x, y, z, u, v, w] of the position block (xx, xy, xz, yy, yz, zz), or None.

    Rounds to float32 first (matching the wire bytes) and delegates to `_cholesky`, using the same
    binary64 loop and PIVOT_RATIO * max_i A_ii check as `factor` in frontend/frame.ts.
    """
    with np.errstate(over="ignore"):
        a, b, c, d, e, f = (float(x) for x in np.asarray(upper, dtype=np.float32))
    lower = _cholesky(((a, b, c), (b, d, e), (c, e, f)))
    if lower is None:
        return None
    return (
        float(lower[0, 0]),
        float(lower[1, 0]),
        float(lower[2, 0]),
        float(lower[1, 1]),
        float(lower[2, 1]),
        float(lower[2, 2]),
    )


def _padded(covar):
    covar = np.asarray(covar, dtype=float)
    if len(covar) == 4:  # The encoder pads a 2D state with a unit-variance vertical axis.
        covar = np.pad(covar, ((0, 2), (0, 2)))
        covar[4:, 4:] = np.eye(2)
    return covar


def _wire_matrix(covar):
    """The symmetric matrix the viewer reads: the float32 upper triangle mirrored, or None if
    a value is not finite as float32."""
    with np.errstate(over="ignore"):
        covar32 = _padded(covar).astype(np.float32)
    if not np.isfinite(covar32).all():
        return None
    upper = np.triu(covar32.astype(float))
    return upper + np.triu(upper, 1).T


def _viewable(mean, covar):
    """True if the viewer's decoder accepts the row: finite float32 values and a position
    covariance it can factor. Other covariance entries only need to be finite, so a singular
    velocity block is drawn."""
    with np.errstate(over="ignore"):
        mean32 = np.asarray(mean, dtype=float).astype(np.float32)
        covar32 = np.asarray(covar, dtype=float).astype(np.float32)
    if not (np.isfinite(mean32).all() and np.isfinite(covar32).all()):
        return False
    # The upper triangle of the position block, as in _wire_matrix. A 2D state has a unit-variance vertical axis.
    c = covar32.tolist()
    rows = (
        ((c[0][0], c[0][2], 0.0), (c[0][2], c[2][2], 0.0), (0.0, 0.0, 1.0))
        if len(c) == 4
        else ((c[0][0], c[0][2], c[0][4]), (c[0][2], c[2][2], c[2][4]), (c[0][4], c[2][4], c[4][4]))
    )
    return _cholesky(rows) is not None


def _nees_available(covar):
    """True if the whole 6x6 matrix passes the viewer's NEES factorisation (`nees` in consistency.ts)."""
    full = _wire_matrix(covar)
    return full is not None and _cholesky(full) is not None


def _innovation_score(delta, covar):
    """Squared norm of the whitened innovation (NIS), or None."""
    solved = _whiten(delta, covar)
    return None if solved is None else float(solved @ solved)


def _whiten(delta, covar):
    """Whiten the innovation with a float64 Cholesky factor of S, or return None.

    None means delta or S is not finite, S is not symmetric to 1e-6 of its largest variance, or
    a pivot fails the PIVOT_RATIO test (S is singular to working precision). The result is
    accurate to roughly the condition number of S times 1e-16.
    """
    covar = np.asarray(covar, dtype=float)
    if (
        covar.shape != (delta.size, delta.size)
        or not np.isfinite(delta).all()
        or not np.isfinite(covar).all()
        or np.abs(covar - covar.T).max(initial=0) > 1e-6 * np.abs(covar).max(initial=0)
    ):
        return None
    factor = _cholesky(0.5 * covar + 0.5 * covar.T)
    if factor is None:
        return None
    if delta.size > 6:
        return solve_triangular(factor, delta, lower=True)
    # Forward substitution. For a few rows this is faster than the call into LAPACK.
    lower, solved = factor.tolist(), delta.tolist()
    for i, row in enumerate(lower):
        for k in range(i):
            solved[i] -= row[k] * solved[k]
        solved[i] /= row[i]
    return np.array(solved)


def _drawable(covar):
    """A symmetric covariance the viewer accepts and can score with NEES, or None.

    Resampled particle clouds can be degenerate in some dimension. The viewer rejects a frame
    with a covariance it cannot factor, and NEES needs the whole matrix, so add the smallest
    diagonal jitter that makes both work.
    """
    covar = (covar + covar.T) / 2
    if not np.isfinite(covar).all():
        return None
    scale = max(float(np.max(np.diag(_padded(covar)))), 1e-12)
    for epsilon in (0, 1e-9, 1e-6, 1e-3):
        trial = covar + epsilon * scale * np.eye(len(covar))
        if _viewable(np.zeros(len(covar)), trial) and _nees_available(trial):
            return trial
    return None


def _update_score(state):
    """(NIS or None, DOF, measurement) of an update from a single detection."""
    hypothesis = state.hypothesis
    prediction = getattr(hypothesis, "measurement_prediction", None)
    if isinstance(hypothesis, MultipleHypothesis) or not hypothesis or prediction is None:
        return None, 0, None
    mean, covar = _moments(prediction)
    delta = radar_residual(hypothesis.measurement.state_vector, mean)
    score = _innovation_score(delta, covar)
    return score if score is not None and score <= FLOAT32_MAX else None, delta.size, hypothesis.measurement


def _label(track):
    metadata = getattr(track, "metadata", {}) or {}
    return next((metadata[k] for k in ("label", "name", "callsign") if metadata.get(k)), None)


def _mapping(position, velocity):
    """Interleaved state indices (x, vx, y, vy[, z, vz]) from position_mapping and velocity_mapping, or None."""
    if position is None:
        if velocity is not None:
            raise ValueError("velocity_mapping needs position_mapping")
        return None
    position = tuple(int(i) for i in position)
    # Stone Soup's own models put each velocity right after its position.
    velocity = tuple(i + 1 for i in position) if velocity is None else tuple(int(i) for i in velocity)
    pairs = tuple(i for pair in zip(position, velocity) for i in pair)
    if len(position) not in (2, 3) or len(velocity) != len(position) or min(pairs) < 0 or len(set(pairs)) != len(pairs):
        raise ValueError("position_mapping and velocity_mapping need 2 or 3 different state indices each")
    return pairs


def _check_layout(model, ndim):
    """Refuse a state that a measurement model shows is not [x, vx, y, vy(, z, vz)].

    A 2D constant-acceleration state has six components too, and would be drawn in the wrong place.
    """
    mapping = getattr(model, "mapping", None)
    if mapping is None:
        return
    used = {int(i) for i in mapping if i is not None}
    if isinstance(model, LinearGaussian):
        # A linear sensor may measure velocity as well, or only velocity. A lone odd index beside a position is neither.
        even = {i for i in used if i % 2 == 0}
        wrong = bool(even) and any(i - 1 not in used for i in used - even)
    else:
        wrong = not used <= {0, 2, 4}
    if wrong:
        found = tuple(int(i) for i in mapping if i is not None)
        raise ValueError(
            f"The measurement model reads position from state indices {found}, so this {ndim}-component state is not "
            f"[x, vx, y, vy, z, vz]. Pass monitor(..., position_mapping={found})"
        )


def _gate_distance(state, here, scan, points, taken, default=None):
    """How many standard deviations a coasting track's prediction is from the closest free detection, or NaN.

    ``state`` is the tracker's own prediction and ``here`` its east and north. ``taken`` marks the detections used
    by tracks that already existed when this one was last updated: a track started from the detection that the gate
    turned away does not count.
    """
    gaps = np.where(taken, np.nan, np.hypot(points[:, 0] - here[0], points[:, 1] - here[1]))
    if not np.isfinite(gaps).any():
        return np.nan
    detection = scan[int(np.nanargmin(gaps))]
    model = dets.model_of(detection, default)
    try:
        jacobian = np.asarray(model.jacobian(state), dtype=float)
        covar = jacobian @ np.asarray(state.covar, dtype=float) @ jacobian.T + np.asarray(model.covar(), dtype=float)
        score = _innovation_score(radar_residual(detection.state_vector, model.function(state, noise=False)), covar)
    except (AttributeError, NotImplementedError, TypeError, ValueError, np.linalg.LinAlgError):
        return np.nan
    return np.nan if score is None else sqrt(score)


class _Encoder:
    def __init__(
        self,
        truth_gate,
        coast,
        label,
        gospa=None,
        explain=False,
        mapping=None,
        strict=False,
        model=None,
        capture=False,
    ):
        self.model = model  # The updater's, for detections without their own
        self.mapping = mapping
        self.strict = strict
        self.capture = capture
        self.near = b""
        self.last: dict = {}  # Track ID -> the newest state already handled
        self.since: dict = {}  # Key -> number of tracks that existed at its last update
        self.skipped = 0  # Tracks the latest scan could not draw
        self.warned: set = set()
        self.explain = explain
        self.updates: list | None = None  # A list collects (seconds, key, NIS, DOF, sensor_id, detection)
        self.misses: dict = {}
        self.causes = b""
        self.previous = None
        self.before = None  # The last scan time earlier than `previous`
        self.shown = {}  # Track ID -> the state object drawn at the latest scan time
        self.gospa = gospa  # (cutoff, order) adds the SM01 trailer when truths are given
        self.owners = {}  # Truth ID -> track key it was last linked to
        self.coast = coast
        self.label = label or _label
        self.labels = {}
        self.check_gate = truth_gate is None  # Warn when the default doesn't suit the scene
        self.truth_gate = truth_gate or DEFAULT_GATE
        self.ids = {}
        self.noscore = set()  # Keys whose latest row has no NIS
        self.dofs = {}  # Key -> DOF of its latest measurement
        self.links = {}
        self.measured = {}  # id(detection) -> track ID that used it in the latest scan
        self.used: list = []  # (track ID, detection) for every used detection in the latest scan
        self.stream = None

    def _skip(self, track, reason):
        """Leave one track out of the scan, or raise when strict."""
        if self.strict:
            raise ValueError(f"Track {track.id} {reason}")
        self.skipped += 1
        if reason not in self.warned:
            self.warned.add(reason)
            warnings.warn(f"monitor() left out track {track.id}: it {reason}", stacklevel=2)

    def _view(self, state):
        """The state as [x, vx, y, vy(, z, vz)]: the mapped components, or the state itself."""
        mean, covar = _moments(state)
        if self.mapping is not None:
            index = list(self.mapping)
            if len(mean) <= max(index):
                raise ValueError(f"position_mapping reads index {max(index)} of a {len(mean)}-component state")
            mean, covar = np.asarray(mean)[index], np.asarray(covar)[np.ix_(index, index)]
        elif len(mean) not in (4, 6):
            raise ValueError(
                f"Expected [x, vx, y, vy] or [x, vx, y, vy, z, vz], not {len(mean)} components. "
                "Pass position_mapping, for example (0, 3) for [x, vx, ax, y, vy, ay]"
            )
        return mean, covar

    def _earlier(self, track, previous, stamp):
        """Updates the track received since the last scan before its newest state, oldest first (at most 10)."""
        last = self.last.get(track.id)
        states = getattr(track, "states", None)
        if last is None or not isinstance(states, list) or states[-1] is last:
            return []
        out: list = []
        for state in states[-2::-1]:
            if state is last or len(out) == 10:
                break
            if state.timestamp is None or (previous is not None and state.timestamp <= previous):
                break
            if state.timestamp <= stamp and isinstance(state, Update):
                out.append(state)
        return out[::-1]

    def _observe(self, key, measurement, score, dof, time):
        if self.updates is not None:
            sensor = (getattr(measurement, "metadata", None) or {}).get("sensor_id")
            self.updates.append((time, key, score, dof, sensor, measurement))

    def encode(self, tick, stamp, seconds, tracks, truths, scan=None):
        previous, self.previous = self.previous, stamp
        # Several sensors can report at one time. Their scans share a stamp, and a track may have a new state in each.
        repeat = previous == stamp
        if repeat:
            previous = self.before
        else:
            self.before, self.shown = previous, {}
        ids, stream = self.ids, self.stream
        dimensions = {}
        truth_dims: dict = {}
        states, scores, coasting, unscored = {}, {}, set(), set()
        used = {}
        used_rows: list = []
        misses = {}
        predictions = {}
        last = {}
        self.skipped = 0
        for track in tracks:
            measurement = None
            state = track.state
            held = repeat and self.shown.get(track.id) is state
            particle = isinstance(state, ParticleState)
            if not (particle or isinstance(state, GaussianState)):
                warnings.warn(
                    f"monitor() leaves out tracks with a {type(state).__name__}: it draws Gaussian and particle states",
                    stacklevel=2,
                )
                self.skipped += 1
                continue
            if (
                state.timestamp is None
                or state.timestamp > stamp
                or (previous is not None and state.timestamp <= previous)
            ):
                continue
            earlier = self._earlier(track, previous, stamp)
            last[track.id] = state
            hypothesis = state.hypothesis if isinstance(state, Update) else None
            # PDA and JPDA blend several detections (and the chance of a miss) into one update. No single
            # innovation is chi-square distributed then, so the row is drawn without a score.
            blended = False
            if isinstance(hypothesis, MultipleHypothesis):
                blended = True
                hypothesis = next((h for h in hypothesis if h), None)
            prediction = None if blended else getattr(hypothesis, "measurement_prediction", None)
            score = None
            dof = None
            if not hypothesis:
                # A prediction coasts. Any other state without a detection, such as one from a PHD filter or a
                # filter that keeps no hypotheses, is a real estimate that can't be scored.
                predicted = isinstance(state, Prediction) or isinstance(state, Update)
                if predicted and (state.timestamp != stamp or not self.coast):
                    continue
                key = ids.setdefault(str(track.id), len(ids) + 1)
                if predicted:
                    coasting.add(key)
                if not predicted or stream is None or key not in stream.history or key in self.noscore:
                    unscored.add(key)
            else:
                measurement = hypothesis.measurement
                model = dets.model_of(measurement, self.model)
                if self.mapping is None:
                    _check_layout(model, state.ndim)
                if prediction is not None:
                    mean, covar = _moments(prediction)
                    delta = radar_residual(measurement.state_vector, mean)
                    dof = getattr(model, "ndim_meas", delta.size)
                    if dof != delta.size:
                        raise ValueError("Measurement dimension must match the innovation and fit uint16")
                else:
                    # A blended update, or one without a predicted measurement, has no innovation.
                    delta = None
                    dof = getattr(model, "ndim_meas", measurement.state_vector.size)
                if not 1 <= dof <= 65535:
                    raise ValueError("Measurement dimension must match the innovation and fit uint16")
                if delta is not None:
                    solved = _whiten(delta, covar)
                    score = None if solved is None else float(solved @ solved)
                    if score is not None and not 0 <= score <= FLOAT32_MAX:
                        score = None
                    if score is None and not particle:
                        reason = (
                            "has an innovation covariance that is not positive definite, or a NIS that is not finite"
                        )
                        if self.strict:
                            if np.isfinite(delta).all() and np.isfinite(covar).all():
                                raise np.linalg.LinAlgError(f"Track {track.id} {reason}")
                            raise ValueError(f"Invalid NIS for track {track.id}")
                        if reason not in self.warned:
                            self.warned.add(reason)
                            warnings.warn(f"monitor() can't score track {track.id}: it {reason}", stacklevel=2)
                key = ids.setdefault(str(track.id), len(ids) + 1)
                self.dofs[key] = dof  # Each row carries its own measurement's DOF
                if held:  # Scored in an earlier scan at this time, and this scan didn't use the track.
                    if not self.coast or state.timestamp != stamp:
                        continue
                    coasting.add(key)
                    measurement = None
                if score is None:
                    unscored.add(key)
                else:
                    scores[key] = score
                    self.noscore.discard(key)
                    if not held:
                        self._observe(key, measurement, score, dof, seconds + (state.timestamp - stamp).total_seconds())
            if stream is None:
                self.stream = stream = StoneSoupWebGPUStream(dof=dof or 3)
                stream.seq = tick
            for update in earlier:
                # Several updates in one scan: the row shows the newest, and the ANIS window takes them all.
                extra, size, source = _update_score(update)
                if extra is not None:
                    stream.history.setdefault(key, deque(maxlen=stream.window)).append((extra, size))
                    self._observe(key, source, extra, size, seconds + (update.timestamp - stamp).total_seconds())
            mean, covar = self._view(state)
            jitter = 0.0
            finite = not particle or bool(np.isfinite(mean).all() and np.isfinite(covar).all())
            if particle and finite:
                original = covar
                covar = _drawable(covar)
                if covar is not None:
                    jitter = float(np.max(np.diag(covar - original)))
            if not finite or covar is None or not _viewable(mean, covar):
                coasting.discard(key)
                unscored.discard(key)
                scores.pop(key, None)
                self._skip(track, "has a state or covariance the viewer cannot draw")
                continue
            seen = state
            if particle or self.mapping is not None:
                state = GaussianState(mean, covar, timestamp=state.timestamp)
            if self.explain and score is not None and not (particle or held or repeat) and state.timestamp == stamp:
                miss = sample(
                    measurement, delta, solved, state, self.mapping, getattr(prediction, "covar", None), model
                )
                if miss is not None:
                    misses[key] = ([] if earlier else self.misses.get(key, [])[-9:]) + [miss]
            dimensions[key] = state.ndim, jitter
            if state.ndim == 4:
                # The viewer requires a positive definite position covariance.
                covar = np.pad(state.covar, ((0, 2), (0, 2)))
                covar[4:, 4:] = np.eye(2)
                state = GaussianState(np.pad(state.state_vector, ((0, 2), (0, 0))), covar, timestamp=state.timestamp)
            states[key] = state
            if key in coasting:
                if isinstance(seen, Prediction):
                    predictions[key] = seen
            else:
                self.since[key] = len(ids)
            if measurement is not None and not blended and state.timestamp == stamp:
                used[id(measurement)] = key
                if self.capture:
                    used_rows.append((key, measurement))
            self.shown[track.id] = track.state
            value = self.label(track)
            if isinstance(value, str):
                value = "".join(c for c in value if c.isprintable()).strip()[:16]
                if value:
                    self.labels.pop(str(key), None)
                    self.labels[str(key)] = value
        self.last = {track.id: last.get(track.id, self.last.get(track.id)) for track in tracks}
        self.noscore |= unscored
        # Bound escaped JSON even for non-ASCII labels.
        while len(self.labels) > 2048:
            self.labels.pop(next(iter(self.labels)))
        while len(json.dumps(self.labels)) > 30000:
            for old in list(self.labels)[: max(1, len(self.labels) // 20)]:
                del self.labels[old]
        if len(states) > MAX_TRACKS:
            if self.strict:
                raise ValueError(f"Scan contains {len(states)} tracks, exceeding the limit of 1,024")
            # Keep the longest-lived tracks, so the drawn set is stable from scan to scan.
            keep = set(sorted(states)[:MAX_TRACKS])
            self.skipped += len(states) - MAX_TRACKS
            if "limit" not in self.warned:
                self.warned.add("limit")
                warnings.warn(f"monitor() draws the first 1,024 of {len(states)} tracks", stacklevel=2)
            states = {k: v for k, v in states.items() if k in keep}
            used = {k: v for k, v in used.items() if v in keep}
            if self.capture:
                used_rows = [(k, d) for k, d in used_rows if k in keep]
        if stream is None:
            # Initial empty scans have no measurement dimension yet.
            packet = HEADER.pack(b"SS01", tick, 0, seconds)
        else:
            packet = stream.plot_tracks(
                states,
                scores,
                seconds,
                coasting=coasting,
                unscored=unscored,
                dofs={k: self.dofs[k] for k in states if k in self.dofs},
            )
        if self.explain:
            # Read the actual SS01 flag after scoring. A gap, coast, repeated
            # stamp or unsupported update breaks the directional evidence.
            self.misses = misses
            alerts = {
                k: misses[k] for i, k in enumerate(states) if k in misses and packet[HEADER.size + i * ROW.size + 5] & 1
            }
            causes = diagnose(alerts) if alerts else {}
            self.causes = bytes(causes.get(k, 0) for k in states) if any(causes.values()) else b""
        self.near = self._near(states, predictions, scan, used) if self.explain and scan and predictions else b""
        if truths is not None:
            vectors = _truth_vectors(truths, stamp, truth_dims, self.mapping)
            if self.check_gate and len(vectors) > 1:
                self.check_gate = False
                places = np.asarray(list(vectors.values()), dtype=float)[:, ::2]
                gaps = cdist(places, places)
                np.fill_diagonal(gaps, np.inf)
                spacing = float(np.median(gaps.min(axis=0)))
                if spacing < self.truth_gate:
                    warnings.warn(
                        f"The targets are about {spacing:.3g} m apart, and truth_gate is {self.truth_gate:g} m by "
                        "default. A track can match the wrong target, which hides ID switches and false tracks. "
                        "Pass a smaller truth_gate",
                        stacklevel=2,
                    )
            packet += _truth_rows(vectors, states, self.links, self.truth_gate, stamp)
            # Keep scan-level GOSPA on a common epoch: withhold SM01 if any emitted row is off-stamp. A scan
            # with a track left out would look better than the tracker is, so it gets no score either.
            if (
                self.gospa is not None
                and not self.skipped
                and all(state.timestamp == stamp for state in states.values())
            ):
                packet += self.scene(states, vectors)
        self.measured = used
        self.used = used_rows
        self.dims = b"".join(
            struct.pack(
                "<BBd",
                dimensions[k][0],
                truth_dims[self.links[k]] if k in self.links and truths is not None else 0,
                dimensions[k][1],
            )
            for k in states
        )
        return packet, len(states), len(ids)

    def _near(self, states, predictions, scan, used):
        """One float32 per row: the distance of a coasting track's closest free detection, or NaN."""
        scan = [d for d in scan if dets.model_of(d, self.model) is not None]
        if not scan:
            return b""
        if len(scan) > dets.MAX_DETECTIONS:  # Too many to look at in real time.
            return b""
        points = np.array([dets.project(d, self.mapping, self.model) for d in scan])
        owners = np.array([used.get(id(d), len(self.ids) + 1) for d in scan])
        out = np.full(len(states), np.nan, dtype="<f4")
        for i, key in enumerate(states):
            if key in predictions:
                here = np.asarray(states[key].state_vector, dtype=float).ravel()[[0, 2]]
                taken = owners <= self.since.get(key, 0)
                out[i] = _gate_distance(predictions[key], here, scan, points, taken, self.model)
        return out.tobytes() if np.isfinite(out).any() else b""

    def scene(self, states, vectors):
        # A switch is a truth now linked to a different track than last time it was linked.
        switches = 0
        for key, truth in self.links.items():
            if self.owners.get(truth, key) != key:
                switches += 1
            self.owners[truth] = key
        estimates = [np.asarray(s.state_vector, dtype=float).ravel()[::2] for s in states.values()]
        truths = [v[::2].astype(float) for v in vectors.values()]
        distance, local, missed, false = _gospa(estimates, truths, *self.gospa)
        if not all(isfinite(x) and x <= FLOAT32_MAX for x in (distance, local)):
            raise ValueError(
                f"GOSPA {distance:g} does not fit in a float32. Lower gospa_cutoff (now {self.gospa[0]:g})."
            )
        return SCENE.pack(b"SM01", distance, local, missed, false, switches)


def _validate_source(tracker):
    """Say what is wrong before a server starts, for something that can't be read scan by scan."""
    if hasattr(tracker, "__iter__") or hasattr(tracker, "__getitem__"):
        return
    if isinstance(tracker, type) or not callable(tracker):
        kind = tracker.__name__ if isinstance(tracker, type) else type(tracker).__name__
        hint = f"not {kind}"
    else:
        hint = f"not a function. Call it: {getattr(tracker, '__name__', 'tracker')}()"
    raise TypeError(f"Expected a tracker that yields (time, tracks), or finished tracks, {hint}")


def _scan(item):
    """One (time, tracks) pair as a tracker yields it. A single track counts as a set of one."""
    try:
        stamp, tracks = item
    except (TypeError, ValueError):
        stamp = tracks = None
    if not isinstance(stamp, datetime):
        raise TypeError(
            f"Expected the tracker to yield (time, tracks) with a datetime, but it yielded a {type(item).__name__}"
            + (f" that starts with a {type(stamp).__name__}" if stamp is not None else "")
        )
    return stamp, {tracks} if isinstance(tracks, Track) else tracks


def _validate_pair(tracker, compare):
    from .recording import Replay

    if isinstance(tracker, Replay) and not isinstance(compare, Replay):
        raise TypeError("Finished tracks have no detections for a second tracker. Compare them with finished tracks")
    if getattr(tracker, "detector", None) is None:
        raise TypeError("Comparison requires a detector on the first tracker")
    for item in (tracker, compare):
        if not callable(getattr(item, "update_tracker", None)):
            raise TypeError("Both trackers must implement update_tracker(time, detections)")


def _scans(tracker, compare, capture=False, peek=False):
    """Yield (stamp, tracks per side, the scan's detections or None). The detector is read once per scan."""
    if compare is None:
        # The gate explanation uses the scan if it can be read. detections=True insists on it.
        tap = Tap(tracker) if capture or (peek and getattr(tracker, "detector", None) is not None) else None
        try:
            for stamp, tracks in map(_scan, tracker):
                yield stamp, (tracks,), tap.scan if tap else None
        finally:
            if tap:
                tap.restore()
        return
    _validate_pair(tracker, compare)
    for stamp, detections in tracker.detector:
        outputs = [item.update_tracker(stamp, detections) for item in (tracker, compare)]
        if any(time != stamp for time, _ in outputs):
            raise ValueError("Tracker timestamps must match the detector scan")
        # Stone Soup returns sets. Give seeded comparisons repeatable row order.
        yield (
            stamp,
            [sorted(rows, key=lambda t: tuple(t.state_vector.ravel())) for _, rows in outputs],
            detections if capture or peek else None,
        )


def _needs_dims(dims, truths):
    """True when a viewer would score NEES against the wrong dimension without the DIMS block.

    A bare SS01 row is padded to 6D, so a 2D track's NEES (chi-square with 4 DOF) would be judged by 6D bounds.
    """
    return truths is not None and any(4 in row[:2] for row in struct.iter_unpack("<BBd", dims))


def _frames(
    tracker,
    truths=None,
    compare=None,
    truth_gate=200.0,
    *,
    coast=False,
    label=None,
    metadata=None,
    gospa=None,
    extensions=False,
    detections=False,
    explain=False,
    mapping=None,
    strict=False,
    updates=None,
):
    from .envelope import envelope
    from .recording import Replay

    if truths is not None and not callable(truths) and not isinstance(truths, GroundTruthReader):
        if iter(truths) is truths:
            truths = tuple(truths)
    explain = explain and extensions is not False
    from_replay = isinstance(tracker, Replay)
    a, b = (
        _Encoder(truth_gate, coast, label, gospa, explain, mapping, strict, dets.default_model(t), bool(detections))
        for t in (tracker, compare)
    )
    if updates is not None:
        a.updates, b.updates = updates
    previous = None
    for tick, (stamp, groups, scan) in enumerate(_scans(tracker, compare, detections, explain)):
        if not tick:
            start = stamp
        elif stamp < previous:
            raise ValueError("Scan timestamps must not move backwards")
        previous = stamp
        seconds = (stamp - start).total_seconds()
        paths = truths
        if compare is not None and callable(truths) and not isinstance(truths, GroundTruthReader):
            paths = tuple(truths(stamp))
        first = a.encode(tick, stamp, seconds, groups[0], paths, scan)
        if metadata is not None:
            if a.skipped or "skipped" in metadata:
                metadata["skipped"] = a.skipped
            metadata["labels"] = a.labels.copy()
        ordered_scan = dets.ordered(scan) if detections and not from_replay else None
        if compare is None:
            extra = (
                {
                    "dets": dets.pack_used([a.used], mapping, a.model)
                    if from_replay
                    else dets.pack(ordered_scan, [a.measured], mapping, a.model)
                }
                if detections
                else {}
            )
            if a.causes:
                extra["diag"] = a.causes
            if a.near:
                extra["near"] = a.near
            wrap = (
                (detections or _needs_dims(a.dims, truths) or bool(a.causes or a.near))
                if extensions is None
                else extensions
            )
            yield (envelope(first[0], DIMS=a.dims, **extra), first[1], first[2]) if wrap else first
            continue
        second = b.encode(tick, stamp, seconds, groups[1], paths, scan)
        if metadata is not None:
            if b.skipped:
                metadata["skipped"] = metadata.get("skipped", 0) + b.skipped
            metadata["compare_labels"] = b.labels.copy()
        left, right = first[0], second[0]
        packet = b"SSP1" + struct.pack("<I", len(left)) + left + struct.pack("<I", len(right)) + right
        causes, near = a.causes or b.causes, a.near or b.near
        if (detections or _needs_dims(a.dims + b.dims, truths) or causes or near) if extensions is None else extensions:
            extra = (
                {
                    "dets": dets.pack_used([a.used, b.used], mapping, a.model or b.model)
                    if from_replay
                    else dets.pack(ordered_scan, [a.measured, b.measured], mapping, a.model or b.model)
                }
                if detections
                else {}
            )
            if causes:
                extra["diag"] = (a.causes or bytes(first[1])) + (b.causes or bytes(second[1]))
            if near:
                blank = struct.pack("<f", float("nan"))
                extra["near"] = (a.near or blank * first[1]) + (b.near or blank * second[1])
            packet = envelope(packet, DIMS=a.dims + b.dims, **extra)
        yield packet, [first[1], second[1]], [first[2], second[2]]


class _ScanThread:
    """Run the tracker in one daemon thread, so a detector that never returns can't keep the process alive."""

    def __init__(self, frames):
        self.frames = frames
        self.loop = asyncio.get_running_loop()
        self.requests: SimpleQueue = SimpleQueue()
        self.thread = Thread(target=self._work, daemon=True)
        self.thread.start()

    def next(self):
        future = self.loop.create_future()
        self.requests.put(future)
        return future

    def close(self, timeout):
        self.requests.put(None)
        self.thread.join(timeout)

    def _deliver(self, future, result, error):
        if not future.done():
            if error is None:
                future.set_result(result)
            else:
                future.set_exception(error)

    def _work(self):
        try:
            while (future := self.requests.get()) is not None:
                result = error = None
                try:
                    result = next(self.frames, None)
                except BaseException as exc:
                    error = exc
                self.loop.call_soon_threadsafe(self._deliver, future, result, error)
        except RuntimeError:
            pass  # The loop closed while a scan was running.
        finally:
            self.frames.close()


class MonitorHandle:
    """A background monitor returned by monitor(block=False)."""

    def __init__(self, *args):
        from collections import deque

        self._pending: deque = deque(maxlen=2)
        self._widget = None
        self._recorder = args[4] if len(args) > 4 else None
        self._grace = 2.0
        self._ready = Event()
        self._error = None
        self._thread = Thread(target=self._serve, args=args, daemon=True)
        self._thread.start()
        self._ready.wait()
        if not hasattr(self, "url"):
            self.wait()  # Propagate startup failures in the calling cell.

    def show(self):
        """Subscribe one notebook view. Replacing it closes the previous comm.

        Slow views keep only the newest two scans, then show stop or error after draining.
        """
        from .notebook import live_widget

        if self._widget is not None:
            self._widget.close()
        self._widget = live_widget(self)
        return self._widget

    def _poll(self):
        if self._pending:
            return self._pending.popleft()
        if self.running:
            return {}, None
        return {"ended": str(self._error) or "Monitor failed" if self._error is not None else "Monitor stopped"}, None

    def _serve(self, *args):
        try:
            asyncio.run(_run(*args, handle=self))
        except BaseException as exc:
            self._error = exc
        finally:
            self._ready.set()

    def _started(self, url, loop, stopping):
        self.url = url
        self.viewer_url = _viewer_url(url)
        self.hosted_url = "https://maxmil45.github.io/StoneSoup/?producer=" + quote(url, safe="")
        self._loop = loop
        self._stopping = stopping
        self._ready.set()

    @property
    def running(self):
        return self._thread.is_alive()

    def wait(self):
        """Wait for shutdown and propagate any tracker error."""
        self._thread.join()
        if self._error is not None:
            raise self._error

    def stop(self, timeout=2.0):
        """Close the server and wait for shutdown. A scan in progress has timeout seconds to finish.

        A detector that is still blocked after that is left behind in a daemon thread, with a warning.
        """
        self._grace = timeout
        if self.running:
            try:
                self._loop.call_soon_threadsafe(self._stopping.set)
            except RuntimeError:
                if not self._loop.is_closed():
                    raise
        self.wait()

    def _repr_html_(self):
        status = "running" if self.running else "stopped"
        if self._error is not None:
            status = "failed: " + escape(repr(self._error))
        link = escape(self.viewer_url)
        return (
            f'<p>Monitor {status} &middot; <a href="{link}" target="_blank" '
            f'rel="noopener">Open viewer</a></p>'
            f'<iframe title="Stone Soup viewer" src="{link}" width="100%" height="540" '
            'allow="local-network-access; fullscreen"></iframe>'
        )


def _viewer_url(url):
    from .viewer import has_bundled_viewer

    if has_bundled_viewer():
        return "http://" + url.split("/")[2] + "/"
    return "https://maxmil45.github.io/StoneSoup/?producer=" + quote(url, safe="")


_FIX_UNITS = {"bearing": (180.0 / pi, "deg"), "clock": (1.0, "s"), "range": (1.0, "m"), "shift": (1.0, "m")}


def _clean_text(value, limit):
    if not isinstance(value, str):
        return ""
    return "".join(ch for ch in value if ch.isprintable() and ch not in "\u2028\u2029").strip()[:limit]


def _finite_float(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        return None
    out = float(value)
    return out if isfinite(out) else None


def _scale_tuple(values, scale):
    if not isinstance(values, (list, tuple)):
        return []
    out = []
    for value in values[:2]:
        fv = _finite_float(value)
        out.append(_finite_float(fv * scale) if fv is not None else None)
    return out


def _fix_score(score):
    if score is None:
        return None
    nis = getattr(score, "nis", None)
    ratio = _finite_float(getattr(nis, "ratio", None))
    alerts = _finite_float(getattr(score, "alert_rate", None))
    if alerts is not None and not 0.0 <= alerts <= 1.0:
        alerts = None
    return {
        "alerts": alerts,
        "nis": ratio if ratio is not None and ratio >= 0.0 else None,
        "verdict": _clean_text(getattr(nis, "verdict", ""), 32),
    }


def _fix_change(change):
    if change is None:
        return None
    kind = _clean_text(getattr(change, "kind", ""), 24)
    if kind in ("process", "measurement", "everything"):
        scale, unit = 1.0, "x"
    elif kind in _FIX_UNITS:
        scale, unit = _FIX_UNITS[kind]
    else:
        scale, unit = 1.0, ""
    start = getattr(change, "start", 0)
    level = _finite_float(getattr(change, "level", None))
    return {
        "kind": kind,
        "unit": unit,
        "size": _scale_tuple(getattr(change, "size", ()), scale),
        "low": _scale_tuple(getattr(change, "low", ()), scale),
        "high": _scale_tuple(getattr(change, "high", ()), scale),
        "start": int(start) if isinstance(start, int) and not isinstance(start, bool) and start >= 0 else 0,
        "problem": _clean_text(getattr(change, "problem", ""), 200),
        # Older sessions have no "level". Their ranges for noise factors were too narrow.
        "level": level if level is not None and 0.0 < level < 1.0 else None,
        "note": _clean_text(getattr(change, "note", ""), 400),
    }


def _fix_metadata(fix):
    """Turn a finished try_fix() result into a JSON-safe dict for session metadata."""
    if fix is None:
        return None
    from .fixing import Fix

    if not isinstance(fix, Fix):
        raise TypeError("fix must be a Fix returned by try_fix()")
    cause = getattr(fix, "cause", None)
    sensor = getattr(fix, "sensor", None)
    if isinstance(sensor, bool):
        sensor = None
    elif isinstance(sensor, (int, np.integer)):
        sensor = int(sensor)
    elif sensor is not None:
        sensor = _clean_text(str(sensor), 32) or None
    scans = getattr(fix, "scans", ())
    scan_range = (
        [int(scans[0]), int(scans[1])]
        if isinstance(scans, (list, tuple))
        and len(scans) == 2
        and all(isinstance(s, (int, np.integer)) and not isinstance(s, bool) and int(s) >= 0 for s in scans)
        else None
    )
    before = getattr(fix, "before", None)
    return {
        "cause": _clean_text(cause, 24) or None,
        "verdict": _clean_text(getattr(fix, "verdict", ""), 32),
        "reason": _clean_text(getattr(fix, "reason", ""), 400),
        "run": _clean_text(getattr(before, "name", ""), 64) if before is not None else "",
        "sensor": sensor,
        "scans": scan_range,
        "change": _fix_change(getattr(fix, "change", None)),
        "before": _fix_score(before),
        "after": _fix_score(getattr(fix, "after", None)),
    }


def _source(
    tracker,
    truths,
    rate_hz,
    name,
    compare,
    compare_name,
    truth_gate,
    coast,
    label,
    attribution,
    gospa,
    origin,
    extensions,
    detections,
    story,
    overlays,
    mapping,
    strict,
    fix=None,
    updates=None,
):
    """The metadata and the packets of a run. The metadata changes while the packets are read."""
    info = {
        "session_id": uuid4().hex,  # Tells a viewer that reconnects whether this is still the same run
        "format_version": 2 if extensions else 1,
        "mode": "live",
        "scenario": name,
        "truth_gate_m": truth_gate or DEFAULT_GATE,
        "rate_hz": rate_hz,
        "filters": [name],
        "producer": {"name": name},
    }
    if compare is None:
        # Rows carry the filter code 1, which the viewer would call EKF whatever the filter is.
        info["filter_labels"] = {"1": name}
    else:
        labels = [
            re.sub(r"[^a-zA-Z0-9 _.-]", "", label).strip()[:14] or fallback
            for label, fallback in zip((name, compare_name), "AB")
        ]
        info.update(comparison="trackers", filters=[name, compare_name], scenario=" vs ".join(labels))
    if attribution:
        info["attribution"] = attribution
    if origin is not None:
        info["origin"] = origin
    if story is not None:
        info["story"] = story
    if overlays:
        info["overlays"] = overlays
    if fix is not None:
        info["fix"] = {**fix, "session_id": info["session_id"]}
    if detections:
        info["detections"] = {"max_per_scan": dets.MAX_DETECTIONS}
    if truths is None:
        gospa = None
    if gospa is not None:
        info["gospa"] = {"cutoff_m": gospa[0], "order": gospa[1], "alpha": 2}
    frames = _frames(
        tracker,
        truths,
        compare,
        truth_gate,
        coast=coast,
        label=label,
        metadata=info,
        gospa=gospa,
        extensions=extensions,
        detections=detections,
        explain=True,
        mapping=mapping,
        strict=strict,
        updates=updates,
    )
    return info, frames


async def _run(settings, port, allow_origins, linger=False, recorder=None, *, handle=None):
    info, frames = _source(**settings)
    name, compare = settings["name"], settings["compare"]
    feed = SharedFeed(backlog=1600)  # As many scans as the viewer keeps
    loop = asyncio.get_running_loop()
    stopping = asyncio.Event()
    try:
        server = await frame_server(
            feed,
            metadata=info,
            port=port,
            allow_origins=allow_origins,
            viewer_mode="live" if compare is None else "compare",
        )
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) == 10048:
            raise OSError(f"Monitor port {port} is already in use. Choose another port.") from exc
        raise
    async with server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        if compare is not None:
            url += "/compare"
        print(f"Viewer {_viewer_url(url)}", flush=True)
        if handle is None:
            print(f"Streaming {name} at {url}", flush=True)
        else:
            handle._info = info
            handle._started(url, loop, stopping)
        scans = _ScanThread(frames)
        try:
            finished = await _broadcast(scans, feed, info, settings, stopping, handle, recorder)
            if finished:
                info["status"] = "finished"
                if linger:
                    end = "Ctrl+C" if handle is None else "stop()"
                    print(
                        f"The tracker finished. The viewer stays open until {end}. Play there starts it again.",
                        flush=True,
                    )
                    try:
                        await stopping.wait()
                    except asyncio.CancelledError:
                        pass  # Ctrl+C ends the wait, not the script.
            await feed.finish(1000, "finished" if finished else "stopped")
        except Exception as exc:
            info["status"] = "failed"
            await feed.finish(1011, f"failed: {type(exc).__name__}: {exc}")
            raise
        finally:
            scans.close(0.5)
            if recorder is not None:
                recorder.close()


async def _broadcast(scans, feed, info, settings, stopping, handle, recorder):
    """Publish one scan per tick. True when the tracker ended, False when it was stopped."""
    rate_hz, compare, detections = settings["rate_hz"], settings["compare"] is not None, settings["detections"]
    loop = asyncio.get_running_loop()
    stopper = asyncio.ensure_future(stopping.wait())
    try:
        deadline = loop.time()
        tick = 0
        while not stopping.is_set():
            deadline = max(deadline, loop.time() - 1 / rate_hz) + 1 / rate_hz
            scan = scans.next()
            await asyncio.wait({scan, stopper}, return_when=asyncio.FIRST_COMPLETED)
            if not scan.done():
                await asyncio.wait({scan}, timeout=handle._grace if handle is not None else 2.0)
                if not scan.done():
                    warnings.warn("The tracker is still busy with a scan. monitor() stopped without it", stacklevel=2)
                    return False
            result = scan.result()
            if result is None:
                return True
            packet, active, total = result
            info.update(
                tick=tick,
                active_tracks=active,
                total_tracks_created=total,
                lag_ms=round(max(0, loop.time() - deadline) * 1000, 2),
            )
            if packet[:4] == b"SSX1":
                info["format_version"] = 2
            single = packet
            if compare:
                from .envelope import envelope, unwrap

                message, blocks = unwrap(packet)
                single = message[8 : 8 + struct.unpack_from("<I", message, 4)[0]]
                if "DIMS" in blocks:
                    extra = {"dets": dets.first_side(blocks["dets"])} if detections else {}
                    if "diag" in blocks:
                        extra["diag"] = blocks["diag"][: active[0]]
                    if "near" in blocks:
                        extra["near"] = blocks["near"][: 4 * active[0]]
                    single = envelope(single, DIMS=blocks["DIMS"][: 10 * active[0]], **extra)
            feed.publish(single, packet)
            if recorder is not None:
                recorder.add(packet, info)
            if handle is not None:
                import json

                handle._pending.append(({"metadata": json.loads(json.dumps(info))}, packet))
            tick += 1
            delay = deadline - loop.time()
            if delay > 0:
                await asyncio.wait({stopper}, timeout=delay)
        return False
    finally:
        stopper.cancel()


def _origin(origin):
    if origin is None:
        return None
    try:
        lat, lon, *rest = origin
        lat, lon = float(lat), float(lon)
        if len(rest) > 1 or not (isfinite(lat) and isfinite(lon) and abs(lat) <= 90 and abs(lon) <= 180):
            raise ValueError
        name = rest[0] if rest else None
        if name is not None and not isinstance(name, str):
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError(
            "origin must be (lat, lon) or (lat, lon, name) with lat in [-90, 90] and lon in [-180, 180]"
        ) from None
    return {"lat": lat, "lon": lon, **({"name": name} if name else {})}


def _settings(
    tracker,
    *,
    truths=None,
    rate_hz=20,
    name="tracker",
    compare=None,
    compare_name="B",
    truth_gate=None,
    coast=True,
    label=None,
    attribution=None,
    scene_metrics=True,
    gospa_cutoff=None,
    gospa_order=1.0,
    origin=None,
    extensions=None,
    detections=None,
    story=None,
    overlays=None,
    position_mapping=None,
    velocity_mapping=None,
    strict=False,
    fix=None,
):
    """Check the options monitor(), record() and score() share, and return the arguments of _source."""
    from .recording import Replay, as_tracker

    tracker, compare = as_tracker(tracker), as_tracker(compare)
    if compare is None:
        _validate_source(tracker)
    if isinstance(truths, GroundTruthPath):
        truths = (truths,)
    if truth_gate is not None and (not isfinite(truth_gate) or truth_gate <= 0):
        raise ValueError("truth_gate must be positive and finite")
    if not isfinite(rate_hz) or rate_hz <= 0:
        raise ValueError("rate_hz must be positive and finite")
    cutoff = gospa_cutoff if gospa_cutoff is not None else truth_gate or DEFAULT_GATE
    if not isfinite(cutoff) or cutoff <= 0:
        raise ValueError("gospa_cutoff must be positive and finite")
    if scene_metrics and cutoff > MAX_GOSPA_CUTOFF:
        raise ValueError(f"gospa_cutoff must be at most {MAX_GOSPA_CUTOFF:g} so the trailer fits in float32")
    if not isfinite(gospa_order) or not 1 <= gospa_order <= MAX_GOSPA_ORDER:
        raise ValueError(f"gospa_order must be finite and between 1 and {MAX_GOSPA_ORDER:g}")
    gospa = (float(cutoff), float(gospa_order)) if scene_metrics else None
    if detections and extensions is False:
        raise ValueError("detections=True needs extensions=True: the dets block lives in the SSX1 envelope")
    if detections is None:
        detections = (
            extensions is not False
            and isinstance(tracker, Replay)
            and (tracker.has_detections() or (isinstance(compare, Replay) and compare.has_detections()))
        )
    mapping = _mapping(position_mapping, velocity_mapping)
    origin = _origin(origin)
    story = normalize_story(story)
    overlays = normalize_overlays(overlays, origin)
    fix = _fix_metadata(fix)
    if compare is not None:
        _validate_pair(tracker, compare)
    if len(json.dumps([overlays, story, attribution, fix])) > 60000:
        warnings.warn("The overlays, story and fix leave no room for labels: this session can't be saved", stacklevel=3)
    return dict(
        tracker=tracker,
        truths=truths,
        rate_hz=rate_hz,
        name=name,
        compare=compare,
        compare_name=compare_name,
        truth_gate=truth_gate,
        coast=coast,
        label=label,
        attribution=attribution,
        gospa=gospa,
        origin=origin,
        extensions=extensions,
        detections=detections,
        story=story,
        overlays=overlays,
        mapping=mapping,
        strict=strict,
        fix=fix,
    )


def monitor(
    tracker,
    *,
    truths=None,
    port=8765,
    rate_hz=20,
    name="tracker",
    allow_origins=(),
    block=True,
    compare=None,
    compare_name="B",
    truth_gate: float | None = None,
    coast=True,
    label=None,
    attribution=None,
    scene_metrics=True,
    gospa_cutoff: float | None = None,
    gospa_order: float = 1.0,
    origin=None,
    extensions=None,
    detections=None,
    story=None,
    overlays=None,
    position_mapping=None,
    velocity_mapping=None,
    strict=False,
    linger=None,
    record=None,
    fix=None,
):
    """Broadcast one scan per tick on loopback until the tracker ends.

    ``tracker`` is anything that yields (time, tracks). A run that is already over works too: pass its track, or a
    set or list of tracks. Its scans are over before a page can open, so the viewer then stays available until
    Ctrl+C or stop(), unless linger=False.

    A viewer that opens late first gets the scans so far (the last 1,600 within 32 MiB). With linger=True the
    viewer stays available after the tracker ends, until Ctrl+C or stop(). That is the default for a blocking call
    from a terminal. Everywhere else the monitor ends with the tracker.
    record="run.ssr" also writes every scan to a recording (see record() for the files and for a run without a viewer).

    By default a message is wrapped in SSX1 when it carries a likely cause of a high ANIS alert
    or when truths is given and the scan has a 2D state or truth (for 4D NEES bounds). Set extensions=True to
    wrap each message, or False to disable wrapping and diagnosis (then all NEES bounds are 6D).
    With detections=True (which wraps each message too) each message also carries the optional dets block: the
    scan's detections as ENU points (NaN for coordinates they do not determine, at most 4,096 per scan) and which track of each tracker used
    each one. Finished tracks send the detections from their Update states automatically unless detections=False or
    extensions=False. The tracker's detector is read once per scan: a single tracker's detector is wrapped while
    the monitor runs, and with compare the detector is read once and both trackers receive the same scan.
    By default this blocks. In Jupyter, pass block=False for a MonitorHandle
    with url, viewer_url, running, stop() and wait().

    Measurement dimensions may vary by update and track.
    Supply datetime-stamped Gaussian (also square-root) or particle updates.
    PDA and JPDA updates are drawn without a NIS. Tracks with any other kind of
    state are left out with a warning. Each frame's
    transmitted timestamp is the scan time (elapsed seconds from the first
    scan); scan timestamps must not move backwards. Updates after the previous
    scan and up to and including the current scan (or up to the first scan) are
    emitted in that scan's frame with their state, covariance and NIS/ANIS from
    state.timestamp, without extrapolating to the scan time. Delayed updates at
    or before the previous scan, future states and untimestamped states are
    skipped. With coast=True a prediction at the scan stamp preserves ANIS.
    label(track) overrides metadata labels. attribution credits the source.
    origin=(lat, lon) or (lat, lon, name) places the scene's ENU origin on Earth. It is
    sent as metadata and the viewer draws a lat/lon graticule and a marker there.
    story={"title", "question", "captions": [{"time", "text", "tracker", "track"}]} adds a scenario story
    (see normalize_story in stonesoup_webgpu_codec). The viewer shows its title and question in a card and
    steps through the captions. Invalid parts are dropped without an error.
    fix accepts a finished Fix returned by try_fix() and shows its verdict and range in the inspector for this
    run and saved session without running try_fix().
    overlays=[{"kind", "name", "points": [[lat, lon], ...] or "points_enu_m": [[east, north], ...]}] draws ground
    lines (runways, coast, roads, boundaries) under the tracks; lat/lon points need origin. Invalid entries are
    skipped (see normalize_overlays in stonesoup_webgpu_codec).
    States are interleaved ENU position/velocity pairs (2D adds zero z/vz with unit variances).
    For any other layout pass position_mapping, the state indices of x, y (and z), for example (0, 3) for
    [x, vx, ax, y, vy, ay] or (0, 2) for a constant-turn state. velocity_mapping defaults to the index after
    each position. Both trackers and any truth with enough components use the same mapping.
    A track the viewer can't draw (a covariance that is not positive definite, for example) is left out with a
    warning, and so are tracks past the first 1,024. The viewer says how many. strict=True raises instead.
    By default both endpoints receive the same stream. With compare set,
    /compare sends both trackers. Each receives the same scan via update_tracker
    from the first detector. The second detector is ignored.
    truths accepts the detector's GroundTruthReader, an iterable of paths,
    or a function returning paths for a timestamp. Only tracks stamped at the
    scan time (exact updates and coasting predictions) are matched to truth at
    that timestamp for NEES; between-scan updates are left unmatched and
    release any previous sticky link. truth_gate sets the maximum association
    distance in metres for both trackers (default 200).
    Each tracker may encode up to 1,024 rows per scan.
    With truths and scene_metrics=True each scan whose emitted rows are all at
    the scan time also carries GOSPA (alpha 2, cut-off gospa_cutoff metres,
    default truth_gate, and order gospa_order in [1, 10]), missed truths, false
    tracks and ID switches in an SM01 trailer; scans with any between-scan
    update withhold the trailer instead of scoring across time.
    """
    settings = _settings(
        tracker,
        truths=truths,
        rate_hz=rate_hz,
        name=name,
        compare=compare,
        compare_name=compare_name,
        truth_gate=truth_gate,
        coast=coast,
        label=label,
        attribution=attribution,
        scene_metrics=scene_metrics,
        gospa_cutoff=gospa_cutoff,
        gospa_order=gospa_order,
        origin=origin,
        extensions=extensions,
        detections=detections,
        story=story,
        overlays=overlays,
        position_mapping=position_mapping,
        velocity_mapping=velocity_mapping,
        strict=strict,
        fix=fix,
    )
    if linger is None:
        finished = settings["tracker"] is not tracker  # Finished tracks were wrapped in a Replay.
        linger = finished or (block and sys.stdin is not None and sys.stdin.isatty())
    recorder = None
    if record is not None:
        from .recording import Recorder

        recorder = Recorder(record)
    args = settings, port, allow_origins, linger, recorder
    if not block:
        return MonitorHandle(*args)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError("An event loop is already running. Use monitor(..., block=False).")
    asyncio.run(_run(*args))
