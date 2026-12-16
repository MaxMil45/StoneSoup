"""Stone Soup Gaussian state stream in local ENU metres."""
import argparse
import asyncio
import json
import re
import struct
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


def simulation(stream, seed=42, turn=True, compare=False, scenario="linear"):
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
    for k in range(1, 26):
        x, y = divmod((k+11) % 25, 5)
        p = np.array([(x-2)*815., (y-2)*815., rng.uniform(230, 880)])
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
    for tick in range(TICKS):
        t = tick/20
        stamp = start + timedelta(seconds=t)
        scores, sigma_scores = {}, {}
        for k, a in truth.items():
            if tick and radar:
                noise = process @ rng.standard_normal((6, 1))
                a[:] = motion.function(State(a), time_interval=step, noise=noise).ravel()
            elif tick:
                a[::2] += a[1::2]*.05
            if turn and k == 1 and tick == 300:
                a[1], a[3] = -50., 85.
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
        packet = stream.plot_tracks(states, scores, t)
        if compare:
            packet += ukf.plot_tracks(sigma_states, sigma_scores, t, filter_type=2)
            packet += np.asarray(list(truth.values()), dtype="<f4").tobytes()
        yield packet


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


demo = DemoCache()


async def client(socket):
    compare = socket.request.path == "/compare"

    async def replay():
        while True:
            for tick in range(TICKS):
                yield await demo.get(tick, compare)

    try:
        await StoneSoupWebGPUStream().run(socket, replay())
    except ConnectionClosed:
        pass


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
        "format_version": 1, "scenario": scenario, "seed": 42,
        "rate_hz": 20, "tick_count": TICKS, "loop_seconds": TICKS / 20,
        "track_count": 25, "measurement_model": model,
        "initial_std": [400, 30, 400, 30, 150, 10] if scenario == "radar" else [105, 12, 95, 12, 65, 5], "filters": ["EKF", "UKF"],
        "producer": {"name": "stonesoup-webgpu", "version": "1"},
    }


async def main(args):
    body = json.dumps(metadata(args.scenario))

    # One origin check for every handshake and HTTP request, independent of the
    # websockets release. Requests without Origin come from non-browser clients.
    def process_request(connection, request):
        origins = request.headers.get_all("Origin")
        origin = origins[0] if origins else None
        if len(origins) > 1 or (
            origin is not None
            and not LOOPBACK.fullmatch(origin)
            and origin not in args.allow_origin
        ):
            return connection.respond(403, "Forbidden\n")
        if request.path == "/metadata":
            response = connection.respond(200, body)
            del response.headers["Content-Type"]
            response.headers["Content-Type"] = "application/json"
            response.headers["Vary"] = "Origin"
            if origin:
                response.headers["Access-Control-Allow-Origin"] = origin
            return response
        return None

    # Start computing the loop immediately so playback has a head start.
    warmup = asyncio.create_task(asyncio.to_thread(demo.populate, TICKS - 1))
    async with serve(client, "127.0.0.1", 8765, compression=None,
                     process_request=process_request) as server:
        print("Streaming ws://127.0.0.1:8765", flush=True)
        await server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", choices=("linear", "radar"), default="linear")
    parser.add_argument("--allow-origin", action="append", default=[], metavar="ORIGIN")
    args = parser.parse_args()
    demo = DemoCache(args.scenario)
    asyncio.run(main(args))
