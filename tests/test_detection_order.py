"""Vary set order reproducibly by giving tracks and detections controlled hashes."""

import itertools
import random
from types import SimpleNamespace

import pytest
from stonesoup.types.detection import Detection
from stonesoup.types.track import Track

from scripts.check_fixes import CASES, HELD_OUT, scenario
from stonesoup_webgpu.fixing import EXPLAINS, _alert, _Study


class Ranked(Detection):
    """A detection whose place in a set is its rank."""

    __eq__ = object.__eq__

    def __hash__(self):
        return self.metadata["rank"]


@pytest.fixture(scope="module")
def fixes():
    """The same trial three times: in one order, in that order again, and with each scan shuffled."""

    def run(shuffle):
        count = itertools.count()  # A track's place in a set is the order in which it was first seen.
        patch.setattr(Track, "__hash__", lambda self: self.__dict__.setdefault("rank", next(count)))
        tracker, truths = scenario(700_307, HELD_OUT[1], **CASES["R low x4"][1])
        rng, scans = random.Random(1), []
        for stamp, scan in tracker.detector:
            scan = sorted(scan, key=lambda d: (d.metadata.get("target", 99), float(d.state_vector[0])))
            ranks = list(range(len(scan)))
            if shuffle:
                rng.shuffle(ranks)
            scans.append(
                (
                    stamp,
                    [
                        Ranked(d.state_vector, stamp, measurement_model=d.measurement_model, metadata={**d.metadata, "rank": r})
                        for d, r in zip(scan, ranks)
                    ],
                )
            )
        tracker.detector = scans
        return _Study(tracker, truths, dict(truth_gate=1e6)).judge("noise")

    with pytest.MonkeyPatch.context() as patch:
        yield run(False), run(False), run(True)


def gains(fix):
    return {c.kind: c.gain for c in (fix.change, *fix.rivals) if not c.problem}


def test_one_order_gives_one_set_of_scores_and_a_shuffle_keeps_the_verdict(fixes):
    first, again, shuffled = fixes
    assert gains(again) == pytest.approx(gains(first), abs=1e-6)
    assert first.verdict == again.verdict == shuffled.verdict == EXPLAINS
    assert shuffled.change.gain == pytest.approx(first.change.gain, abs=1e-6)


def test_the_order_of_detections_does_not_change_a_score(fixes):
    first, _, shuffled = fixes
    assert gains(shuffled) == pytest.approx(gains(first), abs=1e-6)


@pytest.mark.parametrize(("n", "seed"), [(1, 0), (2, 0), (4, 3)])
def test_simultaneous_alerts(monkeypatch, n, seed):
    # Known associations let us change track order independently of the detector.
    monkeypatch.setattr(Track, "__hash__", lambda t: t.rank)
    scores = []
    for shuffle in (0, 1, 2, 3):
        rng = random.Random(shuffle)
        tracker, truths = scenario(seed, HELD_OUT[0], n=n, shift=10)
        for rank, track in enumerate(rng.sample(tracker.live, n)):
            track.rank = rank
        for _, scan in tracker.detector:
            rng.shuffle(scan)
        study = _Study(tracker, truths, {})
        counts = [sum(bool(r.flags & 1 and not r.flags & 2) for r in f.tracks) for f in study.frames]
        assert not any(counts[:14]) and counts[14] == n
        fix = study.judge("offset")
        assert fix.change and not fix.change.problem
        scores.append(gains(fix))
    for scores_after in scores[1:]:
        assert scores_after == pytest.approx(scores[0], abs=1e-6)


def test_empty_scan_and_no_alerts():
    tracker, truths = scenario(3, HELD_OUT[0], n=1)
    tracker.detector.insert(0, (tracker.detector[0][0], []))
    study = _Study(tracker, truths, {})
    assert study.judge("noise").reason == "The run has no alert."


@pytest.mark.parametrize(
    ("sensors", "onsets", "skip", "sensor", "start", "used"),
    [
        ((None, None), (1, 2), None, None, 1, 6),  # Same sensor, different first large misses.
        (("a", "b"), (1, 2), (0, 1), "b", 2, 3),  # More history on b.
        (("b", "a"), (1, 1), None, "a", 1, 3),  # Same history and onset, different labels.
    ],
)
def test_identical_detections_and_tied_tracks(sensors, onsets, skip, sensor, start, used):
    rows = [SimpleNamespace(id=k, flags=1) for k in (1, 2)]
    frames = [SimpleNamespace(tracks=[], blocks={}) for _ in range(3)]
    updates, index = [], {}
    for i in range(3):
        for k in (1, 2):
            if (i, k) == skip:
                continue
            d = Detection([0, 0])
            index[id(d)] = i, k - 1
            updates.append((i, k, 20 if i >= onsets[k - 1] else 1, 2, sensors[k - 1], d))
    for order in (rows, rows[::-1]):
        frames[-1].tracks = order
        result = _alert(frames, updates, index, "offset")
        assert result[1:3] == (sensor, (0, 2))
        assert result[3][0] == start
        assert len(result[4]) == used
