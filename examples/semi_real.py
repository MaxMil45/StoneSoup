"""Semi-real worked examples on committed ship and aircraft paths, with no network access.

This script backs ``examples/notebook.ipynb`` and also runs by itself:

    python examples/semi_real.py

It uses only the data already committed in ``examples/data/``:

* ``examples/data/harbour_ais.csv`` — 1,529 real AIS reports from 193 ships in New York's Upper Bay
  (14:15 to 14:35 UTC on 2024-09-11). Data: NOAA / BOEM MarineCadastre AIS (public domain).
* ``examples/data/harbour_coast.json`` — simplified shoreline from US Census Bureau TIGER/Line water
  polygons (public domain).
* ``examples/data/approach_capture.json`` — 50 real adsb.lol polls around London Heathrow
  (13:11 UTC on 2026-12-19, ~4.6 min, two 20 s gaps). Data: adsb.lol (ODbL).

What is recorded and what is simulated:

* ``run_harbour()`` feeds the real AIS positions (binned to 30 s scans, using each ship's latest report
  in the bin at the scan time) through ordinary Stone Soup components. No truth is available.
* ``run_bearing_fault()`` and ``run_healthy()`` take the first four aircraft sorted by ``hex`` that appear
  in all 50 polls with altitude, correct each recorded position for its reported ``seen_pos`` age, and
  linearly interpolate onto the poll times. That recorded path stands in for ground truth and has errors
  of its own (ADS-B jitter, interpolation across turns and two 20 s gaps). A 2D bearing-and-range radar at
  Heathrow is *simulated* on top with stated Gaussian noise (1.0 deg bearing SD, 20 m range SD) and fixed
  seed ``SEED = 2027``.
* ``run_bearing_fault()`` adds one known fault written down before ``try_fix()`` runs: a +6.0 deg bearing
  offset starting at scan 14. ``run_healthy()`` adds no fault (0.0 deg).
"""

from __future__ import annotations

import math
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from stonesoup.dataassociator.neighbour import GNNWith2DAssignment
from stonesoup.deleter.time import UpdateTimeDeleter
from stonesoup.hypothesiser.distance import DistanceHypothesiser
from stonesoup.initiator.simple import MultiMeasurementInitiator
from stonesoup.measures import Mahalanobis
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.measurement.nonlinear import CartesianToBearingRange
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import ExtendedKalmanPredictor, KalmanPredictor
from stonesoup.tracker.simple import MultiTargetTracker
from stonesoup.types.angle import Bearing
from stonesoup.types.detection import Detection
from stonesoup.types.groundtruth import GroundTruthPath, GroundTruthState
from stonesoup.types.state import GaussianState
from stonesoup.updater.kalman import ExtendedKalmanUpdater, KalmanUpdater

EXAMPLES = Path(__file__).resolve().parent
if str(EXAMPLES) not in sys.path:
    sys.path.insert(0, str(EXAMPLES))

import approach  # noqa: E402
import harbour  # noqa: E402
from adsb_live import CREDIT as ADSB_CREDIT  # noqa: E402
from adsb_live import enu  # noqa: E402

from stonesoup_webgpu import score, try_fix  # noqa: E402

# Fixed before inspecting try_fix() output.
SEED = 2027
AIRCRAFT_LIMIT = 4
BEARING_SD_DEG = 1.0
RANGE_SD_M = 20.0
PROCESS_Q = float(approach.Q_B[0])  # 25.0 (m/s^2)^2/Hz, same as approach.py's turn-tolerant tracker
MISSED_DISTANCE = 15.0
TRUTH_GATE = 1500.0
FAULT_START = 14
BEARING_FAULT_DEG = 6.0

HARBOUR_SIGMA = 10.0  # metres, 1 SD position noise for the simple binned AIS example
HARBOUR_Q = float(harbour.Q_B)  # 0.2 (m/s^2)^2/Hz, same as harbour.py's harbour tuning


class _ScanDetector:
    """Simple iterable detector yielding prebuilt ``(timestamp, detections)`` scans."""

    def __init__(self, scans):
        self.scans = scans

    def __iter__(self):
        yield from self.scans


def load_harbour_scans(interval: float = harbour.INTERVAL):
    """Bin the committed New York harbour AIS extract into evenly spaced scans."""
    reports = harbour.load()
    names = harbour.labels(reports)
    sensor = LinearGaussian(4, [0, 2], np.diag([HARBOUR_SIGMA**2, HARBOUR_SIGMA**2]))
    scans = []
    index = 0
    count = round(harbour.MINUTES * 60 / interval)
    for step in range(1, count + 1):
        stamp = harbour.START + timedelta(seconds=interval * step)
        latest = {}
        while index < len(reports) and reports[index]["time"] < stamp:
            latest[reports[index]["mmsi"]] = reports[index]
            index += 1
        detections = set()
        for mmsi, report in latest.items():
            east, north = enu(harbour.ORIGIN[:2], report["lat"], report["lon"], 0)[:2]
            detections.add(
                Detection(
                    [east, north],
                    timestamp=stamp,
                    measurement_model=sensor,
                    metadata={"name": names[mmsi]},
                )
            )
        scans.append((stamp, detections))
    return scans, sensor, harbour.ORIGIN, harbour.overlays(), harbour.ATTRIBUTION


def build_harbour_tracker(scans, sensor, start: datetime = harbour.START, *, process_q: float = HARBOUR_Q):
    """Build an ordinary Stone Soup MultiTargetTracker for 2D harbour AIS positions."""
    motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(process_q)] * 2)
    predictor = KalmanPredictor(motion)
    updater = KalmanUpdater(sensor)
    associator = GNNWith2DAssignment(DistanceHypothesiser(predictor, updater, Mahalanobis(), missed_distance=5.0))
    deleter = UpdateTimeDeleter(timedelta(seconds=harbour.DELETE_AFTER))
    prior = GaussianState([0.0, 0.0, 0.0, 0.0], np.diag([1e4, 10.0, 1e4, 10.0]) ** 2, timestamp=start)
    initiator = MultiMeasurementInitiator(prior, deleter, associator, updater, measurement_model=sensor, min_points=2)
    return MultiTargetTracker(initiator, deleter, _ScanDetector(scans), associator, updater)


def run_harbour():
    """Track real New York harbour AIS reports and return all tracks seen across the run."""
    scans, sensor, origin, overlays, attribution = load_harbour_scans()
    tracker = build_harbour_tracker(scans, sensor)
    seen = set()
    for _, tracks in tracker:
        seen |= tracks
    return seen, origin, overlays, attribution


def load_aircraft_truths(limit: int = AIRCRAFT_LIMIT):
    """Load real Heathrow ADS-B paths corrected for ``seen_pos`` age as stand-in ground truths."""
    data = approach.load()
    origin = tuple(data["origin"])
    stamps = [datetime.fromtimestamp(poll["now"] / 1000, timezone.utc) for poll in data["polls"]]
    t_polls = np.array([poll["now"] / 1000 for poll in data["polls"]], dtype=float)
    by_hex: dict[str, list[tuple[float, float, float]]] = defaultdict(list)
    callsigns: dict[str, str] = {}

    for poll in data["polls"]:
        t_poll = poll["now"] / 1000
        for ac in poll["ac"]:
            alt = ac.get("alt_geom")
            if alt is None:
                alt = ac.get("alt_baro")
            if not isinstance(alt, (int, float)) or not math.isfinite(alt):
                continue
            lat, lon = ac.get("lat"), ac.get("lon")
            if not (isinstance(lat, (int, float)) and isinstance(lon, (int, float))):
                continue
            age = ac.get("seen_pos") or 0.0
            east, north, _ = enu(origin, lat, lon, alt * 0.3048)
            hex_id = ac["hex"]
            by_hex[hex_id].append((t_poll - age, east, north))
            callsigns.setdefault(hex_id, (ac.get("flight") or hex_id).strip())

    # Deterministic selection without inspecting tracker scores: first `limit` by ICAO hex present in all polls.
    full_hex = sorted(h for h, pts in by_hex.items() if len(pts) == len(stamps))
    selected = full_hex[:limit]

    truths = []
    for hex_id in selected:
        dedup = {tm: (east, north) for tm, east, north in sorted(by_hex[hex_id], key=lambda item: item[0])}
        tm = np.array(sorted(dedup), dtype=float)
        east_interp = np.interp(t_polls, tm, [dedup[k][0] for k in tm])
        north_interp = np.interp(t_polls, tm, [dedup[k][1] for k in tm])
        path = GroundTruthPath(id=hex_id)
        for i, stamp in enumerate(stamps):
            j0, j1 = max(i - 1, 0), min(i + 1, len(stamps) - 1)
            dt = t_polls[j1] - t_polls[j0]
            vx = (east_interp[j1] - east_interp[j0]) / dt
            vy = (north_interp[j1] - north_interp[j0]) / dt
            path.append(GroundTruthState([east_interp[i], vx, north_interp[i], vy], timestamp=stamp))
        truths.append(path)

    return stamps, truths, (origin[0], origin[1], data["airport"]), ADSB_CREDIT, [callsigns[h] for h in selected]


def make_radar(bearing_sd_deg: float = BEARING_SD_DEG, range_sd_m: float = RANGE_SD_M) -> CartesianToBearingRange:
    """Create the simulated 2D bearing-and-range radar placed at the Heathrow origin."""
    return CartesianToBearingRange(
        ndim_state=4,
        mapping=(0, 2),
        noise_covar=np.diag([math.radians(bearing_sd_deg) ** 2, range_sd_m**2]),
    )


def simulate_radar_scans(
    stamps,
    truths,
    radar: CartesianToBearingRange,
    *,
    fault_deg: float = 0.0,
    fault_start: int = FAULT_START,
    seed: int = SEED,
    bearing_sd_deg: float = BEARING_SD_DEG,
    range_sd_m: float = RANGE_SD_M,
):
    """Simulate noisy radar detections from real paths, optionally adding a bearing offset from ``fault_start``."""
    rng = np.random.default_rng(seed)
    bearing_sd = math.radians(bearing_sd_deg)
    bias = math.radians(fault_deg)
    scans = []
    for i, stamp in enumerate(stamps):
        detections = set()
        for gt in truths:
            clean = radar.function(gt[i], noise=False).ravel()
            bearing = float(clean[0]) + rng.normal(0.0, bearing_sd)
            distance = float(clean[1]) + rng.normal(0.0, range_sd_m)
            if i >= fault_start:
                bearing += bias
            detections.add(Detection([Bearing(bearing), distance], timestamp=stamp, measurement_model=radar))
        scans.append((stamp, detections))
    return scans


def make_aircraft_tracker(scans, radar: CartesianToBearingRange, start: datetime, *, process_q: float = PROCESS_Q):
    """Build an ordinary Stone Soup MultiTargetTracker for the simulated bearing-range radar."""
    motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(process_q)] * 2)
    predictor = ExtendedKalmanPredictor(motion)
    updater = ExtendedKalmanUpdater(radar)
    associator = GNNWith2DAssignment(
        DistanceHypothesiser(predictor, updater, Mahalanobis(), missed_distance=MISSED_DISTANCE)
    )
    deleter = UpdateTimeDeleter(timedelta(seconds=30))
    prior = GaussianState([0.0, 0.0, 0.0, 0.0], np.diag([5e4, 250.0, 5e4, 250.0]) ** 2, timestamp=start)
    initiator = MultiMeasurementInitiator(prior, deleter, associator, updater, measurement_model=radar, min_points=2)
    return MultiTargetTracker(initiator, deleter, _ScanDetector(scans), associator, updater)


def run_bearing_fault(*, fault_deg: float = BEARING_FAULT_DEG, cause: str | None = "bearing"):
    """Run the semi-real bearing-fault example and test it with ``try_fix()``."""
    stamps, truths, origin, attribution, labels = load_aircraft_truths()
    radar = make_radar()
    scans = simulate_radar_scans(stamps, truths, radar, fault_deg=fault_deg)
    tracker = make_aircraft_tracker(scans, radar, stamps[0])
    fix = try_fix(
        tracker, truths=truths, cause=cause, truth_gate=TRUTH_GATE, name=f"Semi-real radar ({fault_deg:+.1f} deg)"
    )
    return fix, truths, origin, attribution, labels


def run_healthy():
    """Run the same semi-real radar with no fault added, where ``try_fix()`` should decline."""
    stamps, truths, origin, attribution, labels = load_aircraft_truths()
    radar = make_radar()
    scans = simulate_radar_scans(stamps, truths, radar, fault_deg=0.0)
    tracker = make_aircraft_tracker(scans, radar, stamps[0])
    fix = try_fix(tracker, truths=truths, truth_gate=TRUTH_GATE, name="Semi-real radar (healthy)")
    return fix, truths, origin, attribution, labels


def main():
    tracks, _, _, _ = run_harbour()
    print("=== 1. Real harbour ships (ordinary Stone Soup components) ===")
    print(score(tracks, name="Harbour ships"))

    fix_fault, _, _, _, labels = run_bearing_fault()
    print(f"\n=== 2. Semi-real bearing fault (+{BEARING_FAULT_DEG:.1f} deg from scan {FAULT_START}, seed {SEED}) ===")
    print(f"Aircraft (first {len(labels)} by hex with all 50 polls): {', '.join(labels)}")
    print(fix_fault)
    if fix_fault.change is not None:
        print(f"Residual pattern z-score: {fix_fault.change.pattern:.2f} (limit: +/-3.0)")

    fix_healthy, _, _, _, _ = run_healthy()
    print(f"\n=== 3. Semi-real healthy run (0.0 deg fault, seed {SEED}) ===")
    print(fix_healthy)


if __name__ == "__main__":
    main()
