"""Adapt a single Stone Soup tracker to a shared SS01 feed."""
import asyncio
from math import isfinite

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.spatial.distance import cdist
from stonesoup.reader.base import GroundTruthReader
from stonesoup.types.state import GaussianState
from stonesoup.types.update import GaussianStateUpdate

from .stream import HEADER, SharedFeed, StoneSoupWebGPUStream, frame_server, radar_residual


def _truth_rows(source, stamp, states, links):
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
        vectors[path.id] = np.pad(v, (0, 6 - v.size))

    rows = np.full((len(states), 6), np.nan, dtype="<f4")
    keys, ids = list(states), list(vectors)
    previous = links.copy()
    links.clear()
    if not keys or not ids:
        return rows.tobytes()
    estimates = [np.asarray(s.state_vector).ravel()[::2] for s in states.values()]
    distances = cdist(estimates, np.stack(list(vectors.values()))[:, ::2])
    gate = 200.0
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

    # One forbidden edge costs more than all feasible edges combined.
    cost = distances[free]
    cost[cost > gate] = gate * (len(free) + 1)
    for r, j in zip(*linear_sum_assignment(cost)):
        if cost[r, j] <= gate:
            i = free[r]
            links[keys[i]] = ids[j]
            rows[i] = vectors[ids[j]]
    return rows.tobytes()


def _frames(tracker, truths=None):
    links = {}
    if truths is not None and not callable(truths) and not isinstance(truths, GroundTruthReader):
        if iter(truths) is truths:
            truths = tuple(truths)
    ids = {}
    stream = None
    start = None
    for tick, (stamp, tracks) in enumerate(tracker):
        if start is None:
            start = stamp
        states, scores = {}, {}
        for track in tracks:
            state = track.state
            if not isinstance(state, GaussianStateUpdate) or state.timestamp != stamp:
                continue
            hypothesis = state.hypothesis
            prediction = getattr(hypothesis, "measurement_prediction", None)
            if prediction is None or not hypothesis:
                continue
            measurement = hypothesis.measurement
            delta = radar_residual(measurement.state_vector, prediction.state_vector)
            dof = getattr(measurement.measurement_model, "ndim_meas", delta.size)
            if dof != delta.size or not 1 <= dof <= 65535:
                raise ValueError("Measurement dimension must match the innovation and fit uint16")
            if stream is None:
                stream = StoneSoupWebGPUStream(dof=dof)
                stream.seq = tick
            elif dof != stream.dof:
                raise ValueError("monitor requires a fixed measurement dimension across all tracks")
            score = float(delta @ np.linalg.solve(prediction.covar, delta))
            if not isfinite(score) or not 0 <= score <= np.finfo(np.float32).max:
                raise ValueError(f"Invalid NIS for track {track.id}")
            if state.ndim == 4:
                # The viewer requires a positive definite position covariance.
                covar = np.pad(state.covar, ((0, 2), (0, 2)))
                covar[4:, 4:] = np.eye(2)
                state = GaussianState(np.pad(state.state_vector, ((0, 2), (0, 0))), covar)
            elif state.ndim != 6:
                raise ValueError("Expected [x, vx, y, vy] or [x, vx, y, vy, z, vz]")
            key = ids.setdefault(str(track.id), len(ids) + 1)
            states[key], scores[key] = state, score
        seconds = (stamp - start).total_seconds()
        if stream is None:
            # Initial empty scans have no measurement dimension yet.
            packet = HEADER.pack(b"SS01", tick, 0, seconds)
        else:
            packet = stream.plot_tracks(states, scores, seconds)
        if truths is not None:
            packet += _truth_rows(truths, stamp, states, links)
        yield packet, len(states), len(ids)


async def _run(tracker, truths, port, rate_hz, name, allow_origins):
    info = {"format_version": 1, "mode": "live", "scenario": name,
            "rate_hz": rate_hz, "filters": [name], "producer": {"name": name}}
    feed = SharedFeed()
    frames = _frames(tracker, truths)
    loop = asyncio.get_running_loop()
    async with frame_server(feed, metadata=info, port=port, allow_origins=allow_origins):
        print(f"Streaming {name} at ws://127.0.0.1:{port}", flush=True)
        deadline = loop.time()
        tick = 0
        while True:
            deadline = max(deadline, loop.time() - 1 / rate_hz) + 1 / rate_hz
            result = await asyncio.to_thread(next, frames, None)
            if result is None:
                return
            packet, active, total = result
            info.update(tick=tick, active_tracks=active, total_tracks_created=total,
                        lag_ms=round(max(0, loop.time() - deadline) * 1000, 2))
            feed.publish(packet, packet)
            tick += 1
            await asyncio.sleep(max(0, deadline - loop.time()))


def monitor(tracker, *, truths=None, port=8765, rate_hz=20, name="tracker", allow_origins=()):
    """Block until tracker ends, broadcasting one scan per tick on loopback.

    Supply datetime-stamped Gaussian updates with a single predicted measurement
    and fixed measurement dimension. Missing updates reset that track's ANIS.
    States are interleaved ENU position/velocity pairs (2D adds zero z/vz with unit variances).
    Both / and /compare receive the same single-filter stream.
    truths accepts the detector's GroundTruthReader, an iterable of paths,
    or a function returning paths for a timestamp. Matches use a 200 m gate.
    """
    if not isfinite(rate_hz) or rate_hz <= 0:
        raise ValueError("rate_hz must be positive and finite")
    asyncio.run(_run(tracker, truths, port, rate_hz, name, allow_origins))
