"""Judge a run, or many runs, without a viewer: is the filter as good as it says?"""

import struct
from collections import defaultdict
from dataclasses import dataclass, field, replace
from math import isfinite, nan, sqrt
from pathlib import Path

import numpy as np
from scipy.stats import chi2


@dataclass
class Consistency:
    """A normalised average error: 1 means the filter's uncertainty is right, 4 means its sigma is half of what it should be.

    ``low`` and ``high`` hold a correct filter 95% of the time.
    """

    count: int
    ratio: float
    low: float
    high: float

    @classmethod
    def of(cls, total, dof, count):
        if not count or not dof:
            return cls(0, nan, nan, nan)
        return cls(count, total / dof, float(chi2.ppf(0.025, dof) / dof), float(chi2.ppf(0.975, dof) / dof))

    @property
    def verdict(self):
        if not self.count or not isfinite(self.ratio):
            return "not scored"
        return "overconfident" if self.ratio > self.high else "too cautious" if self.ratio < self.low else "consistent"

    def __str__(self):
        if not self.count:
            return "not scored"
        return f"{self.ratio:.2f} (95% {self.low:.2f}-{self.high:.2f}, {self.count} updates): {self.verdict}"


@dataclass
class Score:
    """What score() found. ``print(score)`` gives a summary."""

    name: str
    scans: int = 0
    nis: Consistency = field(default_factory=lambda: Consistency.of(0, 0, 0))
    #: Share of scored track-scans with a high ANIS alert. About 0.05 for a correct filter.
    alert_rate: float = nan
    tracks: dict[str, Consistency] = field(default_factory=dict)
    #: By the ``sensor_id`` in the detections' metadata.
    sensors: dict = field(default_factory=dict)
    #: Mean NEES over its dimension. It has no interval for one run, because its errors are correlated in time.
    nees: float = nan
    rmse: float = nan
    gospa: float = nan
    missed: float = nan
    false: float = nan
    switches: int | None = None
    # Sums per scan, for monte_carlo()
    _nis: dict = field(default_factory=dict, repr=False)
    _nees: dict = field(default_factory=dict, repr=False)

    def __str__(self):
        lines = [f"{self.name}: {self.scans} scans, {len(self.tracks)} scored tracks", f"  NIS/DOF   {self.nis}"]
        if isfinite(self.alert_rate):
            lines.append(f"  Alerts    {self.alert_rate:.1%} of track-scans (a correct filter: about 5%)")
        if len(self.sensors) > 1:
            lines += [f"  Sensor {key}: {value}" for key, value in self.sensors.items()]
        odd = sorted((t for t in self.tracks.items() if t[1].verdict != "consistent"), key=lambda t: -t[1].ratio)
        lines += [f"  Track {key}: {value}" for key, value in odd[:5]]
        if len(odd) > 5:
            lines.append(f"  and {len(odd) - 5} more tracks outside their range")
        if isfinite(self.rmse):
            lines.append(f"  Truth     position error {self.rmse:.3g} m RMS, NEES/dimension {self.nees:.2f}")
        if isfinite(self.gospa):
            lines.append(
                f"  Scene     GOSPA {self.gospa:.4g} m, {self.missed:.2f} missed and {self.false:.2f} false per scan, "
                f"{self.switches} ID switches"
            )
        return "\n".join(lines)


def _sums(entries):
    total, dof = sum(e[2] for e in entries), sum(e[3] for e in entries)
    return Consistency.of(total, dof, len(entries))


def _side(name, frames, updates, labels):
    result = Score(name, scans=len(frames))
    tracks, sensors = defaultdict(list), defaultdict(list)
    by_scan: dict[float, list] = defaultdict(lambda: [0.0, 0])
    for entry in updates:
        time, key, value, dof, sensor, _ = entry
        tracks[labels.get(str(key), f"T-{key:02d}") if labels else f"T-{key:02d}"].append(entry)
        if sensor is not None:
            sensors[sensor].append(entry)
        cell = by_scan[time]
        cell[0] += value
        cell[1] += dof
    result.nis = _sums(updates)
    result.tracks = {k: _sums(v) for k, v in tracks.items()}
    result.sensors = {k: _sums(v) for k, v in sensors.items()}
    result._nis = {k: tuple(v) for k, v in by_scan.items()}
    rows = [row for frame in frames for row in frame.tracks if not row.flags & 6]
    if rows:
        result.alert_rate = sum(row.flags & 1 for row in rows) / len(rows)
    errors, total, dims = [], 0.0, 0
    for frame in frames:
        for row, truth in zip(frame.tracks, frame.truth or ()):
            if truth is None:
                continue
            errors.append(sum((row.mean[k] - truth[k]) ** 2 for k in (0, 2, 4)))
            if isfinite(row.nees):
                total, dims = total + row.nees, dims + row.state_dim
                old = result._nees.get(frame.time, (0.0, 0))
                result._nees[frame.time] = old[0] + row.nees, old[1] + row.state_dim
    if errors:
        result.rmse = sqrt(sum(errors) / len(errors))
        result.nees = total / dims if dims else nan
    scenes = [frame.scene for frame in frames if frame.scene]
    if scenes:
        result.gospa, result.missed, result.false = (
            float(np.mean([getattr(s, k) for s in scenes])) for k in ("gospa", "missed", "false")
        )
        result.switches = int(sum(s.switches for s in scenes))
    return result


def _recorded(path):
    """The Score of a recording, or a pair of them for a comparison."""
    from .reader import open_session
    from .viewer import read_recording

    try:
        frames, info = open_session(read_recording(path))
    except (KeyError, TypeError, IndexError, struct.error) as exc:
        raise ValueError(f"Invalid recording: {exc}") from exc
    names = info.get("filters") or [info.get("scenario") or Path(path).stem]

    def side(name, frames, labels):
        updates = [
            (frame.time, row.id, row.nis, row.dof, None, None)
            for frame in frames
            for row in frame.tracks
            if not row.flags & 6 and isfinite(row.nis)
        ]
        return _side(name, frames, updates, labels)

    if frames[0].pair:
        return tuple(
            side(names[i], [f.pair[i] for f in frames if f.pair], info.get(key))
            for i, key in enumerate(("labels", "compare_labels"))
        )
    if frames[0].sigma is not None:  # One run of two filters over the same tracks, such as the radar sample.
        other = [replace(f, tracks=f.sigma) for f in frames if f.sigma is not None]
        first, second = names[:2] if len(names) > 1 else (f"{names[0]} EKF", f"{names[0]} UKF")
        return side(first, frames, info.get("labels")), side(second, other, info.get("labels"))
    return side(names[0], frames, info.get("labels"))


def score(tracker, truths=None, **options):
    """Run a tracker to its end and return a Score, or a pair of them with ``compare=``.

    Takes the options of ``monitor()`` that describe the run. NIS needs no truth. With ``truths`` the score also has
    the position error, NEES, GOSPA, missed and false tracks and ID switches. For example, in a test:

        assert score(tracker).nis.verdict == "consistent"

    ``tracker`` may also be the path of a saved ``.ssr`` recording. A recording keeps the newest update of each
    track in a scan, as 32-bit numbers, and no ``sensor_id``, so there are no rows by sensor.
    """
    if isinstance(tracker, (str, Path)):
        if truths is not None or options:
            raise TypeError("A recording is scored as it was saved: pass only its path")
        return _recorded(tracker)
    from .monitor import _settings, _source
    from .reader import decode_message

    settings = _settings(tracker, truths=truths, **{**options, "extensions": True})
    logs: tuple[list, list] = ([], [])
    info, packets = _source(**settings, updates=logs)
    frames = [decode_message(packet) for packet, *_ in packets]
    if settings["compare"] is None:
        return _side(settings["name"], frames, logs[0], info.get("labels"))
    return tuple(
        _side(info["filters"][i], [f.pair[i] for f in frames if f.pair], logs[i], info.get(key))
        for i, key in enumerate(("labels", "compare_labels"))
    )


@dataclass
class MonteCarlo:
    """What monte_carlo() found. ``anis`` and ``anees`` have one row per scan time: seconds, ratio, low, high."""

    runs: list[Score]
    nis: Consistency
    anis: np.ndarray
    anees: np.ndarray

    @staticmethod
    def _inside(rows):
        return float(np.mean((rows[:, 1] >= rows[:, 2]) & (rows[:, 1] <= rows[:, 3]))) if len(rows) else nan

    @property
    def anis_inside(self):
        """Share of scans whose ANIS is in its 95% range."""
        return self._inside(self.anis)

    @property
    def anees_inside(self):
        """Share of scans whose ANEES is in its 95% range. NaN without truth."""
        return self._inside(self.anees)

    def __str__(self):
        lines = [f"{len(self.runs)} runs", f"  NIS/DOF   {self.nis}"]
        for name, rows, inside in (("ANIS", self.anis, self.anis_inside), ("ANEES", self.anees, self.anees_inside)):
            if len(rows):
                worst = rows[np.argmax(rows[:, 1])]
                lines.append(
                    f"  {name:<9} {inside:.0%} of scans in their 95% range, highest {worst[1]:.2f} at {worst[0]:g} s"
                )
        return "\n".join(lines)


def _pool(cells):
    sums: dict[float, list] = defaultdict(lambda: [0.0, 0])
    for cell in cells:
        for time, (total, dof) in cell.items():
            sums[round(time, 6)][0] += total
            sums[round(time, 6)][1] += dof
    rows = [(t, v / n, chi2.ppf(0.025, n) / n, chi2.ppf(0.975, n) / n) for t, (v, n) in sorted(sums.items()) if n]
    return np.array(rows, dtype=float).reshape(-1, 4)


def monte_carlo(make, runs=50, **options):
    """Score ``runs`` independent runs and test ANIS and ANEES at every scan time.

    ``make(seed)`` returns a fresh tracker, or ``(tracker, truths)``, for seeds 0, 1, 2 and so on. The seed must
    change the noise. This is the standard consistency test: averaged over runs, the errors at one time are
    independent, so the 95% range is exact for a correct linear filter.
    """
    if options.get("compare") is not None:
        raise ValueError("monte_carlo() scores one tracker. Call it once for each")
    results = []
    for seed in range(runs):
        made = make(seed)
        tracker, truths = made if isinstance(made, tuple) else (made, None)
        results.append(score(tracker, truths, **options))
    total, dof = (sum(cell[i] for r in results for cell in r._nis.values()) for i in (0, 1))
    pooled = Consistency.of(total, dof, sum(r.nis.count for r in results))
    return MonteCarlo(results, pooled, _pool(r._nis for r in results), _pool(r._nees for r in results))
