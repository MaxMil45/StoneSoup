"""A seeded constant-velocity filter with optional recording and live display."""

import argparse
import asyncio
import struct
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import KalmanPredictor
from stonesoup.types.detection import Detection
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.state import GaussianState
from stonesoup.updater.kalman import KalmanUpdater


def track():
    rng = np.random.default_rng(42)
    model = CombinedLinearGaussianTransitionModel([ConstantVelocity(0.05) for _ in range(3)])
    sensor = LinearGaussian(6, (0, 2, 4), np.eye(3) * 4)
    predictor, updater = KalmanPredictor(model), KalmanUpdater(sensor)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    state = GaussianState([0, 3, 0, 2, 0, 0], np.eye(6), timestamp=start)
    for tick in range(100):
        seconds = (tick + 1) / 20
        stamp = start + timedelta(seconds=seconds)
        z = np.array([3 * seconds, 2 * seconds, 0]) + rng.normal(0, 2, 3)
        obs = Detection(z, timestamp=stamp, measurement_model=sensor)
        prior = predictor.predict(state, timestamp=stamp)
        expected = updater.predict_measurement(prior)
        error = np.asarray(obs.state_vector - expected.state_vector).ravel()
        nis = float(error @ np.linalg.solve(expected.covar, error))
        state = updater.update(SingleHypothesis(prior, obs, expected))
        yield seconds, state, nis


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--record", type=Path)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    rows = list(track())
    print(f"Mean NIS {np.mean([x[2] for x in rows]):.6f}")
    if args.record or args.live:
        from stonesoup_webgpu import StoneSoupWebGPUStream, serve_frames

        stream = StoneSoupWebGPUStream()
        packets = [stream.plot_tracks({1: s}, {1: n}, t) for t, s, n in rows]
        if args.record:
            args.record.write_bytes(b"SSR1" + b"".join(struct.pack("<I", len(p)) + p for p in packets))
        if args.live:
            try:
                asyncio.run(
                    serve_frames(
                        lambda compare: iter(packets),
                        metadata={"scenario": "Seeded KF", "rate_hz": 20, "format_version": 1},
                    )
                )
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
