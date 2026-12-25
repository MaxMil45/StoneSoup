"""Stone Soup Gaussian state stream in local ENU metres."""

import argparse
import asyncio
import hashlib
import os
import secrets
import struct
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from itertools import count
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from time import monotonic

import numpy as np
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.measurement.nonlinear import CartesianToElevationBearingRange
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import ExtendedKalmanPredictor, UnscentedKalmanPredictor
from stonesoup.types.detection import Detection
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.state import GaussianState, State
from stonesoup.updater.kalman import ExtendedKalmanUpdater, UnscentedKalmanUpdater

from .stream import HEADER, ROW, SharedFeed, StoneSoupWebGPUStream, radar_residual, serve_frames

TICKS = 800
CACHE_DIR = Path.home() / ".stonesoup-webgpu"


class _DemoMotion(CombinedLinearGaussianTransitionModel):
    # Fixed model parameters. Only births (zero) and normal steps differ.
    def matrix(self, time_interval, **kwargs):
        return self._matrix(time_interval)

    @lru_cache(maxsize=8)
    def _matrix(self, interval):
        return super().matrix(time_interval=interval)

    def covar(self, time_interval, **kwargs):
        return self._covar(time_interval)

    @lru_cache(maxsize=8)
    def _covar(self, interval):
        return super().covar(time_interval=interval)


def _usable(state, score):
    """False once a filter has broken down: a value the wire can't hold, or an impossible covariance or NIS."""
    with np.errstate(over="ignore"):
        mean = np.asarray(state.state_vector, dtype=float).astype(np.float32)
        covar = np.asarray(state.covar, dtype=float).astype(np.float32)
    if not (np.isfinite(mean).all() and np.isfinite(covar).all() and np.isfinite(score) and score >= 0):
        return False
    try:
        np.linalg.cholesky(np.asarray(state.covar, dtype=float))
    except np.linalg.LinAlgError:
        return False
    return True


def simulation(stream, seed=42, turn=True, compare=False, scenario="linear", tracks=25, ids=None, live=False):
    radar = scenario == "radar"
    if not radar and scenario != "linear":
        raise ValueError("Unknown scenario")
    rng = np.random.default_rng(seed)
    motion = _DemoMotion([ConstantVelocity(q) for q in (15.0, 9.0, 2.0)])
    sensor = LinearGaussian(6, [0, 2, 4], np.diag([380.0, 320.0, 210.0]) ** 2)
    if radar:
        sensor = CartesianToElevationBearingRange(
            ndim_state=6,
            mapping=(0, 2, 4),
            translation_offset=np.array([[2200.0], [400.0], [0.0]]),
            noise_covar=np.diag([0.10, 0.15, 8.0]) ** 2,
        )
        step = timedelta(seconds=0.05)
        process = np.linalg.cholesky(motion.covar(time_interval=step))
    predict = ExtendedKalmanPredictor(motion)
    update = ExtendedKalmanUpdater(sensor)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    truth, states = {}, {}
    initial = np.diag([105.0, 12.0, 95.0, 12.0, 65.0, 5.0]) ** 2
    if radar:
        # Cold start from a coarse cue: the prior spread is wide enough that the
        # range-bearing linearisation matters during convergence.
        initial = np.diag([400.0, 30.0, 400.0, 30.0, 150.0, 10.0]) ** 2
    ids = range(1, tracks + 1) if ids is None else ids
    streams = {k: rng if tracks == 25 else np.random.default_rng([seed, k]) for k in ids}
    side = int(np.ceil(np.sqrt(tracks)))
    for k in () if live else ids:
        rng = streams[k]
        x, y = divmod((k + 11) % 25, 5)
        p = np.array([(x - 2) * 815.0, (y - 2) * 815.0, rng.uniform(230, 880)])
        if tracks != 25:
            grid = np.array(divmod(k - 1, side))
            p[:2] = (grid - (side - 1) / 2) * (3400 / max(1, side - 1))
        v = rng.uniform([-17, -17, -2], [17, 17, 2])
        if k == 1:
            p, v = np.array([-1800.0, 0.0, 640.0]), np.array([120.0, 0.0, 0.0])
        truth[k] = np.column_stack((p, v)).ravel()
        mean = truth[k].copy()
        if radar:
            mean += rng.multivariate_normal(np.zeros(6), initial)
        states[k] = GaussianState(mean, initial, timestamp=start)
    if compare:
        ukf = StoneSoupWebGPUStream(window=stream.window)
        sigma_states = states.copy()
        # With 6 states Stone Soup's default sigma points give the centre one a covariance weight of -4.25.
        # For a target close to the radar the updated covariance can then have a negative variance, and the
        # filter overflows within a few steps. No weight is negative with these values, which rules that out.
        # No track of the 25-track loop fails this way, and its packets are pinned, so it keeps the defaults.
        weights = {} if tracks == 25 and not live else {"alpha": 1.0, "kappa": 0.0}
        sigma_predict = UnscentedKalmanPredictor(motion, **weights)
        sigma_update = UnscentedKalmanUpdater(sensor, **weights)
    noise_std = np.sqrt(sensor.covar().diagonal()).reshape(3, 1) if radar else np.array([380.0, 320.0, 210.0])
    births: dict[int, int] = {}
    turns: dict[int, int] = {}
    serial = count(1)

    def retire(k):
        for table in (truth, states, streams, births, turns, *([sigma_states] if compare else [])):
            table.pop(k, None)

    for tick in count() if live else range(TICKS):
        t = tick / 20
        stamp = start + timedelta(seconds=t)
        scores: dict[int, float] = {}
        sigma_scores: dict[int, float] = {}

        filters = [(predict, update, states, scores)]
        if compare:
            filters.append((sigma_predict, sigma_update, sigma_states, sigma_scores))

        # Measure and filter one track. The loop interleaves this with each
        # track's truth step so its RNG draw order matches the original demo.
        def observe(k, a, stamp=stamp, filters=filters):
            rng = streams[k]
            if radar:
                noise = rng.normal(size=(3, 1)) * noise_std
                z = sensor.function(State(a), noise=noise)
            else:
                z = a[::2] + rng.normal(size=3) * noise_std
            obs = Detection(z, timestamp=stamp, measurement_model=sensor)
            for predictor, updater, estimates, nis in filters:
                prior = predictor.predict(estimates[k], timestamp=stamp)
                expected = updater.predict_measurement(prior)
                residual = (
                    radar_residual(obs.state_vector, expected.state_vector)
                    if radar
                    else z - np.asarray(expected.state_vector).ravel()
                )
                nis[k] = residual @ np.linalg.solve(expected.covar, residual)
                estimates[k] = updater.update(SingleHypothesis(prior, obs, expected))

        for k in list(truth):
            a = truth[k]
            rng = streams[k]
            if tick and radar:
                noise = process @ rng.standard_normal((6, 1))
                a[:] = motion.function(State(a), time_interval=step, noise=noise).ravel()
            elif tick:
                a[::2] += a[1::2] * 0.05
            if live:
                if max(abs(a[0]), abs(a[2])) > 2500 or tick - births[k] >= 1200:
                    retire(k)
                elif turns.get(k) == tick:
                    a[1], a[3] = -a[3], a[1]
            elif turn and k == 1 and tick == 300:
                a[1], a[3] = -50.0, 85.0
            if not live:
                observe(k, a)

        def spawn(tick=tick, stamp=stamp):
            k = next(serial)
            rng = streams[k] = np.random.default_rng([seed, k])
            edge = rng.choice([-2500.0, 2500.0])
            a = np.array(
                [
                    edge,
                    -np.sign(edge) * rng.uniform(90, 180),
                    rng.uniform(-2000, 2000),
                    rng.uniform(-55, 55),
                    rng.uniform(230, 880),
                    rng.uniform(-2, 2),
                ]
            )
            if rng.integers(2):
                a[:4] = a[[2, 3, 0, 1]]
            truth[k] = a
            births[k] = tick
            if turn and rng.random() < 0.2:
                turns[k] = tick + int(rng.integers(140, 401))
            mean = a.copy()
            if radar:
                mean += rng.multivariate_normal(np.zeros(6), initial)
            states[k] = GaussianState(mean, initial, timestamp=stamp)
            if compare:
                sigma_states[k] = states[k]

        if live:
            while len(truth) < tracks:
                spawn()
            # A filter that breaks down ends its track, as leaving the square does, and a new track takes its
            # place in the same frame. The new one is observed in turn, because the list grows.
            queue = list(truth)
            for k in queue:
                try:
                    observe(k, truth[k])
                    broken = [
                        name
                        for name, (_, _, estimates, nis) in zip(("EKF", "UKF"), filters)
                        if not _usable(estimates[k], nis[k])
                    ]
                except np.linalg.LinAlgError:
                    broken = ["filter"]
                if not broken:
                    continue
                if len(queue) >= 2 * tracks:
                    raise RuntimeError(f"The {scenario} filters keep breaking down at {t:g} s with seed {seed}")
                retire(k)
                for _, _, _, nis in filters:
                    nis.pop(k, None)
                spawn()
                queue.append(next(reversed(truth)))
                print(
                    f"Restarted T-{k:02} as T-{queue[-1]:02} at {t:g} s: its {' and '.join(broken)} broke down. "
                    f"To reproduce: --live --scenario {scenario} --tracks {tracks} --seed {seed}",
                    flush=True,
                )
        packet = stream.plot_tracks(states, scores, t)
        if compare:
            packet += ukf.plot_tracks(sigma_states, sigma_scores, t, filter_type=2)
            packet += np.asarray(list(truth.values()), dtype="<f4").tobytes()
        yield packet


def compute_chunk(scenario, tracks, ids):
    source = simulation(StoneSoupWebGPUStream(), compare=True, scenario=scenario, tracks=tracks, ids=ids)
    return ids, list(source)


def scaled_loop(scenario, tracks, status):
    """Assemble disjoint track ranges directly into the final packet slots."""
    started = monotonic()
    folder = CACHE_DIR
    folder.mkdir(exist_ok=True)
    # Key on this file's contents so editing the simulation invalidates old caches.
    source = hashlib.sha256(
        Path(__file__).read_bytes() + Path(__file__).with_name("stream.py").read_bytes()
    ).hexdigest()[:12]
    path = folder / f"{scenario}-{tracks}-42-{source}.bin"
    size = HEADER.size + ROW.size * tracks
    stride = 2 * size + 24 * tracks
    if path.exists() and path.stat().st_size == stride * TICKS + 32:
        with path.open("rb") as file:
            cached = file.read(stride * TICKS)
            if hashlib.sha256(cached).digest() == file.read():
                print(f"Loaded {path}", flush=True)
                return cached

    data = bytearray(stride * TICKS)
    for tick in range(TICKS):
        for offset in (0, size):
            HEADER.pack_into(data, tick * stride + offset, b"SS01", tick, tracks, tick / 20)
    workers = min(12, os.cpu_count() or 1, tracks)
    width = min(16, max(1, tracks // (workers * 2)))
    print(f"Computing {tracks} tracks with {workers} processes", flush=True)
    with ProcessPoolExecutor(workers) as pool:
        jobs = [
            pool.submit(compute_chunk, scenario, tracks, range(i, min(i + width, tracks + 1)))
            for i in range(1, tracks + 1, width)
        ]
        for job in as_completed(jobs):
            jobs.remove(job)
            ids, packets = job.result()
            chunk = HEADER.size + ROW.size * len(ids)
            for tick, packet in enumerate(packets):
                base = tick * stride
                for src, dest in ((0, 0), (chunk, size)):
                    start = base + dest + HEADER.size + (ids.start - 1) * ROW.size
                    data[start : start + chunk - HEADER.size] = packet[src + HEADER.size : src + chunk]
                start = base + 2 * size + (ids.start - 1) * 24
                data[start : start + 24 * len(ids)] = packet[2 * chunk :]
            status["completed_tracks"] += len(ids)
            print(f"{status['completed_tracks']}/{tracks} tracks ({monotonic() - started:.1f}s)", flush=True)
    with NamedTemporaryFile(dir=folder, delete=False) as tmp:
        tmp.write(data)
        tmp.write(hashlib.sha256(data).digest())
    os.replace(tmp.name, path)
    return data


class DemoCache:
    """Populate both endpoint payloads lazily, off the socket event loop."""

    def __init__(self, scenario="linear"):
        self.source = simulation(StoneSoupWebGPUStream(), compare=True, scenario=scenario)
        self.packets = []
        self.lock = Lock()

    def populate(self, tick):
        # Lock per tick so the startup warm-up and client requests interleave;
        # concurrent first-time requests still share a single generator advance.
        while len(self.packets) <= tick:
            with self.lock:
                if len(self.packets) <= tick:
                    paired = next(self.source)
                    count = HEADER.unpack_from(paired)[2]
                    self.packets.append((paired[: HEADER.size + count * ROW.size], paired))

    async def get(self, tick, compare):
        if tick >= len(self.packets):
            await asyncio.to_thread(self.populate, tick)
        return self.packets[tick][compare]


def metadata(scenario):
    model: dict[str, object] = {
        "description": "LinearGaussian Cartesian ENU position",
        "noise_std_m": [380, 320, 210],
    }
    if scenario == "radar":
        model = {
            "description": "CartesianToElevationBearingRange",
            "sensor_enu_m": [2200, 400, 0],
            "noise_std": {"elevation_rad": 0.10, "bearing_rad": 0.15, "range_m": 8},
        }
    return {
        "mode": "loop",
        "format_version": 1,
        "scenario": scenario,
        "seed": 42,
        "rate_hz": 20,
        "tick_count": TICKS,
        "loop_seconds": TICKS / 20,
        "track_count": 25,
        "measurement_model": model,
        "initial_std": [400, 30, 400, 30, 150, 10] if scenario == "radar" else [105, 12, 95, 12, 65, 5],
        "filters": ["EKF", "UKF"],
        "producer": {"name": "stonesoup-webgpu", "version": "1"},
    }


class LiveFeed(SharedFeed):
    def __init__(self, scenario, tracks, seed):
        self.info = metadata(scenario)
        del self.info["tick_count"], self.info["loop_seconds"]
        self.info.update(
            mode="live", seed=seed, track_count=tracks, tick=None, active_tracks=0, total_tracks_created=0, lag_ms=0
        )
        self.source = simulation(
            StoneSoupWebGPUStream(), scenario=scenario, tracks=tracks, seed=seed, compare=True, live=True
        )
        super().__init__()

    async def run(self):
        tracks = self.info["track_count"]
        size = HEADER.size + tracks * ROW.size
        start = monotonic()
        for tick in count():
            deadline = start + (tick + 1) / 20
            paired = await asyncio.to_thread(next, self.source)
            delay = deadline - monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            # Survivors retain insertion order and new IDs append monotonically.
            newest = struct.unpack_from("<I", paired, size - ROW.size)[0]
            self.info.update(
                tick=tick,
                active_tracks=tracks,
                total_tracks_created=newest,
                lag_ms=round(max(0, monotonic() - deadline) * 1000, 2),
            )
            self.publish(paired[:size], paired)


async def main(args):
    if args.live:
        seed = secrets.randbits(32) if args.seed is None else args.seed
        feed = LiveFeed(args.scenario, args.tracks, seed)
        print(f"Live {args.scenario}, seed {seed}", flush=True)
        await asyncio.gather(feed.run(), serve_frames(feed, metadata=feed.info, allow_origins=args.allow_origin))
        return
    info = metadata(args.scenario)
    info["track_count"] = args.tracks
    demo = DemoCache(args.scenario)
    packets = []
    ready = asyncio.Event()

    async def prepare():
        if args.tracks == 25:
            await asyncio.to_thread(demo.populate, TICKS - 1)
            return
        data = memoryview(await asyncio.to_thread(scaled_loop, args.scenario, args.tracks, info))
        size = HEADER.size + ROW.size * args.tracks
        stride = 2 * size + 24 * args.tracks
        for offset in range(0, len(data), stride):
            packets.append((data[offset : offset + size], data[offset : offset + stride]))
        info.update(status="ready", completed_tracks=args.tracks)
        ready.set()

    if args.tracks != 25:
        info.update(status="computing", completed_tracks=0)

    async def replay(compare):
        while True:
            for tick in range(TICKS):
                yield packets[tick][compare] if packets else await demo.get(tick, compare)

    async def factory(compare):
        # Start the pacing clock only once the entire parallel loop is available.
        if args.tracks != 25:
            await ready.wait()
        return replay(compare)

    await asyncio.gather(
        serve_frames(factory, metadata=info, allow_origins=args.allow_origin),
        prepare(),
    )


def cli():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", choices=("linear", "radar"), default="linear")
    parser.add_argument("--allow-origin", action="append", default=[], metavar="ORIGIN")
    parser.add_argument("--tracks", type=int)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--seed", type=int)
    args = parser.parse_args()
    if args.tracks is None:
        # Live radar costs ~2 ms per track per tick for both filters, so 20 tracks
        # keeps 20 Hz on a typical machine; everything else keeps 25.
        args.tracks = 20 if args.live and args.scenario == "radar" else 25
    if args.seed is not None and (not args.live or not 0 <= args.seed < 2**32):
        parser.error("--seed requires --live and an unsigned 32-bit integer")
    if args.live:
        limit = 32 if args.scenario == "linear" else 20
        if args.tracks > max(limit, 25):
            parser.error(f"Live {args.scenario} supports at most {max(limit, 25)} tracks")
        if args.tracks > limit:
            print(
                f"Warning: above {limit} radar tracks may lag behind 20 Hz. Check /metadata lag_ms or lower --tracks.",
                flush=True,
            )
    if not 1 <= args.tracks <= 1024:
        parser.error("--tracks must be between 1 and 1024")
    asyncio.run(main(args))
