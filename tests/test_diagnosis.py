"""Exercise the live encoder with real Kalman updates, including its abstentions."""

from scripts.check_diagnosis import scenario, trial
from stonesoup_webgpu.diagnosis import BIAS, CLOCK, NOISE, RIGHT
from stonesoup_webgpu.envelope import unwrap
from stonesoup_webgpu.monitor import _frames


def test_explanation_is_optional_and_leaves_every_alert_and_score_unchanged():
    scans = list(scenario(0, turn=-3))
    plain = _frames(scans, extensions=False, explain=True)
    live = _frames(scans, extensions=None, explain=True)
    codes = set()
    for (bare, _, _), (packet, _, _) in zip(plain, live, strict=True):
        message, blocks = unwrap(packet)
        assert message == bare
        if "diag" in blocks:
            assert message[21] & 1
            codes.update(blocks["diag"])
    assert codes == {RIGHT}


def test_bias_needs_a_shared_sensor():
    scans = list(scenario(0, bias=96, n=3))
    assert trial(0, dict(bias=96, n=3)) == {0, BIAS}
    for _, tracks in scans:
        for t in tracks:
            t.state.hypothesis.measurement.metadata["sensor_id"] = t.id
    assert all("diag" not in unwrap(p)[1] for p, _, _ in _frames(scans, extensions=None, explain=True))


def test_a_clock_needs_targets_on_different_courses():
    assert trial(0, dict(late=0.8, n=3)) == {0, CLOCK} and trial(1, dict(late=-0.8, n=3)) == {0, CLOCK}
    assert trial(0, dict(late=0.8)) == {0}


def test_noise_needs_scatter_not_just_a_large_miss():
    assert trial(0, dict(r=9)) == {0, NOISE}
    assert trial(0, dict(outlier=True)) == {0}
    assert trial(0, dict(bias=96)) == {0}
