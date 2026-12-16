"""Stone Soup Gaussian state stream in local ENU metres."""
import argparse
import asyncio
import hashlib
import json
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
import re
import struct
import secrets
from itertools import count
from threading import Lock
from collections import deque
from datetime import datetime, timedelta, timezone

import numpy as np
from scipy.stats import chi2
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.measurement.nonlinear import CartesianToElevationBearingRange
from stonesoup.predictor.kalman import ExtendedKalmanPredictor, UnscentedKalmanPredictor
from stonesoup.updater.kalman import ExtendedKalmanUpdater, UnscentedKalmanUpdater
from stonesoup.types.state import GaussianState, State
from stonesoup.types.detection import Detection
from stonesoup.types.hypothesis import SingleHypothesis

HEADER = struct.Struct("<4sIIf")
ROW = struct.Struct("<IBBH30f")
UPPER = np.triu_indices(6)
TICKS = 800


def unpack_frame(buf):
    magic, seq, count, seconds = HEADER.unpack_from(buf)
    if magic != b"SS01" or len(buf) != HEADER.size + count * ROW.size:
        raise ValueError("Invalid SS01 frame")
    return seq, seconds, list(ROW.iter_unpack(buf[HEADER.size:]))


class StoneSoupWebGPUStream:
    """Call plot_tracks with {id: GaussianState or Track} and fresh NIS scores."""

    def __init__(self, window=10, dof=3):
        self.window = window
        self.dof = dof
        self.bounds = [0.] + [chi2.ppf(.95, n*dof)/n for n in range(1, window+1)]
        self.history = {}
        self.seq = 0

    def plot_tracks(self, tracks, nis, seconds, filter_type=1):
        for key in tracks:
            if key not in nis:
                raise ValueError(f"Missing NIS for track {key}")
        for key in self.history.keys() - tracks.keys():
            del self.history[key]
        buf = bytearray(HEADER.size + ROW.size * len(tracks))
        HEADER.pack_into(buf, 0, b"SS01", self.seq, len(tracks), seconds)
        for i, (key, state) in enumerate(tracks.items()):
            scores = self.history.setdefault(key, deque(maxlen=self.window))
            scores.append(float(nis[key]))
            avg = sum(scores)/len(scores)
            limit = self.bounds[len(scores)]
            ROW.pack_into(buf, HEADER.size+i*ROW.size, key, filter_type,
                          int(avg > limit), self.dof, *np.asarray(state.state_vector).reshape(6),
                          *np.asarray(state.covar)[UPPER], scores[-1], avg, limit)
        self.seq += 1
        return bytes(buf)

    async def run(self, socket, frames, hz=20):
        loop = asyncio.get_running_loop()
        deadline = loop.time()
        async def packets():
            if hasattr(frames, "__aiter__"):
                async for frame in frames:
                    yield frame
            else:
                for frame in frames:
                    yield frame

        async for frame in packets():
            await asyncio.sleep(max(0, deadline-loop.time()))
            await socket.send(frame)
            deadline += 1/hz


def radar_residual(observed, predicted):
    # Preserve Stone Soup Bearing and Elevation arithmetic until after subtraction.
    return np.asarray(observed - predicted, dtype=float).ravel()


def simulation(stream, seed=42, turn=True, compare=False, scenario="linear",
               tracks=25, ids=None, live=False):
    radar = scenario == "radar"
    if not radar and scenario != "linear":
        raise ValueError("Unknown scenario")
    rng = np.random.default_rng(seed)
    motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(q) for q in (15., 9., 2.)])
    sensor = LinearGaussian(6, [0, 2, 4], np.diag([380., 320., 210.])**2)
    if radar:
        sensor = CartesianToElevationBearingRange(
            ndim_state=6, mapping=(0, 2, 4),
            translation_offset=np.array([[2200.], [400.], [0.]]),
            noise_covar=np.diag([.10, .15, 8.])**2)
        step = timedelta(seconds=.05)
        process = np.linalg.cholesky(motion.covar(time_interval=step))
    predict = ExtendedKalmanPredictor(motion)
    update = ExtendedKalmanUpdater(sensor)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    truth, states = {}, {}
    initial = np.diag([105., 12., 95., 12., 65., 5.])**2
    if radar:
        # Cold start from a coarse cue: the prior spread is wide enough that the
        # range-bearing linearisation matters during convergence.
        initial = np.diag([400., 30., 400., 30., 150., 10.])**2
    ids = range(1, tracks + 1) if ids is None else ids
    streams = {k: rng if tracks == 25 else np.random.default_rng([seed, k]) for k in ids}
    side = int(np.ceil(np.sqrt(tracks)))
    for k in (() if live else ids):
        rng = streams[k]
        x, y = divmod((k+11) % 25, 5)
        p = np.array([(x-2)*815., (y-2)*815., rng.uniform(230, 880)])
        if tracks != 25:
            grid = np.array(divmod(k - 1, side))
            p[:2] = (grid - (side - 1)/2) * (3400/max(1, side - 1))
        v = rng.uniform([-17,-17,-2], [17,17,2])
        if k == 1:
            p, v = np.array([-1800., 0., 640.]), np.array([120., 0., 0.])
        truth[k] = np.column_stack((p, v)).ravel()
        mean = truth[k].copy()
        if radar:
            mean += rng.multivariate_normal(np.zeros(6), initial)
        states[k] = GaussianState(mean, initial, timestamp=start)
    if compare:
        ukf = StoneSoupWebGPUStream(window=stream.window)
        sigma_states = states.copy()
        sigma_predict = UnscentedKalmanPredictor(motion)
        sigma_update = UnscentedKalmanUpdater(sensor)
    births, turns = {}, {}
    serial = count(1)
    for tick in (count() if live else range(TICKS)):
        t = tick/20
        stamp = start + timedelta(seconds=t)
        scores, sigma_scores = {}, {}

        # Measure and filter one track. The loop interleaves this with each
        # track's truth step so its RNG draw order matches the original demo.
        def observe(k, a):
            rng = streams[k]
            if radar:
                noise = rng.normal(size=(3, 1)) * np.sqrt(sensor.covar().diagonal()).reshape(3, 1)
                z = sensor.function(State(a), noise=noise)
            else:
                z = a[::2] + rng.normal(size=3)*[380,320,210]
            obs = Detection(z, timestamp=stamp, measurement_model=sensor)
            filters = [(predict, update, states, scores)]
            if compare:
                filters.append((sigma_predict, sigma_update, sigma_states, sigma_scores))
            for predictor, updater, estimates, nis in filters:
                prior = predictor.predict(estimates[k], timestamp=stamp)
                expected = updater.predict_measurement(prior)
                residual = (radar_residual(obs.state_vector, expected.state_vector)
                            if radar else z - np.asarray(expected.state_vector).ravel())
                nis[k] = residual @ np.linalg.solve(expected.covar, residual)
                estimates[k] = updater.update(SingleHypothesis(prior, obs, expected))

        for k in list(truth):
            a = truth[k]
            rng = streams[k]
            if tick and radar:
                noise = process @ rng.standard_normal((6, 1))
                a[:] = motion.function(State(a), time_interval=step, noise=noise).ravel()
            elif tick:
                a[::2] += a[1::2]*.05
            if live:
                if max(abs(a[0]), abs(a[2])) > 2500 or tick - births[k] >= 1200:
                    for table in (truth, states, streams, births, turns):
                        table.pop(k, None)
                    if compare:
                        del sigma_states[k]
                elif turns.get(k) == tick:
                    a[1], a[3] = -a[3], a[1]
            elif turn and k == 1 and tick == 300:
                a[1], a[3] = -50., 85.
            if not live:
                observe(k, a)

        while live and len(truth) < tracks:
            k = next(serial)
            rng = streams[k] = np.random.default_rng([seed, k])
            edge = rng.choice([-2500., 2500.])
            a = np.array([edge, -np.sign(edge)*rng.uniform(90, 180),
                          rng.uniform(-2000, 2000), rng.uniform(-55, 55),
                          rng.uniform(230, 880), rng.uniform(-2, 2)])
            if rng.integers(2):
                a[:4] = a[[2, 3, 0, 1]]
            truth[k] = a
            births[k] = tick
            if turn and rng.random() < .2:
                turns[k] = tick + rng.integers(140, 401)
            mean = a.copy()
            if radar:
                mean += rng.multivariate_normal(np.zeros(6), initial)
            states[k] = GaussianState(mean, initial, timestamp=stamp)
            if compare:
                sigma_states[k] = states[k]

        if live:
            for k, a in truth.items():
                observe(k, a)
        packet = stream.plot_tracks(states, scores, t)
        if compare:
            packet += ukf.plot_tracks(sigma_states, sigma_scores, t, filter_type=2)
            packet += np.asarray(list(truth.values()), dtype="<f4").tobytes()
        yield packet


def compute_chunk(scenario, tracks, ids):
    source = simulation(StoneSoupWebGPUStream(), compare=True, scenario=scenario,
                        tracks=tracks, ids=ids)
    return ids, list(source)


def scaled_loop(scenario, tracks, status):
    """Assemble disjoint track ranges directly into the final packet slots."""
    started = monotonic()
    folder = Path(__file__).parent / ".cache"
    folder.mkdir(exist_ok=True)
    # Key on this file's contents so editing the simulation invalidates old caches.
    source = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:12]
    path = folder / f"{scenario}-{tracks}-42-{source}.bin"
    size = HEADER.size + ROW.size * tracks
    stride = 2 * size + 24 * tracks
    if path.exists() and path.stat().st_size == stride * TICKS + 32:
        with path.open("rb") as file:
            data = file.read(stride * TICKS)
            if hashlib.sha256(data).digest() == file.read():
                print(f"Loaded {path}", flush=True)
                return data

    data = bytearray(stride * TICKS)
    for tick in range(TICKS):
        for offset in (0, size):
            HEADER.pack_into(data, tick * stride + offset, b"SS01", tick, tracks, tick/20)
    workers = min(12, os.cpu_count() or 1, tracks)
    width = min(16, max(1, tracks // (workers * 2)))
    print(f"Computing {tracks} tracks with {workers} processes", flush=True)
    with ProcessPoolExecutor(workers) as pool:
        jobs = [pool.submit(compute_chunk, scenario, tracks,
                            range(i, min(i + width, tracks + 1)))
                for i in range(1, tracks + 1, width)]
        for job in as_completed(jobs):
            jobs.remove(job)
            ids, packets = job.result()
            chunk = HEADER.size + ROW.size * len(ids)
            for tick, packet in enumerate(packets):
                base = tick * stride
                for src, dest in ((0, 0), (chunk, size)):
                    start = base + dest + HEADER.size + (ids.start - 1) * ROW.size
                    data[start:start + chunk - HEADER.size] = packet[src + HEADER.size:src + chunk]
                start = base + 2 * size + (ids.start - 1) * 24
                data[start:start + 24 * len(ids)] = packet[2 * chunk:]
            status["completed_tracks"] += len(ids)
            print(f"{status['completed_tracks']}/{tracks} tracks ({monotonic()-started:.1f}s)", flush=True)
    with NamedTemporaryFile(dir=folder, delete=False) as file:
        file.write(data)
        file.write(hashlib.sha256(data).digest())
    os.replace(file.name, path)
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
                    self.packets.append((paired[:HEADER.size + count*ROW.size], paired))

    async def get(self, tick, compare):
        if tick >= len(self.packets):
            await asyncio.to_thread(self.populate, tick)
        return self.packets[tick][compare]


LOOPBACK = re.compile(r"https?://(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", re.I)


def metadata(scenario):
    model = {
        "description": "LinearGaussian Cartesian ENU position",
        "noise_std_m": [380, 320, 210],
    }
    if scenario == "radar":
        model = {
            "description": "CartesianToElevationBearingRange",
            "sensor_enu_m": [2200, 400, 0],
            "noise_std": {"elevation_rad": .10, "bearing_rad": .15, "range_m": 8},
        }
    return {
        "mode": "loop", "format_version": 1, "scenario": scenario, "seed": 42,
        "rate_hz": 20, "tick_count": TICKS, "loop_seconds": TICKS / 20,
        "track_count": 25, "measurement_model": model,
        "initial_std": [400, 30, 400, 30, 150, 10] if scenario == "radar" else [105, 12, 95, 12, 65, 5], "filters": ["EKF", "UKF"],
        "producer": {"name": "stonesoup-webgpu", "version": "1"},
    }


class LiveFeed:
    def __init__(self, scenario, tracks, seed):
        self.info = metadata(scenario)
        del self.info["tick_count"], self.info["loop_seconds"]
        self.info.update(mode="live", seed=seed, track_count=tracks, tick=None,
                         active_tracks=0, total_tracks_created=0, lag_ms=0)
        self.source = simulation(StoneSoupWebGPUStream(), scenario=scenario, tracks=tracks,
                                 seed=seed, compare=True, live=True)
        self.clients = {}
        self.latest = None

    async def send(self, socket, compare):
        queue = asyncio.Queue(maxsize=2)
        self.clients[queue] = compare
        try:
            if self.latest:
                await socket.send(self.latest[compare])
            while socket.close_code is None:
                try:
                    packet = await asyncio.wait_for(queue.get(), timeout=1)
                except TimeoutError:
                    continue
                await socket.send(packet)
        finally:
            del self.clients[queue]

    async def run(self):
        start = monotonic()
        for tick in count():
            deadline = start + (tick + 1)/20
            paired = await asyncio.to_thread(next, self.source)
            await asyncio.sleep(max(0, deadline - monotonic()))
            tracks = HEADER.unpack_from(paired)[2]
            size = HEADER.size + tracks * ROW.size
            # Survivors retain insertion order and new IDs append monotonically.
            newest = struct.unpack_from("<I", paired, size - ROW.size)[0]
            self.info.update(tick=tick, active_tracks=tracks, total_tracks_created=newest,
                             lag_ms=round(max(0, monotonic() - deadline)*1000, 2))
            self.latest = paired[:size], paired
            for queue, compare in self.clients.items():
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(self.latest[compare])


def frame_server(factory, *, metadata, host="127.0.0.1", port=8765, allow_origins=()):
    async def client(socket):
        try:
            compare = socket.request.path.partition("?")[0] == "/compare"
            if isinstance(factory, LiveFeed):
                return await factory.send(socket, compare)
            frames = factory(compare)
            if asyncio.iscoroutine(frames):
                frames = await frames
            await StoneSoupWebGPUStream().run(socket, frames)
        except ConnectionClosed:
            pass

    # One origin check for every handshake and HTTP request, independent of the
    # websockets release. Requests without Origin come from non-browser clients.
    def process_request(connection, request):
        origins = request.headers.get_all("Origin")
        origin = origins[0] if origins else None
        if len(origins) > 1 or (
            origin is not None
            and not LOOPBACK.fullmatch(origin)
            and origin not in allow_origins
        ):
            return connection.respond(403, "Forbidden\n")
        if request.path == "/metadata":
            response = connection.respond(200, json.dumps(metadata() if callable(metadata) else metadata))
            del response.headers["Content-Type"]
            response.headers["Content-Type"] = "application/json"
            response.headers["Vary"] = "Origin"
            if origin:
                response.headers["Access-Control-Allow-Origin"] = origin
            return response
        return None

    return serve(client, host, port, compression=None, process_request=process_request)


async def serve_frames(factory, *, metadata, host="127.0.0.1", port=8765, allow_origins=()):
    """Call factory(compare) for a fresh sync or async packet iterable per client."""
    async with frame_server(factory, metadata=metadata, host=host, port=port,
                            allow_origins=allow_origins) as server:
        print(f"Streaming ws://{host}:{port}", flush=True)
        await server.serve_forever()


async def main(args):
    if args.live:
        seed = secrets.randbits(32) if args.seed is None else args.seed
        feed = LiveFeed(args.scenario, args.tracks, seed)
        print(f"Live {args.scenario}, seed {seed}", flush=True)
        await asyncio.gather(feed.run(), serve_frames(
            feed, metadata=feed.info, allow_origins=args.allow_origin))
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
            packets.append((data[offset:offset + size], data[offset:offset + stride]))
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


if __name__ == "__main__":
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
            print(f"Warning: above {limit} radar tracks may lag behind 20 Hz. "
                  "Check /metadata lag_ms or lower --tracks.", flush=True)
    if not 1 <= args.tracks <= 1024:
        parser.error("--tracks must be between 1 and 1024")
    asyncio.run(main(args))
