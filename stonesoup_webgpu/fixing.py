"""Try the change that a likely cause suggests: rerun the tracker with it and see whether it explains the alert."""

from copy import copy, deepcopy
from dataclasses import dataclass, field, replace
from datetime import timedelta
from math import exp, inf, isfinite, isnan, log, nan, pi, sqrt
from time import monotonic
from typing import Any, NamedTuple

import numpy as np
from scipy.interpolate import CubicSpline
from scipy.stats import chi2, f
from scipy.stats import t as student_t
from stonesoup.models.measurement.base import MeasurementModel
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.transition.base import TransitionModel
from stonesoup.reader.base import GroundTruthReader
from stonesoup.types.angle import Angle
from stonesoup.types.multihypothesis import MultipleHypothesis
from stonesoup.types.state import GaussianState
from stonesoup.types.track import Track
from stonesoup.types.update import Update

from .detections import default_model, model_of
from .diagnosis import BEARING, BIAS, CLOCK, LEFT, NOISE, RADARS, RANGE, RIGHT
from .monitor import _cholesky, _settings, _source, _whiten
from .recording import Replay
from .scoring import Consistency, Score, _side
from .stream import radar_residual

EXPLAINS, HIDES, UNSURE = "this fix explains it", "it only hides it", "can't tell"
CAUSES = {
    "turn": (LEFT, RIGHT),
    "offset": (BIAS,),
    "bearing": (BEARING,),
    "range": (RANGE,),
    "clock": (CLOCK,),
    "noise": (NOISE,),
}
# The change to try for each cause.
FACTORS = ("process", "measurement", "everything")
CHANGES = {
    "turn": "process",
    "offset": "shift",
    "bearing": "bearing",
    "range": "range",
    "clock": "clock",
    "noise": "measurement",
}

# Fixed on the development settings of scripts/check_fixes.py before its held-out settings were run. The unit is
# the natural logarithm of a likelihood ratio, summed over the scans that were not used for the size.
MARGIN = 5.0  # How much better than no change, and than every rival, a fix must predict those scans
# The same when nobody named the cause and every change is tried, and for a clock or shared offset that only the viewer
# names. No wrong change got past 10.7 in 1,280 development runs.
CLEAR = 20.0
# A smaller lead is enough when the change passes on both halves of the scans, each judging the size from the other,
# and leads by this on the two together. No wrong change that passed on both got past 22.9 in 760 runs, of which 372
# were trials of the first two published batches.
TWICE = 30.0
# A late clock moves each target along its own course. A shared offset and a clock offset are too much alike when one
# does all but this part of what the other does. In development runs with targets on separate courses the part was 0.96
# or more. With a late clock on targets that share a course it was mostly below 0.25.
ALIKE = 0.5
PATTERN = 3.0  # Beyond this many standard deviations, each miss still tells something about the next
PEAK = 0.01  # Below this chance, the largest miss that is left is too large
WORSE = 1.2  # A fix may not raise the position error by more than this factor. One run hardly shows less
MIN_UPDATES = 5  # In each half of the scans
FAILURES = (ArithmeticError, ValueError, np.linalg.LinAlgError)  # What a filter raises with a bad setting
EPISODE = 10  # Scans without an alert that end the stretch being explained, the length of the ANIS window
STEPS = 4.0  # The noise factors tried first are powers of this
LARGEST = 4.0**9
# Steps the fit of an offset may take. A clock can be many scans from the answer, over ground where rounding moves each
# step, so a small number ends part way on one computer and at the answer on another. The other offsets settle in fewer
# or never do: when a new offset makes detections change tracks, the steps can go round the same few places for ever.
OFFSET_STEPS = 20
# How far a clock fit moves the clock to measure a slope, as a part of the time between scans. The numeric Jacobian's
# noise is divided by this: with a hundredth it was many times the slope itself, and a fit could stop near no offset.
CLOCK_NUDGE = 1 / 3
# The range of a confirmed noise factor. How often it held the true size was measured on simulated runs only, with
# seeds that were not used to choose the method: 236 of 250 for measurement noise and 115 of 131 for process noise.
HELD = {"measurement": 0.95, "process": 0.88}
JOINT = float(chi2.ppf(0.95, 2))  # The first bad scan and the factor are unknown together
MOST_RERUNS, MOST_SECONDS = 150, 20.0  # A normal range takes about 35 reruns and 2 s


class _NoRange(Exception):
    """Why a noise factor gets no range."""


class Seen(NamedTuple):
    """What a run predicted for one detection."""

    miss: np.ndarray
    covar: np.ndarray
    white: np.ndarray
    nis: float
    log_likelihood: float
    track: int
    state: np.ndarray


class Change(NamedTuple):
    kind: str = "none"
    size: tuple = ()
    sensor: Any = None
    start: int = 0  # The first scan that is changed


NAMES = {
    "none": "no change",
    "process": "process noise",
    "measurement": "measurement noise",
    "bearing": "bearing offset",
    "range": "range offset",
    "shift": "shared offset",
    "clock": "clock offset",
    "everything": "all noise",
}


@dataclass
class Candidate:
    """One change with its size, fitted on half of the scans, and what it does to the other half."""

    #: "process", "measurement" or "everything" (a factor on noise variances), or "bearing", "range", "shift" or
    #: "clock".
    kind: str
    #: The factor, or the offset in radians, metres, metres east and north, or seconds. A clock offset is positive
    #: when the timestamps are later than the measurements.
    size: tuple = ()
    #: The range of each part of the size, NaN when it is unavailable.
    low: tuple = ()
    high: tuple = ()
    #: How much better than no change it predicts the scans it was not fitted on, as a log likelihood ratio.
    gain: float = nan
    #: NIS over its DOF on those scans.
    nis: Consistency = field(default_factory=lambda: Consistency.of(0, 0, 0))
    #: How much each miss tells about the next, in standard deviations. Random noise stays between -3 and 3.
    pattern: float = nan
    #: The chance that noise alone makes the largest miss that is left.
    peak: float = nan
    #: The first scan that an offset is taken off. A noise factor changes the whole run.
    start: int = 0
    #: Why there is no size, if there is none.
    problem: str = ""
    #: How often such a range should hold the true size. NaN for a rough one, which is probably too narrow.
    level: float = 0.95
    #: Why the range is unavailable, if it is.
    no_range: str = ""
    #: The noise factor of the rerun that was scored, over the whole run, once ``size`` counts from the first bad scan.
    rerun: float = nan

    @property
    def text(self):
        """The size with its range."""

        def one(value, low, high):
            if self.kind in FACTORS:
                if not (isfinite(low) and isfinite(high)):
                    return f"x{value:.3g} (range unavailable)"
                return f"x{value:.3g} ({f'about {self.level:.0%}' if isfinite(self.level) else 'rough range'} {low:.3g} to {high:.3g})"
            scale, unit = {"bearing": (180 / pi, "deg"), "clock": (1, "s")}.get(self.kind, (1, "m"))
            return f"{value * scale:+.3g} {unit} (95% {low * scale:+.3g} to {high * scale:+.3g})"

        parts = [one(*p) for p in zip(self.size, self.low, self.high)]
        text = f"east {parts[0]}, north {parts[1]}" if len(parts) == 2 else "".join(parts)
        return text if self.kind in FACTORS or not parts else f"{text} from scan {self.start}"

    @property
    def note(self):
        """What the range of a noise factor rests on, or "" for an offset."""
        if self.kind not in FACTORS or not self.size:
            return ""
        if self.no_range:
            return f"No range for this noise factor: {self.no_range}."
        if not isfinite(self.level):
            return "The range of this noise factor is rough and probably too narrow."
        turn = " or on real turns, which have no true factor" if self.kind == "process" else ""
        return (
            f"In simulated runs this range held the true factor about {100 * self.level:.0f} times in 100. It was not "
            f"tested on real data{turn}. The factor counts from the first bad scan. The scores are of a rerun with "
            f"x{self.rerun:.3g} over the whole run."
        )

    def __str__(self):
        name = NAMES[self.kind]
        if self.problem:
            return f"{name:18} {self.problem}"
        return f"{name:18} gain {self.gain:8.1f}  NIS/DOF {self.nis.ratio:6.2f}  {self.text}"


class _Detector:
    """Hand out recorded scans. Each reading gives new copies, so no run can change another one's detections."""

    def __init__(self, scans, order=None):
        self.scans = scans
        self.order = range(len(scans)) if order is None else order
        self.index = {}  # id(copy) -> (scan, place in the scan)
        self.given = []  # Keeps the copies, and so their ids, alive
        self.now = 0  # The scan that was handed out last
        self.until = inf  # When to give up, on the monotonic clock

    def __iter__(self):
        for i in self.order:
            if monotonic() > self.until:
                raise _NoRange("it takes too long to work out")
            self.now = i
            stamp, scan = self.scans[i]
            out = [copy(d) for d in scan]
            for j, detection in enumerate(out):
                if type(getattr(detection, "metadata", None)) is dict:
                    detection.metadata = dict(detection.metadata)
                self.index[id(detection)] = i, j
            self.given.append(out)
            yield stamp, set(out)


def _sensor(detection):
    return (getattr(detection, "metadata", None) or {}).get("sensor_id")


def _scaled(model, factor):
    """A copy of a measurement model with a larger noise covariance."""
    changed, covar = copy(model), model.covar
    if hasattr(model, "noise_covar"):
        changed.noise_covar = model.noise_covar * factor
    else:
        changed.covar = lambda *args, **kwargs: covar(*args, **kwargs) * factor
    return changed


def _moved(model, shift):
    """A copy of a radar's model that puts the radar where its shifted reports come from."""
    changed, offset = copy(model), model.translation_offset.astype(float)
    offset[:2, 0] -= shift
    changed.translation_offset = offset
    return changed


def _sensors(scans):
    return {_sensor(d) for _, scan in scans for d in scan}


def _restamped(scans, change):
    """The scans of one sensor with its clock offset taken off the scan times and copies of the detections."""
    late = timedelta(seconds=change.size[0])
    alone = _sensors(scans) == {change.sensor}

    def edited(detection):
        out = copy(detection)
        out.timestamp = detection.timestamp - late
        return out

    return [
        (t - late, [edited(d) for d in scan])
        if i >= change.start and (alone or any(_sensor(d) == change.sensor for d in scan))
        else (t, scan)
        for i, (t, scan) in enumerate(scans)
    ]


def _origins(track, detector):
    """The scan that each state of a track comes from, or None for one from before the first scan.

    A corrected clock can give two scans the same time, so an update is traced by its detection. Of the scans at the
    time of a prediction, it gets the first that the track has no other state from.
    """
    found: list = []
    for state in track.states:
        hypothesis = getattr(state, "hypothesis", None) or ()
        parts = hypothesis if isinstance(hypothesis, MultipleHypothesis) else [hypothesis]
        places = [detector.index.get(id(getattr(part, "measurement", None))) for part in parts]
        found.append(next((place[0] for place in places if place), None))
    scans: dict = {}
    for i, (stamp, _) in enumerate(detector.scans):
        scans.setdefault(stamp, []).append(i)
    for n, state in enumerate(track.states):
        if found[n] is None and (same := scans.get(state.timestamp)):
            found[n] = next((i for i in same if i not in found), same[0])
    return found


def _carried(track, detector, times, mapping):
    """A copy of a track with each state moved to the time its scan had, at the velocity of that state.

    A corrected clock puts the states at other times than the scans. This way both runs meet the same truth.
    """
    states = []
    for state, scan in zip(track.states, _origins(track, detector)):
        stamp = state.timestamp if scan is None else state.timestamp + (times[scan] - detector.scans[scan][0])
        if stamp != state.timestamp:
            step, axes = np.eye(state.ndim), mapping or range(state.ndim)
            for place, speed in zip(axes[::2], axes[1::2]):
                step[place, speed] = (stamp - state.timestamp).total_seconds()
            old, state = state, copy(state)
            state.timestamp = stamp
            state.state_vector = type(old.state_vector)(step @ old.state_vector)
            if hasattr(old, "sqrt_covar"):
                state.sqrt_covar = step @ old.sqrt_covar
            elif isinstance(old, GaussianState):
                state.covar = step @ old.covar @ step.T
        states.append(state)
    return Track(sorted(states, key=lambda s: s.timestamp), id=track.id, init_metadata=dict(track.metadata))


def _edit(scans, change):
    """The scans with one change made to copies of the detections it concerns."""
    kind, size, sensor, start = change
    if kind in ("none", "process"):
        return scans
    if kind == "clock":
        return _restamped(scans, change)
    models: dict = {}

    def edited(detection):
        model = getattr(detection, "measurement_model", None)
        if _sensor(detection) != sensor or model is None:
            return detection
        out = copy(detection)
        if kind == "measurement" or (kind == "shift" and type(model) in RADARS):
            if id(model) not in models:
                models[id(model)] = _scaled(model, size[0]) if kind == "measurement" else _moved(model, size)
            out.measurement_model = models[id(model)]
            return out
        keep_angles = (
            type(model) in RADARS
            and detection.state_vector.dtype == object
            and any(isinstance(item, Angle) for item in detection.state_vector.ravel())
        )
        vector = detection.state_vector.astype(object if keep_angles else float)
        for row, value in zip({"shift": (0, 1), "bearing": (-2,), "range": (-1,)}[kind], size):
            vector[row, 0] = vector[row, 0] - value
        out.state_vector = vector
        return out

    return [(t, [edited(d) for d in scan] if i >= start else scan) for i, (t, scan) in enumerate(scans)]


def _outer(models):
    """The models that are not a part of another one. A combined model asks its parts for their covariance."""
    parts: set = set()
    for model in models:
        for value in vars(model).values():
            parts.update(id(v) for v in (value if isinstance(value, (list, tuple)) else (value,)))
    return [m for m in models if id(m) not in parts]


class Bench:
    """Rerun copies of one tracker on one recording of its detections."""

    def __init__(self, tracker, scans):
        self.tracker, self.scans = tracker, scans

    def build(self, change=Change(), end=None, until=inf):  # noqa: B008
        """A copy of the tracker with the change, reading its own copy of the detections."""
        scans, order = _edit(self.scans[:end], change), None
        if change.kind == "clock":  # Where the clock jumps, corrected scans can belong between or before others.
            order = sorted(range(len(scans)), key=lambda i: scans[i][0])
        detector = _Detector(scans, order)
        detector.until = until
        memo = {id(self.tracker.detector): detector}
        tracker = deepcopy(self.tracker, memo)
        tracker.detector = detector
        if change.kind in ("process", "measurement"):
            wanted = TransitionModel if change.kind == "process" else MeasurementModel
            found = {id(m): m for m in memo.values() if isinstance(m, wanted)}
            # A detection from a named sensor brings its own model.
            if change.kind == "process" or change.sensor is None:
                for model in _outer(list(found.values())):
                    for name, factor in (("covar", change.size[0]), ("sqrt_covar", sqrt(change.size[0]))):
                        if callable(old := getattr(model, name, None)):
                            object.__setattr__(
                                model,
                                name,
                                lambda *a, _old=old, _factor=factor, **k: (
                                    _old(*a, **k) * (_factor if detector.now >= change.start else 1)
                                ),
                            )
        return tracker

    def run(self, change=Change(), end=None, until=inf):  # noqa: B008
        """What the tracker with this change predicted for each detection it used, or {} when it fails."""
        kept: dict = {}
        tracker = self.build(change, end, until)
        try:
            for _ in _watched(tracker, kept):
                pass
        except FAILURES:
            return {}
        return _seen(kept.values(), tracker.detector.index)


def _watched(tracker, kept):
    for stamp, tracks in tracker:
        kept.update((id(t), t) for t in tracks)
        yield stamp, tracks


def _seen(tracks, index):
    out: dict = {}
    for number, track in enumerate(tracks):
        for state in track.states:
            hypothesis = getattr(state, "hypothesis", None)
            if not isinstance(state, Update) or isinstance(hypothesis, MultipleHypothesis) or not hypothesis:
                continue
            place = index.get(id(hypothesis.measurement))
            predicted: Any = getattr(hypothesis, "measurement_prediction", None)
            covar = getattr(predicted, "covar", None)
            if place is None or covar is None:
                continue
            miss = radar_residual(hypothesis.measurement.state_vector, predicted.mean)
            covar = np.asarray(covar, dtype=float)
            white = _whiten(miss, covar)
            if white is None:
                continue
            nis, factor = float(white @ white), _cholesky((covar + covar.T) / 2)
            fit = -nis / 2 - float(np.sum(np.log(np.diag(factor)))) - miss.size * log(2 * pi) / 2
            if place not in out or fit > out[place].log_likelihood:
                out[place] = Seen(miss, covar, white, nis, fit, number, np.asarray(state.mean, dtype=float).ravel())
    return out


def _worst(seen):
    # A detection the changed tracker turned away was outside its gate: at best a miss of 5 standard deviations.
    return min(seen.log_likelihood, seen.log_likelihood + (seen.nis - 25) / 2)


def _total(run, base, places):
    """The log likelihood of the same detections in every run. One that was not used counts as a gross miss."""
    return sum(run[p].log_likelihood if p in run else _worst(base[p]) for p in places)


def _nis(run, places):
    used = [run[p] for p in places if p in run]
    return Consistency.of(sum(s.nis for s in used), sum(s.miss.size for s in used), len(used))


def _pattern(run, places):
    """Correlation of each track's whitened misses with its next ones, in standard deviations."""
    last: dict = {}
    total = power = 0.0
    for place in places:
        if place in run:
            seen = run[place]
            old = last.get(seen.track)
            if old is not None and old.white.size == seen.white.size:
                total += float(old.white @ seen.white)
                power += old.nis * seen.nis / seen.white.size
            last[seen.track] = seen
    return total / sqrt(power) if power else 0.0


def _peak(run, places):
    """The chance that the largest of so many NIS values is at least this large."""
    return min(
        1.0, len(places) * min((float(chi2.sf(run[p].nis, run[p].miss.size)) for p in places if p in run), default=1)
    )


def _fit_factor(attempt, base, places):
    """The noise factor under which the detections in ``places`` are most likely, with a rough range.

    The range is too narrow: the factor covers the whole run, also the scans before the fault. The verdict uses it, and
    a confirmed factor gets another one from _noise_range().
    """
    tried = {0.0: _total(base, base, places)}

    def fit(x):
        if x not in tried:
            run = attempt((exp(x),))
            tried[x] = _total(run, base, places) if run else -1e300
        return tried[x]

    def around(x, gap):
        """The best point tried below x and above it, no closer than the gap."""
        return max(t for t in tried if t <= x - gap), min(t for t in tried if t >= x + gap)

    def parabola(left, x, right):
        a, b = (fit(left) - fit(x)) / (left - x), (fit(right) - fit(x)) / (right - x)
        bend = 2 * (b - a) / (right - left)
        return bend, a - bend * (left - x) / 2

    step, x = log(STEPS), 0.0
    # Walk uphill until both neighbours of x are lower.
    down = fit(step) <= fit(0.0) and fit(-step) > fit(0.0)
    way = -step if down else step
    while fit(x + way) > fit(x):
        x += way
        if abs(x) > log(LARGEST) - step:
            return None, "no factor in the range tried is large enough" if way > 0 else "it fits best without any"
    fit(x - way)
    for _ in range(3):
        left, right = around(x, 1e-9)
        bend, slope = parabola(left, x, right)
        if not bend < 0 or tried[x] < -1e299:
            return None, "the scans do not settle its size"
        new = x - slope / bend
        if abs(new - x) < 0.25 / sqrt(-bend):
            break
        x = max((new, x), key=fit)
    # Wide points for the range: a detection that enters or leaves a gate makes small steps in the likelihood.
    gap = log(1.5)
    if min(tried) > x - gap:
        fit(x - step)
    if max(tried) < x + gap:
        fit(x + step)
    left, right = around(x, gap)
    bend, _ = parabola(left, x, right)
    spread = 1.96 / sqrt(-bend) if bend < 0 else inf
    if spread > log(1000):
        return None, "the scans do not settle its size"
    return ((exp(x),), (exp(x - spread),), (exp(x + spread),)), ""


def _clock_step(offset, limit, crossings):
    """A finite-difference step from ``offset`` that keeps shifted and unshifted scans in the same order."""
    if crossings is None or crossings.size == 0:
        return limit
    above = crossings[crossings > offset]
    below = crossings[crossings < offset]
    plus = float(above.min() - offset) if above.size else inf
    minus = float(offset - below.max()) if below.size else inf
    if minus > plus and plus < 2 * limit:
        step = -min(limit, 0.5 * minus)
    else:
        step = min(limit, 0.5 * plus)
    return step if abs(step) >= 1e-5 else limit


def _fit_offset(attempt, base, places, steps, longest=None, crossings=None):
    """The offset that leaves the smallest misses in ``places``, by least squares, with its 95% range.

    ``longest`` is the largest clock offset to try. ``crossings`` holds the clock offsets where shifted and unshifted
    scans swap. The finite-difference slopes are measured again when the offset moves far and before stopping. A size
    is returned only when the fit has settled on it.
    """
    slopes: dict = {}
    used: list = []
    size, here, far = np.zeros(len(steps)), base, True
    for _ in range(OFFSET_STEPS):
        # Refresh slopes on the first pass, after a large move, or before stopping if stale. Also for a linear model:
        # its slopes change when detections change tracks.
        fresh = far
        if fresh:
            actual = [_clock_step(float(size[0]), float(steps[0]), crossings)] if longest is not None else list(steps)
            unit = np.diag(actual)
            near = [attempt(tuple(size + step)) for step in unit]
            used = [p for p in places if p in here and all(p in run for run in near)]
            if len(used) < MIN_UPDATES:
                return None, "the changed tracker lost its tracks"
            slopes = {
                p: np.column_stack([(run[p].miss - here[p].miss) / h for run, h in zip(near, actual)]) for p in used
            }
        normal, right = np.zeros((len(steps), len(steps))), np.zeros(len(steps))
        chi2_fit, dof = 0.0, 0
        for p in used:
            if p in here:
                weighted = np.linalg.solve(here[p].covar, slopes[p]).T
                normal += weighted @ slopes[p]
                right += weighted @ here[p].miss
                chi2_fit += here[p].nis
                dof += here[p].miss.size
        if not np.linalg.cond(normal) < 1e12:
            return None, "the scans do not settle its size"
        raw_se = np.sqrt(np.diag(np.linalg.inv(normal)))
        df = dof - len(steps)
        # Quasi-likelihood overdispersion floor with Student-t quantile: exact model keeps its covariance, while
        # unmodeled residual scatter (e.g. slight mismatch) widens the range from the data.
        if df > 0:
            scale = max(1.0, chi2_fit / df)
            crit = float(student_t.ppf(0.975, df))
        else:
            scale, crit = 1.0, 1.96
        spread = crit * np.sqrt(scale) * raw_se
        step_spread = 1.96 * raw_se
        change = -np.linalg.solve(normal, right)
        size = size + change
        if longest is not None and abs(size[0]) > longest:
            return None, "the scans do not settle its size"
        if np.all(np.abs(change) < step_spread / 10):
            if fresh:
                break
            far = True
        else:
            far = bool(np.any(np.abs(change) > step_spread / 2))
        here = attempt(tuple(size))
        if not here:
            return None, "the changed tracker fails"
    else:
        return None, "the scans do not settle its size"  # Part way there, or going round, is not a size.
    return tuple(tuple(float(x) for x in part) for part in (size, size - spread, size + spread)), ""


def _with_model(detection, model):
    """The detection, or a copy that names the updater's model when it has none, so a change can reach that model."""
    model = model_of(detection, model)
    if model is None or getattr(detection, "measurement_model", None) is not None:
        return detection
    out = copy(detection)
    out.measurement_model = model
    return out


def _record(detector, truths):
    """Read the detector once. A simulator only knows its present targets, so keep every path it had."""
    paths: dict = {}
    scans = []
    for stamp, scan in detector:
        # Stable places also fix the order of sums and the first covariance used for offset steps.
        ordered = sorted(scan, key=lambda d: (repr(_sensor(d)), tuple(np.asarray(d.state_vector, dtype=float).ravel())))
        scans.append((stamp, ordered))
        if isinstance(truths, GroundTruthReader):
            paths.update((id(p), p) for p in truths.groundtruth_paths)
    if isinstance(truths, GroundTruthReader):
        return scans, list(paths.values())
    return scans, truths if truths is None or callable(truths) else tuple(truths)


@dataclass
class Fix:
    """What try_fix() found. ``print(fix)`` gives a summary."""

    #: "turn", "offset", "bearing", "range", "clock" or "noise", or None without an alert that has a known cause.
    cause: str | None
    #: "this fix explains it", "it only hides it" or "can't tell".
    verdict: str
    reason: str
    #: The scores of the whole run without and with the change. ``after`` is None if no change was made.
    before: Score
    after: Score | None = None
    #: The suggested change with its size, and the other changes it was compared with.
    change: Candidate | None = None
    rivals: list[Candidate] = field(default_factory=list)
    #: NIS over its DOF without a change, on the scans that were not used for the size.
    unchanged: Consistency = field(default_factory=lambda: Consistency.of(0, 0, 0))
    #: RMS position error in metres on the stretch with the alert, without and with the change. NaN without truth.
    errors: tuple = (nan, nan)
    #: Over the track-scans of the whole run where both runs used the same detection: how many there are, the position
    #: uncertainty claimed without and with the change (one standard deviation, RMS, in metres), and the RMS position
    #: error of those with truth, likewise. NaN where there is nothing to count. Empty when no change was made.
    matched: tuple = ()
    #: The first and last scan of the stretch with the alert, and the ``sensor_id`` concerned.
    scans: tuple = ()
    sensor: Any = None
    #: Whether every change was tried, because the viewer named no cause for the alert.
    searched: bool = False
    _tracks: tuple = field(default=(), repr=False)
    _places: tuple = field(default=(), repr=False)  # The detections that the size was fitted on, and the others
    _used: float = field(default=nan, repr=False)  # The share of the others that the changed tracker used

    @property
    def replays(self):
        """Both runs: ``before, after = fix.replays``, then ``monitor(before, compare=after)``."""
        if len(self._tracks) < 2:
            raise ValueError("There is no second run to show, because no change was made")
        return tuple(_Rerun(times, tracks) for times, tracks in self._tracks)

    def __str__(self):
        cause = f"likely cause '{self.cause}'" if self.cause else "no likely cause"
        if self.cause and self.searched:
            cause = f"cause '{self.cause}' found by trying each change, not named by the viewer"
        lines = [f"{self.before.name}, {cause}: {self.verdict}", f"  {self.reason}"]
        lines.append("  How often this check is right was measured on simulated data only.")
        rows = [
            ("NIS/DOF", lambda s: f"{s.nis.ratio:.2f} {s.nis.verdict}"),
            ("Alerts", lambda s: f"{s.alert_rate:.1%}"),
            ("Position error", lambda s: f"{s.rmse:.3g} m"),
            ("NEES/dimension", lambda s: f"{s.nees:.2f}"),
            ("GOSPA", lambda s: f"{s.gospa:.4g} m"),
        ]
        runs = [self.before] if self.after is None else [self.before, self.after]
        lines.append(f"  {'Whole run':18} " + "".join(f"{h:22}" for h in ("before", "after")[: len(runs)]).rstrip())
        for name, show in rows:
            if "nan" not in show(self.before):
                lines.append(f"  {name:18} " + "".join(f"{show(run):22}" for run in runs).rstrip())
        if self.matched:
            lines += _claims(*self.matched)
        if self.change is not None:
            sensor = "" if self.sensor is None else f" of sensor {self.sensor}"
            lines.append(
                f"  Scans {self.scans[0]} to {self.scans[1]}{sensor}, every other one, not used for the sizes:"
            )
            tried = [Candidate("none", gain=0.0, nis=self.unchanged), self.change, *self.rivals]
            lines += [f"  {c}".rstrip() for c in tried]
            if self.change.note:
                lines.append(f"  {self.change.note}")
        return "\n".join(lines)


def _claims(count, before, after, error_before, error_after):
    """What the report says about the claimed position uncertainty."""
    if not count:
        return ["  The claimed position uncertainty can't be compared: no detection was used by a track in both runs."]
    lines = [
        f"  Claimed position uncertainty: {before:.3g} m before, {after:.3g} m after (one standard deviation, over the "
        f"{count} {'track-scan' if count == 1 else 'track-scans'} where both runs used the same detection)."
    ]
    if isnan(error_before):
        lines.append("  There is no truth to compare it with, so these figures don't show which run is closer.")
    else:
        lines.append(f"  Position error on those with truth: {error_before:.3g} m before, {error_after:.3g} m after.")
    return lines


def _matched(before, after):
    """The numbers for _claims(). Each run is its frames, its scored updates and where each detection came from."""

    def rows(frames, updates, index):
        found = {}
        for entry in updates:
            key, detection = entry[1], entry[5]
            if (place := index.get(id(detection))) is not None:
                frame = frames[place[0]]
                for row, truth in zip(frame.tracks, frame.truth or [None] * len(frame.tracks)):
                    if row.id == key:
                        found[place] = row, truth
        return found

    one, two = rows(*before), rows(*after)
    pairs = [(one[place], two[place]) for place in sorted(one.keys() & two.keys())]
    true = [pair for pair in pairs if all(truth is not None for _, truth in pair)]

    def rms(values):
        return sqrt(sum(values) / len(values)) if values else nan

    def variance(row):
        # A tracker in two dimensions has a height variance of 1 m2 that only the viewer needs.
        return row.cov[0] + row.cov[3] + (row.cov[5] if row.state_dim == 6 else 0.0)

    claimed = (rms([variance(pair[i][0]) for pair in pairs]) for i in (0, 1))
    errors = (rms([sum((pair[i][0].mean[k] - pair[i][1][k]) ** 2 for k in (0, 2, 4)) for pair in true]) for i in (0, 1))
    return (len(pairs), *claimed, *errors)


class _Rerun(Replay):
    """A replay with the scans of the run, also those without a track."""

    def __init__(self, times, tracks):
        super().__init__(tracks)
        self.times = list(times)


def _score(tracker, settings):
    """Score one run and keep what it saw."""
    log_: tuple[list, list] = ([], [])
    kept: dict = {}
    from .reader import decode_message

    info, packets = _source(**{**settings, "tracker": _watched(tracker, kept)}, updates=log_)
    frames = [decode_message(packet) for packet, *_ in packets]
    result = _side(settings["name"], frames, log_[0], info.get("labels"))
    return result, frames, log_[0], list(kept.values())


def _alerts(frames):
    """The scan and track of every overconfidence alert."""
    return [
        (i, row.id) for i, frame in enumerate(frames) for row in frame.tracks if row.flags & 1 and not row.flags & 2
    ]


def _alert(frames, updates, index, cause, wanted=()):
    """The cause to look at, its sensor, and the scans and detections of the stretch with its alert.

    ``wanted`` holds a sensor to look at instead of the one that the alert starts with.
    """
    codes = {code: name for name, group in CAUSES.items() for code in group}
    named: list = []
    alerts = _alerts(frames)
    for i, frame in enumerate(frames):
        found = (frame.blocks or {}).get("diag", bytes(len(frame.tracks)))
        for row, code in zip(frame.tracks, found):
            if row.flags & 1 and not row.flags & 2 and code in codes and cause in (None, codes[code]):
                named.append((i, row.id, codes[code]))
    if not named and (cause is None or not alerts):
        return None
    if named:
        names = [n[2] for n in named]
        cause = max(CAUSES, key=names.count)
        flagged = [n[:2] for n in named if n[2] == cause]
    else:
        flagged = alerts
    # One stretch has no more than a full window without an alert. Take the one with the most.
    stretches: list = []
    for item in flagged:
        if not stretches or item[0] > stretches[-1][-1][0] + EPISODE:
            stretches.append([])
        stretches[-1].append(item)
    flagged = max(stretches, key=len)
    where = {}
    for _, key, nis, _, sensor, measurement in updates:
        if (place := index.get(id(measurement))) is not None:
            where[place] = key, sensor, nis
    # Keep the longest look-back in scans, then the earliest proposed onset. Neither depends on
    # track IDs or on how well a change scores. Break remaining sensor ties by label.
    first = flagged[0][0]
    windows: dict = {k: [] for i, k in flagged if i == first}
    for p in sorted(where):
        key = where[p][0]
        if p[0] <= first and key in windows:
            windows[key].append(p)
    choices = []
    for history in windows.values():
        if window := history[-10:]:
            start = next((p[0] for p in window if where[p][2] > 3.5**2), window[0][0])
            choices.append((window[0][0], start, where[window[-1]][1]))
    if not choices:
        return None
    begin, start, sensor = min(choices, key=lambda c: (c[0], c[1], repr(c[2])))
    sensor = wanted[0] if wanted else sensor
    keys = {k for _, k in flagged}
    if cause == "turn":
        mine = [p for p in sorted(where) if where[p][0] in keys]
    else:
        mine = [p for p in sorted(where) if where[p][1] == sensor]
        keys = {where[p][0] for p in mine}
    last = first
    for i, k in alerts:
        if k in keys and last < i <= last + EPISODE:
            last = i
    places = [p for p in mine if begin <= p[0] <= last]
    if not places:  # The sensor that is wanted saw nothing there.
        return None
    total: dict = {}
    for p in places:
        total[p[0]] = total.get(p[0], 0.0) + where[p][2]
    return cause, sensor, (begin, last), (start, max(total, key=lambda i: total[i])), places


def _named(tracker, scans):
    """The scans with the updater's model on each detection without one, unless that changes what the tracker does.

    It does when another part of the tracker, such as its initiator, reads those detections with a different model.
    """
    model = default_model(tracker)
    named = [(stamp, [_with_model(d, model) for d in scan]) for stamp, scan in scans]
    if all(a is b for (_, old), (_, new) in zip(scans, named) for a, b in zip(old, new)):
        return scans
    before, after = (Bench(tracker, s).run() for s in (scans, named))
    same = before.keys() == after.keys() and all(np.isclose(before[p].nis, after[p].nis) for p in before)
    return named if same else scans


class _Study:
    """One tracker on one recording, and the runs with each change, for one or more causes."""

    def __init__(self, tracker, truths, options):
        if options.get("compare") is not None:
            raise ValueError("try_fix() changes one tracker. Call it once for each")
        if getattr(tracker, "detector", None) is None:
            raise TypeError("try_fix() needs a tracker with a detector, such as a MultiTargetTracker")
        ran = any(isinstance(s, Update) for t in getattr(tracker, "tracks", None) or () for s in t.states)
        if ran or getattr(tracker, "detector_iter", None) is not None:
            raise ValueError(
                "This tracker has already run. Make a new one, with a detector that starts at the first scan"
            )
        self.settings = _settings(tracker, truths=truths, **{**options, "extensions": True})
        try:
            pristine = deepcopy(tracker, {id(tracker.detector): tracker.detector})
        except TypeError as error:
            raise TypeError(f"try_fix() reruns copies of the tracker, and this one can't be copied: {error}") from error
        scans, self.settings["truths"] = _record(tracker.detector, self.settings["truths"])
        if not scans:
            raise ValueError("The detector has no scans. If it was read before, make a new one or pass a recorded list")
        scans = _named(pristine, scans)
        self.bench = Bench(pristine, scans)
        original = self.bench.build()
        self.index = original.detector.index
        self.before, self.frames, self.updates, self.tracks = _score(original, self.settings)
        if len(self.frames) != len(scans):
            raise ValueError("try_fix() needs a tracker that yields once for each scan of its detector")
        self.times = [stamp for stamp, _ in scans]
        self.sensors = _sensors(scans)
        self.base = _seen(self.tracks, self.index)
        self.runs: dict = {}
        self.fits: dict = {}

    def attempt(self, change, end):
        key = change, end
        if key not in self.runs:
            self.runs[key] = self.bench.run(change, end)
        return self.runs[key]

    def candidate(self, kind, sensor, starts, end, fitted, judged):
        """Fit one change on some detections and see what it does to the others."""
        key = kind, sensor, starts, end, fitted
        if key not in self.fits:
            tried = [
                self._candidate(kind, sensor, start, end, fitted, judged)
                for start in ((0,) if kind in FACTORS else self._starts(kind, starts))
            ]
            self.fits[key] = max(tried, key=lambda t: t[2])
        return self.fits[key]

    def _starts(self, kind, starts):
        # Beside other sensors, a clock that is off from the first scan shows as well.
        return sorted({*starts, 0} if kind == "clock" and len(self.sensors) > 1 else set(starts))

    def _rescore(self, change):
        """Score the whole run with a change."""
        tracker = self.bench.build(change)
        if change.kind != "clock":
            return (*_score(tracker, self.settings), tracker.detector.index)
        kept: dict = {}
        for _ in _watched(tracker, kept):
            pass
        tracks = [_carried(t, tracker.detector, self.times, self.settings["mapping"]) for t in kept.values()]
        return (*_score(_Rerun(self.times, tracks), self.settings), tracker.detector.index)

    def _candidate(self, kind, sensor, start, end, fitted, judged):
        base = self.base

        def attempt(size):
            return self.attempt(Change(kind, size, sensor, start), end)

        models: list[Any] = [
            getattr(self.bench.scans[i][1][j], "measurement_model", None) for i, j in (*fitted, *judged)
        ]
        mapping = self.settings["mapping"]
        axes = tuple(mapping[::2]) if mapping else (0, 2, 4)
        if kind == "everything" and not 0 < _nis(base, fitted).ratio < inf:
            size, problem = None, "needs detections that miss their predictions"
        elif kind == "everything":
            factor = _nis(base, fitted).ratio
            root = sqrt(factor)
            run = {
                p: s._replace(
                    white=s.white / root,
                    nis=s.nis / factor,
                    log_likelihood=s.log_likelihood + (s.nis * (1 - 1 / factor) - s.miss.size * log(factor)) / 2,
                )
                for p, s in base.items()
            }
            spread = exp(1.96 * sqrt(2 / sum(base[p].miss.size for p in fitted)))
            size, problem = ((factor,), (factor / spread,), (factor * spread,)), ""
        elif kind in FACTORS:
            size, problem = _fit_factor(attempt, base, fitted)
        elif kind == "clock":
            mixed = any(
                len({_sensor(d) for d in scan}) > 1 and any(_sensor(d) == sensor for d in scan)
                for _, scan in self.bench.scans
            )
            if mixed:
                size, problem = None, "needs scans with detections from one sensor"
            else:
                times = self.times[:end]
                gap = float(np.median([(b - a).total_seconds() for a, b in zip(times, times[1:])]))
                longest = (times[-1] - times[0]).total_seconds()
                alone = self.sensors == {sensor}
                shifted = [
                    t
                    for i, (t, scan) in enumerate(self.bench.scans[:end])
                    if i >= start and (alone or any(_sensor(d) == sensor for d in scan))
                ]
                fixed = [
                    t
                    for i, (t, scan) in enumerate(self.bench.scans[:end])
                    if not (i >= start and (alone or any(_sensor(d) == sensor for d in scan)))
                ]
                crossings = np.array([(s - u).total_seconds() for s in shifted for u in fixed], dtype=float)
                size, problem = _fit_offset(
                    attempt,
                    base,
                    fitted,
                    [max(gap * CLOCK_NUDGE, 1e-3)],
                    longest,
                    crossings,
                )
        elif kind != "shift" and not all(type(m) in RADARS for m in models):
            size, problem = None, "needs a range and bearing sensor"
        elif not all(type(m) in (LinearGaussian, *RADARS) and tuple(m.mapping[:2]) == axes[:2] for m in models):
            size, problem = None, "needs a position or a range and bearing sensor"
        else:
            # Start with one standard deviation. A radar's range has that in metres, as a shift needs.
            sd = np.sqrt(np.diag(base[fitted[0]].covar))
            east = sd[-1] if type(models[0]) in RADARS else sd[0]
            steps = {"bearing": sd[-2:-1], "range": sd[-1:], "shift": [east, east]}[kind]
            size, problem = _fit_offset(attempt, base, fitted, steps)
        if size and kind != "everything":
            run = attempt(size[0])
            problem = "" if run else "the changed tracker fails"
        if problem or not size:
            return Candidate(kind, problem=problem), 0.0, -inf
        gain = _total(run, base, judged) - _total(base, base, judged)
        both = sorted((*fitted, *judged))
        found = Candidate(kind, *size, gain, _nis(run, judged), _pattern(run, both), _peak(run, both), start=start)
        if kind in FACTORS:
            found.level = nan
        return found, sum(p in run for p in judged) / len(judged), _total(run, base, fitted)

    def _twin(self, change, sensor, end, judged, both):
        """The clock offset that does the same as a shared offset for targets on one course at one speed, or the reverse.

        The two are fitted apart, and a tracker that loses its tracks can spoil one of the fits.
        """
        run = self.attempt(Change(change.kind, change.size, sensor, change.start), end)
        speeds = list((self.settings["mapping"] or range(4))[1:4:2])
        course = np.mean([run[p].state[speeds] for p in both if p in run], axis=0)
        kind, span = "clock", (self.times[end - 1] - self.times[0]).total_seconds()
        if change.kind == "clock":
            kind, bounds = "shift", [-course * t for t in (change.size[0], change.low[0], change.high[0])]
        elif abs(course @ change.size) < span * (course @ course):
            bounds = [np.array([-(course @ s) / (course @ course)]) for s in (change.size, change.low, change.high)]
        else:
            return None  # Nobody moves that way, or not fast enough.
        size, low, high = (tuple(float(x) for x in b) for b in (bounds[0], np.min(bounds, 0), np.max(bounds, 0)))
        if not (run := self.attempt(Change(kind, size, sensor, change.start), end)):
            return None
        gain = _total(run, self.base, judged) - _total(self.base, self.base, judged)
        return Candidate(
            kind, size, low, high, gain, _nis(run, judged), _pattern(run, both), _peak(run, both), change.start
        )

    def judge(self, cause):
        """The Fix for the cause that was asked for, or for the one the viewer names most."""
        result = self._weigh(cause)
        if result.cause is None and _alerts(self.frames):
            return self.search()
        result = self._settle_clock(self._settle(result))
        if result.verdict == EXPLAINS and result.cause in ("clock", "offset"):
            if cause is None and not self._clear(result):
                result.verdict = UNSURE
                result.reason = f"The viewer names this cause, but another change fits nearly as well as the {NAMES[result.change.kind]}."
            else:
                self._doubt(result, asked=cause is not None)
        if cause is None and result.cause is not None and result.verdict != EXPLAINS:
            found = self.search(result.cause)
            if found.verdict == EXPLAINS:
                return found
        return result

    def search(self, named=None):
        """The Fix for an alert whose cause the viewer doesn't name: the one change that beats all others clearly.

        ``named`` is what the viewer named, when that was tried and not confirmed.
        """
        start = f"The viewer names {named!r}, which fails" if named else "The viewer names no cause for this alert"
        start += ", so each change was tried. "
        passed = []
        for cause in CAUSES:
            result = self._weigh(cause)
            # Most changes fall here, before the whole run is scored again.
            if result.change is not None and _lead(result) >= MARGIN:
                result = self._settle(result)
            result = self._settle_clock(result)
            if result.verdict == EXPLAINS:
                passed.append(result)
        if len(passed) == 1 and self._clear(passed[0]):
            result = passed[0]
            result.searched = True
            self._doubt(result)
            result.reason = start + result.reason
            return result
        if len(passed) > 1:
            start += f"More than one passes: {', '.join(r.cause for r in passed)}."
        else:
            start += "None is clearly better than all the others."
        return Fix(None, UNSURE, start, self.before, _tracks=((self.times, self.tracks),), searched=True)

    def _clear(self, result):
        """Whether a change that nobody asked about leads by enough, if need be with the two halves of the scans swapped.

        Half of the scans can be too few for a real fault, most of all when its first scan is among those that the
        size is fitted on. The change must then pass on both halves, and lead by TWICE on the two together.
        """
        if _lead(result) >= CLEAR:
            return True
        other = self._settle(self._weigh(result.cause, (result.sensor,), swap=True))
        if other.verdict != EXPLAINS or _lead(other) < MARGIN or other.change.kind != result.change.kind:
            return False
        one, two = ({c.kind: c for c in (r.change, *_ties(r))} for r in (result, other))
        if one.keys() != two.keys():  # A rival that fits on one half only can't be compared.
            return False
        kind = result.change.kind
        gains = {k: one[k].gain + two[k].gain for k in one}
        if gains.pop(kind) - max([0.0, *gains.values()]) < TWICE:
            return False
        return result.cause not in ("clock", "offset") or self._apart(other) >= ALIKE

    def _settle_clock(self, result):
        """Try a clock offset on the other sensors, when it is not confirmed on this one and truth can tell.

        The first scan that a wrong clock spoils can be the next one of a sensor whose clock is right.
        """
        if result.cause == "clock" and result.verdict != EXPLAINS and self.settings["truths"] is not None:
            for sensor in sorted(self.sensors - {result.sensor}, key=repr):
                other = self._settle(self._weigh("clock", (sensor,)))
                if other.verdict == EXPLAINS and other.errors[1] < other.errors[0]:
                    return other
        return result

    def _doubt(self, result, asked=False):
        """Take back a clock or shared offset when the scans can't tell what is off.

        Someone who asks about a clock knows of it, so that answer only says that the offset is relative.
        """
        if result.cause not in ("clock", "offset"):
            return
        if self._apart(result) < ALIKE:
            result.verdict = UNSURE
            result.reason = (
                "A clock offset and a shared offset do nearly the same to these targets. Targets on other courses or "
                "at other speeds would tell them apart."
            )
        elif result.cause == "clock" and not asked and len(self.sensors) > 1 and isnan(sum(result.errors)):
            result.verdict = UNSURE
            result.reason = (
                "A clock offset fits best, but without truth the scans can't tell which sensor's clock is off."
            )

    def _apart(self, result):
        """The part of a shared offset that no clock offset can copy, or the reverse: 0 is a full copy and 1 is none."""
        change = Change(result.change.kind, result.change.size, result.sensor, result.change.start)
        run = self.attempt(change, result.scans[1] + 1)
        speeds = list((self.settings["mapping"] or range(4))[1:4:2])
        tracks: dict = {}
        for place in sorted(p for half in result._places for p in half if p in run):
            tracks.setdefault(run[place].track, []).append(run[place].state[speeds])
        ways = np.array([np.mean(states, axis=0) for states in tracks.values()])
        weights = np.array([len(states) for states in tracks.values()], dtype=float)
        weights /= weights.sum()
        power = float(weights @ (ways**2).sum(axis=1))
        if not power:
            return 1.0  # A clock offset does nothing to targets that stand still.
        if change.kind == "clock":
            return sqrt(float(weights @ ((ways - weights @ ways) ** 2).sum(axis=1)) / power)
        size = np.array(change.size)
        left = size - ways * (float(weights @ (ways @ size)) / power)
        return sqrt(float(weights @ (left**2).sum(axis=1)) / float(size @ size))

    def _weigh(self, cause, wanted=(), swap=False):
        """Fit the change for a cause and its rivals. A result without a change has no scans to judge one on.

        ``wanted`` is as for _alert(). With ``swap`` the size is fitted on the scans that otherwise judge it.
        """
        reason = "The run has no alert with a known cause." if cause is None else "The run has no alert."
        result = Fix(cause, UNSURE, reason, self.before, _tracks=((self.times, self.tracks),))
        found = _alert(self.frames, self.updates, self.index, cause, wanted)
        if found is None:
            return result
        result.cause, result.sensor, result.scans, starts, places = found
        places = [p for p in places if p in self.base]
        ranks = {scan: i for i, scan in enumerate(sorted({p[0] for p in places}))}
        fitted, judged = (tuple(p for p in places if ranks[p[0]] % 2 == half) for half in ((1, 0) if swap else (0, 1)))
        result._places = fitted, judged
        result.unchanged = _nis(self.base, judged)
        if min(len(fitted), len(judged)) < MIN_UPDATES:
            result.reason = "The stretch with the alert has too few scored updates to fit a size and judge it."
            return result
        where = result.sensor, starts, result.scans[1] + 1, fitted, judged
        kinds = ("measurement", "process", "bearing", "range", "shift", "clock", "everything")
        result.change, result._used, _ = self.candidate(CHANGES[result.cause], *where)
        result.rivals = [self.candidate(kind, *where)[0] for kind in kinds if kind != result.change.kind]
        for i, rival in enumerate(result.rivals):
            # Not for a kind that the sensor or its scans rule out.
            if {rival.kind, result.change.kind} == {"clock", "shift"} and "needs" not in rival.problem:
                if not result.change.problem:
                    both = tuple(sorted((*fitted, *judged)))
                    twin = self._twin(result.change, result.sensor, result.scans[1] + 1, judged, both)
                    if twin is not None and (rival.problem or twin.gain > rival.gain):
                        result.rivals[i] = twin
        return result

    def _settle(self, result):
        """Score the whole run with the change and give the verdict."""
        if result.change is None:
            return result
        if result.change.problem:
            result.reason = f"The size of the change can't be estimated: {result.change.problem}."
            return result
        change = Change(result.change.kind, result.change.size, result.sensor, result.change.start)
        if ("after", change) not in self.runs:
            try:
                self.runs["after", change] = self._rescore(change)
            except FAILURES as error:
                self.runs["after", change] = error
        if isinstance(self.runs["after", change], Exception):
            result.reason = f"The changed tracker fails later in the run: {self.runs['after', change]}"
            return result
        used, (fitted, judged) = result._used, result._places
        result.after, frames, updates, tracks, index = self.runs["after", change]
        result.matched = _matched((self.frames, self.updates, self.index), (frames, updates, index))
        first, last = result.scans
        result.errors = tuple(_side("", part[first : last + 1], [], None).rmse for part in (self.frames, frames))
        result._tracks = (*result._tracks, (self.times, tracks))
        # The size was fitted to a finite number of misses, which widens the range of the others.
        dof, spent = (sum(self.base[p].miss.size for p in part) for part in (judged, fitted))
        stays = result.change.nis.ratio > f.ppf(0.975, dof, spent)
        result.verdict, result.reason = _judge(result, used, stays)
        if result.verdict == EXPLAINS and change.kind == "clock" and len(self.sensors) > 1:
            result.reason += " It is relative to the other sensors, and theirs could be the clocks that are off."
        # The verdict rests on all these scans together, and the viewer's alert on up to ten updates of one track.
        if result.verdict == EXPLAINS and (left := len({i for i, _ in _alerts(frames) if first <= i <= last})):
            span = last - first + 1
            where = "this 1 scan" if span == 1 else f"these {span} scans"
            result.reason += f" An alert is left on {left} of {where}."
        return result


def try_fix(tracker, truths=None, *, cause=None, **options):
    """Rerun a tracker with the change its overconfidence alert suggests, and say whether that explains the alert.

    ``tracker`` is a new one with a ``detector``, as for ``monitor(compare=)``. The detector is read once and its
    scans are kept. The tracker itself never runs: every run is a copy of it on copies of those detections.

    The cause is the one that the viewer names most often. When there is an alert and it names none, each change is tried
    and the result says so (``fix.searched``). It then needs a larger lead over all the others. Or pass ``cause``:
    "turn" (more process noise), "offset", "bearing" or "range" (the offset is taken off the detections from the scan
    where it starts), "clock" (the same for their timestamps) or "noise" (more measurement noise). The size is fitted on
    every other scan of the stretch with the alert. The scans in between judge it against no change, the other changes,
    and simply claiming more uncertainty everywhere.

    Takes the options of ``monitor()`` that describe the run, except ``compare``. Returns a Fix.
    """
    if cause is not None and cause not in CAUSES:
        raise ValueError(f"cause must be one of {', '.join(CAUSES)}")
    study = _Study(tracker, truths, options)
    result = study.judge(cause)
    if result.verdict == EXPLAINS and result.change.kind in HELD:
        _refine(study, result)
    return result


def _refine(study, result):
    """Give a confirmed noise factor its size and range from the first bad scan on. The verdict is settled by now."""
    old = result.change
    try:
        size, low, high = _noise_range(study, result)
        # The method was tried with one sensor only.
        level = HELD[old.kind] if len(study.sensors) == 1 else nan
        new = replace(old, size=(size,), low=(low,), high=(high,), level=level, rerun=old.size[0])
    except _NoRange as why:
        new = replace(old, low=(nan,), high=(nan,), no_range=str(why))
    result.reason = result.reason.replace(old.text, new.text)
    result.change = new


def _noise_range(study, result):
    """The noise factor and its range, when the noise changed at an unknown scan before the alert.

    Each rerun has the factor from one scan on. Its likelihood counts every detection: those the tracks used under
    their predictions, and the others as clutter that is spread evenly. The range holds each factor that some first
    bad scan makes likely enough, in a 95% likelihood ratio region for the two together.
    """
    scans, change = study.bench.scans, result.change
    begin, end = max(0, result.scans[0] - EPISODE), result.scans[1] + 1
    first = min(
        i
        for i, frame in enumerate(study.frames)
        for row in frame.tracks
        if row.flags & 1 and not row.flags & 2 and i >= result.scans[0]
    )
    seen = [np.asarray(d.state_vector, dtype=float).ravel() for _, scan in scans for d in scan]
    if len({z.size for z in seen}) != 1:
        raise _NoRange("the detections are of different kinds")
    area = float(np.prod(np.ptp(seen, axis=0)))
    if not (isfinite(area) and area > 0):
        raise _NoRange("the detections don't cover an area")
    counts = np.array([len(scan) for _, scan in scans])
    table: dict = {}
    until = monotonic() + MOST_SECONDS

    def fit(start, x):
        key = start, round(x, 6)
        if key not in table:
            if len(table) >= MOST_RERUNS:
                raise _NoRange("it takes too many reruns to work out")
            run = study.bench.run(Change(change.kind, (exp(x),), result.sensor, start), until=until)
            if not run:
                raise _NoRange("the tracker fails with some of the factors to compare")
            left, total = counts.copy(), 0.0
            for (scan, _), one in sorted(run.items()):
                left[scan] -= 1
                total += one.log_likelihood if begin <= scan < end else 0.0
            table[key] = total + float(left[begin:end].sum()) * log(max(float(left.sum()), 0.5) / len(scans) / area)
            if not isfinite(table[key]):
                raise _NoRange("the likelihood of some factors is not a number")
        return table[key]

    step, starts, x = 1.0 if change.kind == "process" else 0.6, range(begin, first + 1), log(change.size[0])
    likely = max(starts, key=lambda s: fit(s, x))
    while (better := max((x - step / 2, x, x + step / 2), key=lambda v: fit(likely, v))) != x:
        x = better
    top = max(fit(s, x) for s in starts)
    near = [s for s in starts if fit(s, x) > top - 5]
    grid = [x + step * j for j in (-2, -1, 0, 1, 2)]
    while True:  # Until both ends are well outside the range. MOST_RERUNS ends this for a range without an end.
        fits = np.array([[fit(s, v) for v in grid] for s in near])
        enough = fits.max() - JOINT / 2 - 1
        if fits[:, 0].max() > enough:
            grid.insert(0, grid[0] - step)
        elif fits[:, -1].max() > enough:
            grid.append(grid[-1] + step)
        else:
            break
    fine = np.linspace(grid[0], grid[-1], 800)
    profile = np.max([CubicSpline(grid, row)(fine) for row in fits], axis=0)
    inside = np.flatnonzero(profile > profile.max() - JOINT / 2)
    return exp(fine[int(np.argmax(profile))]), exp(fine[inside[0]]), exp(fine[inside[-1]])


def _lead(result):
    """How much better a change predicts the scans that judge it than no change and than its best rival."""
    fix = result.change
    if fix.problem:
        return -inf
    return fix.gain - max([0.0, *(r.gain for r in _ties(result))])


def _ties(result):
    """The rivals that a change must beat. More measurement noise is a part of more noise everywhere."""
    both = "measurement", "everything"
    return [r for r in result.rivals if not r.problem and (result.change.kind, r.kind) != both]


def _judge(result, used, stays):
    fix, name = result.change, NAMES[result.change.kind]
    rivals = [r for r in result.rivals if not r.problem]
    best = max(rivals, key=lambda r: r.gain)
    tied = max(_ties(result), key=lambda r: r.gain, default=None)
    before, after = result.errors
    shift = next((r for r in result.rivals if r.kind == "shift"), None)
    if fix.kind == "clock" and shift is not None and shift.problem:
        return UNSURE, f"A clock offset can't be told from a shared offset here, which {shift.problem}."
    if (fix.low[0] <= 1) if fix.kind in FACTORS else all(low <= 0 <= high for low, high in zip(fix.low, fix.high)):
        return UNSURE, f"The {name} may not need a change: {fix.text}."
    if fix.gain < MARGIN:
        return UNSURE, f"The scans that were not used for the size don't show that the {name} needs this change."
    if stays:
        return UNSURE, f"The misses stay larger than the tracker claims with this change to the {name}."
    if used < 0.9:
        return UNSURE, f"The tracker loses detections with this change to the {name}."
    if best.gain > fix.gain + MARGIN:
        return (
            HIDES,
            f"The misses then match the claims, but a change to the {NAMES[best.kind]} fits the same scans better.",
        )
    if abs(fix.pattern) > PATTERN:
        return (
            HIDES,
            "The misses then match the claims, but each miss still helps to predict the next. Noise does not do that.",
        )
    if fix.peak < PEAK:
        return HIDES, "The misses then match the claims, but at least one miss is still far too large."
    if tied is not None and tied.gain > fix.gain - MARGIN:
        reason = f"A change to the {NAMES[tied.kind]} fits about as well."
        if {fix.kind, tied.kind} == {"clock", "shift"}:
            reason += " Targets on other courses or at other speeds would tell a clock from a shared offset."
        return UNSURE, reason
    if after > WORSE * before:
        return (
            UNSURE,
            f"The misses then match the claims, but the position error there grows from {before:.3g} to {after:.3g} m.",
        )
    reason = (
        f"With this change to the {name} the misses match the claims, and it fits better than the others: {fix.text}."
    )
    before, after = result.before.rmse, result.after.rmse
    if after > WORSE * before:
        reason += f" Over the whole run the position error grows from {before:.3g} to {after:.3g} m."
    return EXPLAINS, reason
