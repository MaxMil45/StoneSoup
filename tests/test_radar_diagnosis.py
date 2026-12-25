"""Range and bearing updates through the live encoder: the two offsets are named, and look-alikes are not."""

import numpy as np
import pytest
from stonesoup.models.measurement.nonlinear import CartesianToBearingRange

from scripts.check_radar_diagnosis import HELD_OUT, TUNE, scenario, trial
from stonesoup_webgpu.diagnosis import BEARING, CLOCK, NOISE, RANGE
from stonesoup_webgpu.envelope import unwrap
from stonesoup_webgpu.monitor import _frames

FLAT, ELEVATED = TUNE[0], HELD_OUT[2]


@pytest.mark.parametrize(
    "setting, params, code",
    [
        (FLAT, dict(bearing=6), BEARING),
        (FLAT, dict(bearing=-10), BEARING),
        (FLAT, dict(distance=6), RANGE),
        (FLAT, dict(distance=-10), RANGE),
        (FLAT, dict(late=8), CLOCK),
        (FLAT, dict(late=-6), CLOCK),
        (FLAT, dict(r=9), NOISE),
        (ELEVATED, dict(bearing=6), BEARING),
        (ELEVATED, dict(distance=-10), RANGE),
    ],
)
def test_the_cause_is_named(setting, params, code):
    # A range offset is not named with every geometry, so take a few.
    named = [set(trial(seed, setting, params)) - {0} for seed in range(4)]
    assert {code} in named and all(n <= {code} for n in named)


@pytest.mark.parametrize(
    "params", [{}, dict(near=True), dict(late=8, n=1), dict(outlier=True), dict(bearing=10, n=1), dict(distance=10, n=1)]
)
def test_healthy_tracks_and_look_alikes_stay_unclear(params):
    assert set(trial(1, FLAT, params)) <= {0}


def codes(scans):
    return {c for p, _, _ in _frames(scans, extensions=None, explain=True) for c in unwrap(p)[1].get("diag", b"")}


def change(scans, edit):
    for _, tracks in scans:
        for track in tracks:
            edit(track, track.state.hypothesis.measurement)
    return scans


def test_an_offset_needs_one_named_radar():
    make = lambda: list(scenario(0, FLAT, bearing=10))  # noqa: E731
    assert BEARING in codes(make())
    assert BEARING not in codes(change(make(), lambda t, m: m.metadata.clear()))
    assert BEARING not in codes(change(make(), lambda t, m: m.metadata.update(sensor_id=t.id)))


def test_tilted_radars_and_models_of_your_own_are_left_alone():
    scans = list(scenario(0, FLAT, bearing=10))
    sensor = scans[0][1][0].state.hypothesis.measurement.measurement_model
    tilted = CartesianToBearingRange(
        4, (0, 2), sensor.noise_covar, translation_offset=sensor.translation_offset,
        rotation_offset=np.array([[0.1], [0.0], [0.0]]),
    )  # fmt: skip

    class Own:  # No mapping attribute.
        ndim_meas = 2

    for model in (tilted, Own()):
        assert codes(change(scans, lambda t, m, model=model: setattr(m, "measurement_model", model))) == set()


def test_the_scores_and_alerts_are_the_same_with_and_without_the_cause():
    scans = list(scenario(0, FLAT, bearing=10))
    plain = _frames(scans, extensions=False, explain=True)
    for (bare, _, _), (packet, _, _) in zip(plain, _frames(scans, extensions=None, explain=True), strict=True):
        assert unwrap(packet)[0] == bare
