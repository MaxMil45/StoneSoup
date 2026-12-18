"""Adapt Stone Soup trackers to a shared SS01 feed."""
import asyncio
import json
import errno
import re
import struct
from html import escape
from threading import Event, Thread
from urllib.parse import quote
from math import exp, isfinite, log, sqrt

import numpy as np
from scipy.linalg import solve_triangular
from scipy.optimize import linear_sum_assignment
from scipy.spatial.distance import cdist
from stonesoup.reader.base import GroundTruthReader
from stonesoup.types.state import GaussianState, ParticleState
from stonesoup.types.update import GaussianStateUpdate, ParticleStateUpdate

from .stream import HEADER, SharedFeed, StoneSoupWebGPUStream, frame_server, radar_residual


FLOAT32_MAX = float(np.finfo(np.float32).max)
# Aggregate GOSPA is at most cutoff x (tracks + truths) / 2 for order 1, so this leaves room for 3e7 of them.
MAX_GOSPA_CUTOFF = 1e30
SCENE = struct.Struct("<4s5f")  # SM01 trailer: GOSPA, localisation, missed, false, switches


def _truth_vectors(source, stamp):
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
        if v.size not in (4, 6) or not np.isfinite(v).all():
            raise ValueError("Expected a finite 4D or 6D ground truth state")
        if v.size == 4:
            padded = np.zeros(6, dtype="<f4")
            padded[:4] = v
            v = padded
        vectors[path.id] = v
    return vectors


def _truth_rows(vectors, states, links, gate):
    rows = np.full((len(states), 6), np.nan, dtype="<f4")
    keys, ids = list(states), list(vectors)
    previous = links.copy()
    links.clear()
    if not keys or not ids:
        return rows.tobytes()
    estimates = [np.asarray(s.state_vector).ravel()[::2] for s in states.values()]
    distances = cdist(estimates, np.asarray(list(vectors.values()))[:, ::2])
    columns = {key: j for j, key in enumerate(ids)}
    free = []
    for i, key in enumerate(keys):
        j = columns.get(previous.get(key))
        if j is not None and distances[i, j] <= gate:
            links[key] = ids[j]
            rows[i] = vectors[ids[j]]
            distances[:, j] = np.inf
        else:
            free.append(i)

    if not free:
        return rows.tobytes()

    # One forbidden edge costs more than all feasible edges combined.
    cost = distances[free]
    cost[cost > gate] = gate * (len(free) + 1)
    for r, j in zip(*linear_sum_assignment(cost)):
        if cost[r, j] <= gate:
            i = free[r]
            links[keys[i]] = ids[j]
            rows[i] = vectors[ids[j]]
    return rows.tobytes()


def _assign(distances, cutoff, order):
    """Row and column indices minimising the sum of min(d, cutoff) ** order.

    When every positive distance stays well resolved after scaling by the maximum, one
    linear_sum_assignment call is exact. Otherwise the assignment is refined tier by tier from the
    largest remaining distance downward: each tier solves on edges within 1e-10 of its scale and
    uses dual potentials on a zero-padded square problem to keep only zero-reduced-cost edges for
    the smaller tiers.
    """
    clipped = np.minimum(np.asarray(distances, dtype=float), cutoff)
    m, n = clipped.shape
    transposed = m > n
    if transposed:
        clipped = clipped.T
        m, n = n, m
    d_max = float(clipped.max())
    if d_max <= 0:
        rows, cols = np.arange(m), np.arange(m)
        return (cols, rows) if transposed else (rows, cols)
    d_min = float(clipped[clipped > 0].min())
    if order * log(d_min / d_max) > -20.0:
        rows, cols = linear_sum_assignment((clipped / d_max) ** order)
        return (cols, rows) if transposed else (rows, cols)

    # Pad with zero-cost dummy rows so every column is matched and complementary slackness holds.
    matrix = np.zeros((n, n), dtype=float)
    matrix[:m, :] = clipped
    allowed = np.ones((n, n), dtype=bool)
    settled = np.zeros((n, n), dtype=bool)
    rows, cols = np.arange(n), np.arange(n)
    tol = max(1e-13, 1e-14 * n)
    tier_log = log(1e-10)

    for _ in range(n * n + 1):
        remaining = allowed & ~settled & (matrix > 0)
        if not remaining.any():
            break
        scale = float(matrix[remaining].max())
        in_tier = remaining & (matrix >= scale * exp(tier_log / order))
        if not in_tier.any():
            in_tier = remaining & (matrix >= scale)
        weights = np.where(allowed, 0.0, np.inf)
        weights[in_tier] = (matrix[in_tier] / scale) ** order
        rows, cols = linear_sum_assignment(weights)
        if not (remaining & ~in_tier).any():
            break
        inv = np.empty(n, dtype=int)
        inv[cols] = rows
        delta = weights[inv] - weights[inv, np.arange(n)][:, None]
        v = np.zeros(n, dtype=float)
        for _ in range(n):
            v_next = np.minimum(v, (v[:, None] + delta).min(axis=0))
            if np.all(v_next >= v - 1e-15):
                v = v_next
                break
            v = v_next
        u = np.empty(n, dtype=float)
        u[rows] = weights[rows, cols] - v[cols]
        reduced = weights - u[:, None] - v[None, :]
        allowed = allowed & (reduced <= tol)
        allowed[rows, cols] = True
        settled |= in_tier

    keep = rows < m
    r, c = rows[keep], cols[keep]
    return (c, r) if transposed else (r, c)


def _gospa(estimates, truths, cutoff, order):
    """GOSPA with alpha = 2 between position arrays, split into its parts.

    Returns (distance, localisation, missed, false). distance**order equals
    localisation**order + cutoff**order / 2 * (missed + false). Everything is computed
    from distances divided by a scale, so a large order cannot overflow. Among assignments
    with the same total distance, which one is chosen is arbitrary; for ordinary orders that
    can change the localisation and the missed and false counts (for example matching two
    pairs at 5 and 5.5 m ties matching one at 0.5 m and leaving the other unmatched at a
    10 m cut-off).
    """
    m, n = len(estimates), len(truths)
    pairs = np.zeros(0)
    if m and n:
        distances = cdist(estimates, truths)
        rows, cols = _assign(distances, cutoff, order)
        pairs = distances[rows, cols]
        pairs = pairs[pairs < cutoff]
    matched = pairs.size
    missed, false = n - matched, m - matched
    # The largest pair scales the sum, so that terms that underflow are the negligible ones.
    largest = float(pairs.max()) if matched else 0.0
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


# A pivot is refused unless its squared value exceeds this fraction of the variance it started from,
# that is, unless the variable keeps more than 1e-12 of its own variance after conditioning on the
# earlier ones. That is scale-free, so it accepts diag(1e30, 1) and refuses [[2, 2], [2, 2 - 2e-16]],
# where rounding leaves a spurious positive pivot of about 1e-16 of the variance. For float32 data
# it never triggers beyond exact singularity (the smallest step off it is about 1e-7). It must match
# `pivotRatio` in frontend/consistency.ts, and the shared fixture checks that it does.
PIVOT_RATIO = 1e-12


def _factor_position(upper):
    """Cholesky factor [x, y, z, u, v, w] of the position block (xx, xy, xz, yy, yz, zz), or None.

    This is the viewer's test (`factor` in frontend/frame.ts) and does the same binary64 sums
    on the float32 values that are sent, so both sides accept the same covariances. Values
    that are not finite as float32 and pivots that fail the PIVOT_RATIO test are invalid.
    """
    with np.errstate(over="ignore"):
        a, b, c, d, e, f = (float(x) for x in np.asarray(upper, dtype=np.float32))
    if not all(isfinite(x) for x in (a, b, c, d, e, f)) or a <= 0:
        return None
    x = sqrt(a)
    y, z = b / x, c / x
    second = d - y * y
    if not second > PIVOT_RATIO * d:
        return None
    u = sqrt(second)
    v = (e - y * z) / u
    third = f - z * z - v * v
    return (x, y, z, u, v, sqrt(third)) if third > PIVOT_RATIO * f and isfinite(third) else None


def _cholesky(covar):
    """Lower Cholesky factor of a symmetric float64 matrix whose pivots pass PIVOT_RATIO, or None."""
    if not np.isfinite(covar).all():
        return None
    try:
        factor = np.linalg.cholesky(covar)
    except np.linalg.LinAlgError:
        return None
    return factor if (np.diag(factor) ** 2 > PIVOT_RATIO * np.diag(covar)).all() else None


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
        finite = np.isfinite(np.asarray(mean, dtype=float).astype(np.float32)).all()
    full = _wire_matrix(covar)
    return bool(finite and full is not None
                and _factor_position(full[[0, 0, 0, 2, 2, 4], [0, 2, 4, 2, 4, 4]]) is not None)


def _nees_available(covar):
    """True if the whole 6x6 matrix passes the viewer's NEES factorisation (`nees` in consistency.ts)."""
    full = _wire_matrix(covar)
    return full is not None and _cholesky(full) is not None


def _innovation_score(delta, covar):
    """delta' S^-1 delta from a float64 Cholesky factor of S, or None.

    None means delta or S is not finite, S is not symmetric to 1e-6 of its largest variance, or
    a pivot fails the PIVOT_RATIO test (S is singular to working precision). The result is
    accurate to roughly the condition number of S times 1e-16.
    """
    covar = np.asarray(covar, dtype=float)
    if (covar.shape != (delta.size, delta.size) or not np.isfinite(delta).all() or not np.isfinite(covar).all()
            or np.abs(covar - covar.T).max(initial=0) > 1e-6 * np.abs(covar).max(initial=0)):
        return None
    factor = _cholesky(0.5 * covar + 0.5 * covar.T)
    if factor is None:
        return None
    solved = solve_triangular(factor, delta, lower=True)
    return float(solved @ solved)


def _drawable(covar):
    """A symmetric covariance the viewer accepts and can score with NEES, or None.

    Resampled particle clouds can be degenerate in some dimension. The viewer rejects a frame
    with a covariance it cannot factor, and NEES needs the whole matrix, so add the smallest
    diagonal jitter that makes both work.
    """
    covar = (covar + covar.T) / 2
    if not np.isfinite(covar).all():
        return None
    scale = max(float(np.max(np.diag(covar))), 1e-12)
    for epsilon in (0, 1e-9, 1e-6, 1e-3):
        trial = covar + epsilon * scale * np.eye(len(covar))
        if _viewable(np.zeros(len(covar)), trial) and _nees_available(trial):
            return trial
    return None


def _label(track):
    metadata = getattr(track, "metadata", {}) or {}
    return next((metadata[k] for k in ("label", "name", "callsign") if metadata.get(k)), None)


class _Encoder:
    def __init__(self, truth_gate, coast, label, gospa=None):
        self.previous = None
        self.gospa = gospa  # (cutoff, order) adds the SM01 trailer when truths are given
        self.owners = {}  # Truth ID -> track key it was last linked to
        self.coast = coast
        self.label = label or _label
        self.labels = {}
        self.truth_gate = truth_gate
        self.ids = {}
        self.noscore = set()  # Keys whose latest row has no NIS
        self.dofs = {}  # Key -> DOF of its latest measurement
        self.links = {}
        self.stream = None

    def encode(self, tick, stamp, seconds, tracks, truths):
        previous, self.previous = self.previous, stamp
        ids, stream = self.ids, self.stream
        states, scores, coasting, unscored = {}, {}, set(), set()
        for track in tracks:
            state = track.state
            particle = isinstance(state, ParticleState)
            if (not (particle or isinstance(state, GaussianState)) or state.timestamp is None
                    or state.timestamp > stamp
                    or (previous is not None and state.timestamp <= previous)):
                continue
            hypothesis = (state.hypothesis
                          if isinstance(state, (GaussianStateUpdate, ParticleStateUpdate)) else None)
            prediction = getattr(hypothesis, "measurement_prediction", None)
            score = None
            if not hypothesis or (prediction is None and not particle):
                key = ids.get(str(track.id))
                if state.timestamp != stamp or not self.coast or key is None:
                    continue
                if stream is not None and key in stream.history:
                    coasting.add(key)
                elif key in self.noscore:
                    coasting.add(key)
                    unscored.add(key)
                else:
                    continue
            else:
                measurement = hypothesis.measurement
                if prediction is not None:
                    mean, covar = _moments(prediction)
                    delta = radar_residual(measurement.state_vector, mean)
                    dof = getattr(measurement.measurement_model, "ndim_meas", delta.size)
                    if dof != delta.size:
                        raise ValueError("Measurement dimension must match the innovation and fit uint16")
                else:
                    # A particle update without a predicted measurement has no innovation.
                    delta = None
                    dof = getattr(measurement.measurement_model, "ndim_meas", measurement.state_vector.size)
                if not 1 <= dof <= 65535:
                    raise ValueError("Measurement dimension must match the innovation and fit uint16")
                if stream is None:
                    self.stream = stream = StoneSoupWebGPUStream(dof=dof)
                    stream.seq = tick
                if delta is not None:
                    score = _innovation_score(delta, covar)
                    if score is None and not particle:
                        if np.isfinite(delta).all() and np.isfinite(covar).all():
                            raise np.linalg.LinAlgError(
                                f"Innovation covariance of track {track.id} is not positive definite")
                        raise ValueError(f"Invalid NIS for track {track.id}")
                    if score is not None and not 0 <= score <= np.finfo(np.float32).max:
                        if not particle:
                            raise ValueError(f"Invalid NIS for track {track.id}")
                        score = None
                key = ids.setdefault(str(track.id), len(ids) + 1)
                self.dofs[key] = dof  # Each row carries its own measurement's DOF
                if score is None:
                    unscored.add(key)
                else:
                    scores[key] = score
                    self.noscore.discard(key)
            if particle:
                mean, covar = _moments(state)
                covar = _drawable(covar)
                with np.errstate(over="ignore"):
                    mean_ok = np.isfinite(np.asarray(mean, dtype=float).astype(np.float32)).all()
                if covar is None or not mean_ok:
                    coasting.discard(key)
                    unscored.discard(key)
                    scores.pop(key, None)
                    continue
                state = GaussianState(mean, covar, timestamp=state.timestamp)
            if state.ndim == 4:
                # The viewer requires a positive definite position covariance.
                covar = np.pad(state.covar, ((0, 2), (0, 2)))
                covar[4:, 4:] = np.eye(2)
                state = GaussianState(np.pad(state.state_vector, ((0, 2), (0, 0))), covar)
            elif state.ndim != 6:
                raise ValueError("Expected [x, vx, y, vy] or [x, vx, y, vy, z, vz]")
            if not particle and not _viewable(state.state_vector, state.covar):
                raise ValueError(f"Track {track.id} has a state or covariance the viewer cannot draw")
            states[key] = state
            self.noscore |= unscored
            value = self.label(track)
            if isinstance(value, str):
                value = "".join(c for c in value if c.isprintable()).strip()[:16]
                if value:
                    self.labels.pop(str(key), None)
                    self.labels[str(key)] = value
        # Bound escaped JSON even for non-ASCII labels.
        while len(self.labels) > 2048:
            self.labels.pop(next(iter(self.labels)))
        while len(json.dumps(self.labels)) > 30000:
            for old in list(self.labels)[:max(1, len(self.labels) // 20)]:
                del self.labels[old]
        if len(states) > 1024:
            raise ValueError(f"Scan contains {len(states)} tracks, exceeding the limit of 1,024")
        if stream is None:
            # Initial empty scans have no measurement dimension yet.
            packet = HEADER.pack(b"SS01", tick, 0, seconds)
        else:
            packet = stream.plot_tracks(states, scores, seconds, coasting=coasting, unscored=unscored,
                                         dofs={k: self.dofs[k] for k in states if k in self.dofs})
        if truths is not None:
            vectors = _truth_vectors(truths, stamp)
            packet += _truth_rows(vectors, states, self.links, self.truth_gate)
            if self.gospa is not None:
                packet += self.scene(states, vectors)
        return packet, len(states), len(ids)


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
            raise ValueError(f"GOSPA {distance:g} does not fit in a float32. Lower gospa_cutoff (now {self.gospa[0]:g}).")
        return SCENE.pack(b"SM01", distance, local, missed, false, switches)


def _validate_pair(tracker, compare):
    if getattr(tracker, "detector", None) is None:
        raise TypeError("Comparison requires a detector on the first tracker")
    for item in (tracker, compare):
        if not callable(getattr(item, "update_tracker", None)):
            raise TypeError("Both trackers must implement update_tracker(time, detections)")


def _scans(tracker, compare):
    if compare is None:
        for stamp, tracks in tracker:
            yield stamp, (tracks,)
        return
    _validate_pair(tracker, compare)
    for stamp, detections in tracker.detector:
        outputs = [item.update_tracker(stamp, detections) for item in (tracker, compare)]
        if any(time != stamp for time, _ in outputs):
            raise ValueError("Tracker timestamps must match the detector scan")
        # Stone Soup returns sets. Give seeded comparisons repeatable row order.
        yield stamp, [sorted(rows, key=lambda t: tuple(t.state_vector.ravel()))
                      for _, rows in outputs]


def _frames(tracker, truths=None, compare=None, truth_gate=200.0, *, coast=False, label=None, metadata=None,
            gospa=None):
    if truths is not None and not callable(truths) and not isinstance(truths, GroundTruthReader):
        if iter(truths) is truths:
            truths = tuple(truths)
    a, b = (_Encoder(truth_gate, coast, label, gospa) for _ in range(2))
    for tick, (stamp, groups) in enumerate(_scans(tracker, compare)):
        if not tick:
            start = stamp
        seconds = (stamp - start).total_seconds()
        paths = truths
        if compare is not None and callable(truths) and not isinstance(truths, GroundTruthReader):
            paths = tuple(truths(stamp))
        first = a.encode(tick, stamp, seconds, groups[0], paths)
        if metadata is not None:
            metadata["labels"] = a.labels.copy()
        if compare is None:
            yield first
            continue
        second = b.encode(tick, stamp, seconds, groups[1], paths)
        if metadata is not None:
            metadata["compare_labels"] = b.labels.copy()
        left, right = first[0], second[0]
        packet = (b"SSP1" + struct.pack("<I", len(left)) + left
                  + struct.pack("<I", len(right)) + right)
        yield packet, [first[1], second[1]], [first[2], second[2]]


class MonitorHandle:
    """A background monitor returned by monitor(block=False)."""

    def __init__(self, *args):
        self._ready = Event()
        self._error = None
        self._thread = Thread(target=self._serve, args=args, daemon=True)
        self._thread.start()
        self._ready.wait()
        if not hasattr(self, "url"):
            self.wait()  # Propagate startup failures in the calling cell.

    def _serve(self, *args):
        try:
            asyncio.run(_run(*args, handle=self))
        except BaseException as exc:
            self._error = exc
        finally:
            self._ready.set()

    def _started(self, url, loop, stopping):
        self.url = url
        self.viewer_url = "https://maxmil45.github.io/StoneSoup/?producer=" + quote(url, safe="")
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

    def stop(self):
        """Finish any in-flight scan, close the server and wait for shutdown."""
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
        return (f'<p>Monitor {status} &middot; <a href="{link}" target="_blank" '
                f'rel="noopener">Open viewer</a></p>'
                f'<iframe title="Stone Soup viewer" src="{link}" width="100%" height="540" '
                'allow="local-network-access; fullscreen"></iframe>')


async def _run(tracker, truths, port, rate_hz, name, allow_origins, compare, compare_name, truth_gate, coast, label, attribution,
               gospa, origin=None, handle=None):
    info = {"format_version": 1, "mode": "live", "scenario": name,
            "truth_gate_m": truth_gate, "rate_hz": rate_hz, "filters": [name], "producer": {"name": name}}
    feed = SharedFeed()
    if compare is not None:
        labels = [re.sub(r"[^a-zA-Z0-9 _.-]", "", label).strip()[:14] or fallback
                  for label, fallback in zip((name, compare_name), "AB")]
        info.update(comparison="trackers", filters=[name, compare_name],
                    scenario=" vs ".join(labels))
    if attribution:
        info["attribution"] = attribution
    if origin is not None:
        info["origin"] = origin
    if truths is None:
        gospa = None
    if gospa is not None:
        info["gospa"] = {"cutoff_m": gospa[0], "order": gospa[1], "alpha": 2}
    frames = _frames(tracker, truths, compare, truth_gate, coast=coast, label=label, metadata=info, gospa=gospa)
    loop = asyncio.get_running_loop()
    stopping = asyncio.Event()
    try:
        server = await frame_server(feed, metadata=info, port=port, allow_origins=allow_origins)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) == 10048:
            raise OSError(f"Monitor port {port} is already in use. Choose another port.") from exc
        raise
    async with server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        if compare is not None:
            url += "/compare"
        if handle is None:
            print(f"Streaming {name} at {url}", flush=True)
        else:
            handle._started(url, loop, stopping)
        deadline = loop.time()
        tick = 0
        while not stopping.is_set():
            deadline = max(deadline, loop.time() - 1 / rate_hz) + 1 / rate_hz
            result = await asyncio.to_thread(next, frames, None)
            if result is None:
                return
            packet, active, total = result
            info.update(tick=tick, active_tracks=active, total_tracks_created=total,
                        lag_ms=round(max(0, loop.time() - deadline) * 1000, 2))
            single = packet if compare is None else packet[8:8 + struct.unpack_from("<I", packet, 4)[0]]
            feed.publish(single, packet)
            tick += 1
            delay = deadline - loop.time()
            if delay > 0:
                try:
                    await asyncio.wait_for(stopping.wait(), delay)
                except TimeoutError:
                    pass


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
        raise ValueError("origin must be (lat, lon) or (lat, lon, name) with lat in [-90, 90] and lon in [-180, 180]") from None
    return {"lat": lat, "lon": lon, **({"name": name} if name else {})}


def monitor(tracker, *, truths=None, port=8765, rate_hz=20, name="tracker", allow_origins=(),
            block=True, compare=None, compare_name="B", truth_gate: float = 200.0,
            coast=True, label=None, attribution=None, scene_metrics=True,
            gospa_cutoff: float | None = None, gospa_order: float = 1.0, origin=None):
    """Broadcast one scan per tick on loopback until the tracker ends.

    By default this blocks. In Jupyter, pass block=False for a MonitorHandle
    with url, viewer_url, running, stop() and wait().

    Supply datetime-stamped Gaussian updates with a single predicted measurement
    and fixed measurement dimension. Updates after the previous scan through
    this scan are drawn at their own update time. With coast=True a Gaussian
    prediction at the scan stamp preserves ANIS.
    label(track) overrides metadata labels. attribution credits the source.
    origin=(lat, lon) or (lat, lon, name) places the scene's ENU origin on Earth. It is
    sent as metadata and the viewer draws a lat/lon graticule and a marker there.
    States are interleaved ENU position/velocity pairs (2D adds zero z/vz with unit variances).
    By default both endpoints receive the same stream. With compare set,
    /compare sends both trackers. Each receives the same scan via update_tracker
    from the first detector. The second detector is ignored.
    truths accepts the detector's GroundTruthReader, an iterable of paths,
    or a function returning paths for a timestamp. truth_gate sets the maximum
    association distance in metres for both trackers (default 200).
    Each tracker may encode up to 1,024 rows per scan.
    With truths and scene_metrics=True each scan also carries GOSPA (alpha 2,
    cut-off gospa_cutoff metres, default truth_gate, and order gospa_order),
    missed truths, false tracks and ID switches in an SM01 trailer.
    """
    if not isfinite(truth_gate) or truth_gate <= 0:
        raise ValueError("truth_gate must be positive and finite")
    if not isfinite(rate_hz) or rate_hz <= 0:
        raise ValueError("rate_hz must be positive and finite")
    cutoff = truth_gate if gospa_cutoff is None else gospa_cutoff
    if not isfinite(cutoff) or cutoff <= 0:
        raise ValueError("gospa_cutoff must be positive and finite")
    if scene_metrics and cutoff > MAX_GOSPA_CUTOFF:
        raise ValueError(f"gospa_cutoff must be at most {MAX_GOSPA_CUTOFF:g} so the trailer fits in float32")
    if not isfinite(gospa_order) or gospa_order < 1:
        raise ValueError("gospa_order must be finite and at least 1")
    gospa = (float(cutoff), float(gospa_order)) if scene_metrics else None
    origin = _origin(origin)
    if compare is not None:
        _validate_pair(tracker, compare)
    args = tracker, truths, port, rate_hz, name, allow_origins, compare, compare_name, truth_gate, coast, label, attribution, gospa, origin
    if not block:
        return MonitorHandle(*args)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError("An event loop is already running. Use monitor(..., block=False).")
    asyncio.run(_run(*args))
