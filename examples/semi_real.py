"""Semi-real worked examples on committed ship and aircraft paths, with no network access.

This script backs ``examples/notebook.ipynb`` and also runs by itself:

    python examples/semi_real.py          # run the worked examples shown in the notebook
    python examples/semi_real.py --trial  # reproduce the frozen 30-run semi-real table

It uses only the data already committed in ``examples/data/``:

* ``examples/data/harbour_ais.csv`` — 1,529 real AIS reports from 193 ships in New York's Upper Bay
  (14:15 to 14:35 UTC on 2024-09-11). Data: NOAA / BOEM MarineCadastre AIS (public domain).
* ``examples/data/harbour_coast.json`` — simplified shoreline from US Census Bureau TIGER/Line water
  polygons (public domain).
* ``examples/data/approach_capture.json`` — 50 real adsb.lol polls around London Heathrow
  (13:11 UTC on 2026-12-19, ~4.6 min, two 20 s gaps). Data: adsb.lol (ODbL).

What is recorded and what is simulated:

* ``run_harbour()`` and ``run_harbour_by_mmsi()`` feed the real AIS positions (grouped into 30 s scan
  bins, with every detection carrying its own exact report timestamp) through ordinary Stone Soup
  components. No ground truth is available.
* ``run_position_case()`` and ``run_trial()`` take the first four straight-flying aircraft sorted by
  ICAO ``hex`` that pass metadata quality checks (all 50 polls, ``nac_p >= 8``, median ``seen_pos``
  under 1 s, total heading change under 15 deg). Positions are adjusted for ``seen_pos`` age and
  linearly interpolated onto the poll times. That recorded path stands in for ground truth and has
  errors of its own (ADS-B jitter and interpolation across two 20 s gaps). A 2D Cartesian position
  sensor (sigma = 25 m, q = 1.0, known track identity) is simulated on top. ``try_fix()`` is always
  called with no cause named (``cause=None``).
* ``run_bearing_fault()`` simulates a 2D bearing-and-range radar (1.0 deg bearing SD, 20 m range SD,
  plain-float detections) on the first four aircraft sorted by ``hex`` present in all 50 polls, with a
  +6.0 deg bearing offset from scan 14, to show honestly that a bearing offset is often missed when no
  cause is named.
"""

from __future__ import annotations

import argparse
import copy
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
from stonesoup.types.detection import Detection
from stonesoup.types.groundtruth import GroundTruthPath, GroundTruthState
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.state import GaussianState
from stonesoup.types.track import Track
from stonesoup.types.update import Update
from stonesoup.updater.kalman import ExtendedKalmanUpdater, KalmanUpdater

EXAMPLES = Path(__file__).resolve().parent
if str(EXAMPLES) not in sys.path:
    sys.path.insert(0, str(EXAMPLES))

import approach  # noqa: E402
import harbour  # noqa: E402
from adsb_live import CREDIT as ADSB_CREDIT  # noqa: E402
from adsb_live import enu  # noqa: E402

from stonesoup_webgpu import Replay, score, try_fix  # noqa: E402
from stonesoup_webgpu.fixing import EXPLAINS, HIDES  # noqa: E402

HARBOUR_SIGMA = 10.0  # metres, 1 SD position noise for the harbour AIS example
HARBOUR_Q = float(harbour.Q_B)  # 0.2 (m/s^2)^2/Hz, same as harbour.py's harbour tuning
HARBOUR_COAST = 120.0  # seconds a silent ship stays in the player; reports are at least 61 s apart

# Frozen 30-run semi-real trial parameters (position sensor, no cause named).
TRIAL_SIGMA = 25.0
TRIAL_Q = 1.0
TRIAL_TRUTH_GATE = 1e6
TRIAL_FAULT_START = 14
TRIAL_OFFSET_SD = 10.0  # 250 m shared offset
TRIAL_NOISE_FACTOR = 9.0  # 3x measurement SD (75 m)
TRIAL_SEEDS = tuple(range(1, 11))
TRIAL_CASES = (("offset", "offset"), ("noise", "noise"), ("healthy", None))
TRIAL_LABEL = "recorded paths, simulated sensor, added fault, 10 seeds, 4 aircraft: too few to be a reliability figure"

# Frozen output of `python examples/semi_real.py --trial` (30 runs, no cause named).
TRIAL_TABLE = """\
recorded paths, simulated sensor, added fault, 10 seeds, 4 aircraft: too few to be a reliability figure
Case        Right  Wrong  Hides  Cant tell  Harmful
offset       9/10   0/10   0/10     1/10     0/10
noise        8/10   0/10   2/10     0/10     0/10
healthy     10/10   0/10   0/10    10/10     0/10
Note: for the healthy control, declining ("can't tell") is the right outcome."""

# Bearing-offset example (plain-float radar detections, no cause named).
RADAR_SEED = 2027
AIRCRAFT_LIMIT = 4
BEARING_SD_DEG = 1.0
RANGE_SD_M = 20.0
RADAR_Q = float(approach.Q_B[0])  # 25.0 (m/s^2)^2/Hz
MISSED_DISTANCE = 15.0
RADAR_TRUTH_GATE = 1500.0
RADAR_FAULT_START = 14
BEARING_FAULT_DEG = 6.0


def load_harbour_scans(interval: float = harbour.INTERVAL):
    """Group real New York harbour AIS reports into 30 s scans using each report's exact timestamp."""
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
                    timestamp=report["time"],
                    measurement_model=sensor,
                    metadata={"name": names[mmsi], "mmsi": mmsi},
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
    return MultiTargetTracker(initiator, deleter, scans, associator, updater)


def count_ship_swaps(tracks) -> tuple[int, int]:
    """Return ``(swaps, updates)`` counting consecutive updates where a track jumped to a different MMSI."""
    swaps = 0
    updates = 0
    for track in tracks:
        previous = None
        for state in track.states:
            if not isinstance(state, Update):
                continue
            hypothesis = getattr(state, "hypothesis", None)
            if hypothesis is None or getattr(hypothesis, "measurement_prediction", None) is None:
                continue
            mmsi = (getattr(hypothesis.measurement, "metadata", None) or {}).get("mmsi")
            updates += 1
            if previous is not None and mmsi != previous:
                swaps += 1
            previous = mmsi
    return swaps, updates


def run_harbour():
    """Track real New York harbour AIS reports anonymously with MultiTargetTracker."""
    scans, sensor, origin, overlays, attribution = load_harbour_scans()
    tracker = build_harbour_tracker(scans, sensor)
    seen = set()
    for _, tracks in tracker:
        seen |= tracks
    return seen, origin, overlays, attribution


def run_harbour_by_mmsi(scans=None, sensor=None, *, process_q: float = HARBOUR_Q):
    """Track the same harbour AIS reports keyed by each ship's broadcast MMSI (no anonymous association)."""
    if scans is None or sensor is None:
        scans, sensor, origin, overlays, attribution = load_harbour_scans()
    else:
        origin, overlays, attribution = harbour.ORIGIN, harbour.overlays(), harbour.ATTRIBUTION
    motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(process_q)] * 2)
    predictor = KalmanPredictor(motion)
    updater = KalmanUpdater(sensor)
    ships: dict[str, tuple[GaussianState, Track]] = {}
    tracks: set[Track] = set()
    for _, detections in scans:
        for detection in detections:
            mmsi = detection.metadata["mmsi"]
            if mmsi in ships:
                state, track = ships[mmsi]
                prediction = predictor.predict(state, timestamp=detection.timestamp)
                update = updater.update(SingleHypothesis(prediction, detection))
                ships[mmsi] = (update, track)
                track.append(update)
            else:
                east = float(detection.state_vector[0, 0])
                north = float(detection.state_vector[1, 0])
                prior = GaussianState(
                    [east, 0.0, north, 0.0],
                    np.diag([HARBOUR_SIGMA, 10.0, HARBOUR_SIGMA, 10.0]) ** 2,
                    timestamp=detection.timestamp,
                )
                track = Track([prior], id=mmsi, init_metadata={"name": detection.metadata["name"]})
                ships[mmsi] = (prior, track)
                tracks.add(track)
    return tracks, origin, overlays, attribution


def harbour_replay(tracks, scans, *, process_q: float = HARBOUR_Q) -> Replay:
    """Return a copy of the keyed tracks for the player, with one frame per 30 s scan.

    Ships report at their own times, so a replay of every distinct time would show only the few ships that
    reported at that instant. In this copy a report is drawn at the end of its scan with its score unchanged,
    and a ship that did not report is predicted forward until it has been silent for ``HARBOUR_COAST`` seconds.
    The tracks passed in are not changed.
    """
    motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(process_q)] * 2)
    predictor = KalmanPredictor(motion)
    stamps = [stamp for stamp, _ in scans]
    shown = []
    for track in tracks:
        reports = list(track.states)
        states, used = [], 0
        for stamp in stamps:
            first = used
            while used < len(reports) and reports[used].timestamp < stamp:
                used += 1
            if used == 0:
                continue
            last = reports[used - 1]
            if used > first:
                drawn = copy.copy(last)
                drawn.timestamp = stamp
                states.append(drawn)
            elif (stamp - last.timestamp).total_seconds() <= HARBOUR_COAST:
                states.append(predictor.predict(last, timestamp=stamp))
        shown.append(Track(states, id=track.id, init_metadata=dict(track.metadata)))
    return Replay(shown)


class KnownTracks:
    """Minimal known-association tracker over a list of ``(timestamp, detections)`` scans."""

    def __init__(self, scans, predictor, updater, priors, labels):
        self.detector = scans
        self.predictor = predictor
        self.updater = updater
        self.live = [
            Track([prior], id=labels[i], init_metadata={"callsign": labels[i]}) for i, prior in enumerate(priors)
        ]

    def update_tracker(self, time, detections):
        for detection in detections:
            track = self.live[detection.metadata["target"]]
            prediction = self.predictor.predict(track, timestamp=time)
            track.append(self.updater.update(SingleHypothesis(prediction, detection)))
        return time, set(self.live)

    def __iter__(self):
        for time, detections in self.detector:
            yield self.update_tracker(time, detections)


def _interp_pos(rec, target_time):
    ts, pts = rec["ts"], rec["pts"]
    if target_time <= ts[0]:
        return pts[0].copy()
    if target_time >= ts[-1]:
        return pts[-1].copy()
    t0 = ts[0].timestamp()
    t_vals = np.array([t.timestamp() - t0 for t in ts], dtype=float)
    tq = target_time.timestamp() - t0
    i = max(0, min(int(np.searchsorted(t_vals, tq, side="right")) - 1, len(ts) - 2))
    dt = t_vals[i + 1] - t_vals[i]
    w = (tq - t_vals[i]) / dt if dt > 0 else 0.0
    return pts[i] + w * (pts[i + 1] - pts[i])


def _interp_vel(rec, target_time):
    ts, pts = rec["ts"], rec["pts"]
    t0 = ts[0].timestamp()
    t_vals = np.array([t.timestamp() - t0 for t in ts], dtype=float)
    tq = target_time.timestamp() - t0
    i = max(0, min(int(np.searchsorted(t_vals, tq, side="right")) - 1, len(ts) - 2))
    dt = t_vals[i + 1] - t_vals[i]
    return (pts[i + 1] - pts[i]) / dt if dt > 0 else np.zeros(2)


def load_straight_aircraft(limit: int = AIRCRAFT_LIMIT):
    """Select the first ``limit`` straight-flying aircraft by ICAO hex meeting metadata quality checks."""
    data = approach.load()
    polls = data["polls"]
    origin = tuple(data["origin"])
    stamps = [datetime.fromtimestamp(poll["now"] / 1000.0, timezone.utc) for poll in polls]
    by_hex: dict[str, list[tuple[datetime, dict]]] = defaultdict(list)
    callsigns: dict[str, str] = {}

    for stamp, poll in zip(stamps, polls):
        for ac in poll["ac"]:
            by_hex[ac["hex"]].append((stamp, ac))
            cs = (ac.get("flight") or "").strip()
            if cs:
                callsigns.setdefault(ac["hex"], cs)

    selected = []
    for hex_id, records in sorted(by_hex.items()):
        pts, ts, ages, nacps, trks, gss = [], [], [], [], [], []
        for stamp, ac in records:
            age = ac.get("seen_pos")
            if age is None or not 0 <= float(age) < 60:
                continue
            tm = stamp - timedelta(seconds=float(age))
            if ts and (tm - ts[-1]).total_seconds() <= 0.1:
                continue
            alt = ac.get("alt_geom")
            if alt is None:
                alt = ac.get("alt_baro")
            height = float(alt) * 0.3048 if isinstance(alt, (int, float)) else 0.0
            east, north = enu(origin, ac["lat"], ac["lon"], height)[:2]
            pts.append(np.array([east, north], dtype=float))
            ts.append(tm)
            ages.append(float(age))
            nacps.append(ac.get("nac_p"))
            trks.append(ac.get("track"))
            gss.append(ac.get("gs"))
        if len(ts) != len(polls) or any(n is None or n < 8 for n in nacps) or float(np.median(ages)) >= 1.0:
            continue
        valid_trks = [t for t in trks if t is not None]
        tot_turn = sum(abs((b - a + 180) % 360 - 180) for a, b in zip(valid_trks, valid_trks[1:]))
        if tot_turn >= 15.0:
            continue
        t0 = ts[0]
        t_sec = np.array([(t - t0).total_seconds() for t in ts], dtype=float)
        if gss[0] is not None and trks[0] is not None:
            spd, ang = float(gss[0]) * 0.514444, math.radians(float(trks[0]))
            v0 = np.array([spd * math.sin(ang), spd * math.cos(ang)], dtype=float)
        else:
            v0 = (pts[1] - pts[0]) / max(t_sec[1] - t_sec[0], 0.1)
        selected.append(
            {
                "id": hex_id,
                "label": callsigns.get(hex_id, hex_id),
                "ts": ts,
                "pts": np.array(pts, dtype=float),
                "v0": v0,
                "tot_turn": tot_turn,
            }
        )
        if len(selected) == limit:
            break

    return stamps, selected, (origin[0], origin[1], data["airport"]), ADSB_CREDIT


def make_position_scenario(case: str, seed: int, stamps, selected):
    """Build a simulated 2D position sensor scenario on recorded straight aircraft paths."""
    rng = np.random.default_rng(seed)
    sensor = LinearGaussian(4, (0, 2), np.diag([TRIAL_SIGMA**2, TRIAL_SIGMA**2]))
    motion = CombinedLinearGaussianTransitionModel([ConstantVelocity(TRIAL_Q)] * 2)
    predictor, updater = KalmanPredictor(motion), KalmanUpdater(sensor)
    angle = float(rng.uniform(0, 2 * np.pi))
    shift_sd = TRIAL_OFFSET_SD if case == "offset" else 0.0
    r_factor = TRIAL_NOISE_FACTOR if case == "noise" else 1.0
    shift_vec = shift_sd * TRIAL_SIGMA * np.array([math.cos(angle), math.sin(angle)])

    init_stamp = stamps[0]
    priors = []
    truths = [GroundTruthPath(id=rec["id"]) for rec in selected]
    for rec in selected:
        p0 = _interp_pos(rec, init_stamp)
        v0 = rec["v0"]
        init_mean = np.array([p0[0], v0[0], p0[1], v0[1]], dtype=float)
        init_cov = np.diag([(2 * TRIAL_SIGMA) ** 2, 10.0**2, (2 * TRIAL_SIGMA) ** 2, 10.0**2])
        priors.append(GaussianState(rng.multivariate_normal(init_mean, init_cov), init_cov, timestamp=init_stamp))

    scans = []
    for k in range(1, len(stamps)):
        stamp = stamps[k]
        active = k >= TRIAL_FAULT_START
        scan = []
        for idx, rec in enumerate(selected):
            pos = _interp_pos(rec, stamp)
            vel = _interp_vel(rec, stamp)
            truths[idx].append(GroundTruthState(np.array([pos[0], vel[0], pos[1], vel[1]]), timestamp=stamp))
            seen = pos + (shift_vec if (active and shift_sd) else 0.0)
            noise = rng.normal(0.0, TRIAL_SIGMA * math.sqrt(r_factor if active else 1.0), 2)
            z = (seen + noise).reshape(2, 1)
            scan.append(Detection(z, stamp, measurement_model=sensor, metadata={"sensor_id": "one", "target": idx}))
        scans.append((stamp, scan))

    labels = [rec["label"] for rec in selected]
    return KnownTracks(scans, predictor, updater, priors, labels), truths


def run_position_case(case: str, seed: int = 1):
    """Run one frozen trial case with no cause named and return ``(fix, truths, origin, attribution, labels)``."""
    stamps, selected, origin, attribution = load_straight_aircraft()
    tracker, truths = make_position_scenario(case, seed, stamps, selected)
    name = f"Semi-real {case} (seed {seed})"
    fix = try_fix(tracker, truths=truths, truth_gate=TRIAL_TRUTH_GATE, name=name)
    return fix, truths, origin, attribution, [rec["label"] for rec in selected]


def _classify(expected: str | None, verdict: str, cause: str | None) -> str:
    if expected is None:
        if verdict == EXPLAINS:
            return "wrong"
        return "hides" if verdict == HIDES else "cant_tell"
    if verdict == EXPLAINS:
        return "right" if cause == expected else "wrong"
    return "hides" if verdict == HIDES else "cant_tell"


def run_trial() -> str:
    """Run all 30 frozen semi-real trials (3 cases x 10 seeds, no cause named) and format the counts table."""
    stamps, selected, _, _ = load_straight_aircraft()
    rows = []
    for case, expected in TRIAL_CASES:
        for seed in TRIAL_SEEDS:
            tracker, truths = make_position_scenario(case, seed, stamps, selected)
            fix = try_fix(tracker, truths=truths, truth_gate=TRIAL_TRUTH_GATE, name=f"{case} seed {seed}")
            outcome = _classify(expected, fix.verdict, fix.cause)
            after_rmse = fix.after.rmse if fix.after is not None else math.nan
            harmful = fix.verdict == EXPLAINS and math.isfinite(after_rmse) and after_rmse > fix.before.rmse
            rows.append((case, expected, fix.verdict, outcome, harmful))

    lines = [
        TRIAL_LABEL,
        f"{'Case':<10} {'Right':>6} {'Wrong':>6} {'Hides':>6} {'Cant tell':>10} {'Harmful':>8}",
    ]
    for case, expected in TRIAL_CASES:
        group = [r for r in rows if r[0] == case]
        right = sum(r[3] == "right" for r in group) if expected else sum(r[2] != EXPLAINS for r in group)
        wrong = sum(r[3] == "wrong" for r in group)
        hides = sum(r[3] == "hides" for r in group)
        cant = sum(r[3] == "cant_tell" for r in group)
        harm = sum(r[4] for r in group)
        lines.append(
            f"{case:<10} {right:>3}/{len(group):<2} {wrong:>3}/{len(group):<2} {hides:>3}/{len(group):<2} {cant:>5}/{len(group):<4} {harm:>3}/{len(group):<2}"
        )
    lines.append('Note: for the healthy control, declining ("can\'t tell") is the right outcome.')
    return "\n".join(lines)


def load_aircraft_truths(limit: int = AIRCRAFT_LIMIT):
    """Load the first ``limit`` Heathrow aircraft by ICAO hex present in all 50 polls as stand-in truths."""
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
    fault_start: int = RADAR_FAULT_START,
    seed: int = RADAR_SEED,
    bearing_sd_deg: float = BEARING_SD_DEG,
    range_sd_m: float = RANGE_SD_M,
):
    """Simulate plain-float bearing-and-range detections from recorded paths."""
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
            detections.add(Detection([bearing, distance], timestamp=stamp, measurement_model=radar))
        scans.append((stamp, detections))
    return scans


def make_aircraft_tracker(scans, radar: CartesianToBearingRange, start: datetime, *, process_q: float = RADAR_Q):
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
    return MultiTargetTracker(initiator, deleter, scans, associator, updater)


def run_bearing_fault(*, fault_deg: float = BEARING_FAULT_DEG, cause: str | None = None):
    """Run the bearing-offset example on plain-float radar detections (no cause named by default)."""
    stamps, truths, origin, attribution, labels = load_aircraft_truths()
    radar = make_radar()
    scans = simulate_radar_scans(stamps, truths, radar, fault_deg=fault_deg)
    tracker = make_aircraft_tracker(scans, radar, stamps[0])
    fix = try_fix(
        tracker,
        truths=truths,
        cause=cause,
        truth_gate=RADAR_TRUTH_GATE,
        name=f"Semi-real radar ({fault_deg:+.1f} deg)",
    )
    return fix, truths, origin, attribution, labels


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trial", action="store_true", help="run all 30 frozen semi-real trials and print the table")
    args = parser.parse_args()
    if args.trial:
        print(run_trial())
        return

    before_tracks, _, _, _ = run_harbour()
    after_tracks, _, _, _ = run_harbour_by_mmsi()
    swaps_before, upd_before = count_ship_swaps(before_tracks)
    swaps_after, upd_after = count_ship_swaps(after_tracks)
    print("=== 1. Real harbour ships (exact report times) ===")
    print(f"Before (anonymous GNN): {swaps_before}/{upd_before} updates swapped ships")
    print(score(before_tracks, name="Harbour ships (GNN)"))
    print(f"\nAfter (keyed by MMSI): {swaps_after}/{upd_after} updates swapped ships")
    print(score(after_tracks, name="Harbour ships (by MMSI)"))

    fix_offset, _, _, _, labels = run_position_case("offset", seed=1)
    print(f"\n=== 2. Frozen trial, offset seed 1 (no cause named; {', '.join(labels)}) ===")
    print(fix_offset)

    fix_healthy, *_ = run_position_case("healthy", seed=1)
    print("\n=== 3. Frozen trial, healthy seed 1 (no cause named) ===")
    print(fix_healthy)

    print("\n=== 4. Frozen 30-run summary ===")
    print(TRIAL_TABLE)

    fix_bearing, *_ = run_bearing_fault()
    print(f"\n=== 5. Bearing offset (+{BEARING_FAULT_DEG:.1f} deg, plain floats, no cause named) ===")
    print(fix_bearing)


if __name__ == "__main__":
    main()
