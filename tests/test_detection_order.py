"""KNOWN ISSUE: the scores that try_fix() gives to rival changes can depend on the order of the detections in a scan.

Detections and tracks are handed around in Python sets, which iterate in the order of their hashes. Those are memory
addresses, so the order differs from run to run. Here both get fixed hashes, so that a shuffle is repeatable and is the
only difference. When several tracks start to alert on the same scan, the first one in that order decides from which
scan an offset is tried, and so what the shared offset and the clock score as rivals.
"""

import itertools
import random

import pytest
from stonesoup.types.detection import Detection
from stonesoup.types.track import Track

from scripts.check_fixes import CASES, HELD_OUT, scenario
from stonesoup_webgpu.fixing import EXPLAINS, _Study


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


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="known issue: rival scores depend on the detection order")
def test_the_order_of_detections_does_not_change_a_score(fixes):
    first, _, shuffled = fixes
    assert gains(shuffled) == pytest.approx(gains(first), abs=1e-6)
