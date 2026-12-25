"""Seed 319 gives live radar track 13 a start almost above the sensor, where Stone Soup's default sigma points
give the unscented filter an impossible covariance at 0.15 s. It then overflows, or stops on a singular matrix
on macOS. The demo must neither do that nor die of it."""

from itertools import islice

import numpy as np
import pytest

from stonesoup_webgpu import demo
from stonesoup_webgpu.stream import HEADER, ROW, StoneSoupWebGPUStream

TRACKS = 20


def run(ticks=20, scenario="radar", seed=319):
    source = demo.simulation(
        StoneSoupWebGPUStream(), scenario=scenario, tracks=TRACKS, seed=seed, compare=True, live=True
    )
    return list(islice(source, ticks))


def rows(packet):
    """IDs and values, one row per track, of the two filters in one paired packet."""
    size = HEADER.size + TRACKS * ROW.size
    assert len(packet) == 2 * size + 24 * TRACKS
    for start in (HEADER.size, size + HEADER.size):
        words = np.frombuffer(packet, "<u4", 32 * TRACKS, start).reshape(TRACKS, 32)
        yield words[:, 0].tolist(), words[:, 2:].view("<f4")


def sound(packet):
    for _, values in rows(packet):
        if not np.isfinite(values).all() or (values[:, 27] < 0).any():  # The last column but two is the NIS.
            return False
        for upper in values[:, 6:27]:
            covar = np.zeros((6, 6))
            covar[np.triu_indices(6)] = upper
            if np.linalg.eigvalsh(covar, UPLO="U")[0] <= 0:
                return False
    return True


@pytest.fixture
def default_weights(monkeypatch):
    """Put back the sigma points the demo used when it failed in CI."""
    for name in ("UnscentedKalmanPredictor", "UnscentedKalmanUpdater"):
        original = getattr(demo, name)
        monkeypatch.setattr(demo, name, lambda model, original=original, **_: original(model))


def test_a_start_above_the_radar_no_longer_breaks_the_unscented_filter(capsys):
    packets = run()
    assert all(map(sound, packets))
    assert [ids for ids, _ in rows(packets[-1])] == [list(range(1, TRACKS + 1))] * 2
    assert "Restarted" not in capsys.readouterr().out


@pytest.mark.filterwarnings("ignore")
def test_that_start_breaks_the_filter_with_the_default_sigma_points(monkeypatch, default_weights):
    monkeypatch.setattr(demo, "_usable", lambda state, score: True)
    # The smallest eigenvalue is about -2 where the others are 100 or more, so this is not rounding.
    assert list(map(sound, run(4))) == [True, True, True, False]


@pytest.mark.filterwarnings("ignore")
def test_a_filter_that_breaks_down_restarts_only_its_track_and_prints_the_seed(capsys, default_weights):
    packets = run()
    assert all(map(sound, packets))
    both = [ids for ids, _ in rows(packets[-1])]
    assert both[0] == both[1] == [k for k in range(1, TRACKS + 2) if k != 13]
    out = capsys.readouterr().out
    assert out.count("Restarted") == 1
    assert "T-13 as T-21" in out and "its UKF broke down" in out
    assert "--live --scenario radar --tracks 20 --seed 319" in out


def test_a_filter_that_always_breaks_down_is_an_error(monkeypatch):
    monkeypatch.setattr(demo, "_usable", lambda state, score: False)
    with pytest.raises(RuntimeError, match="keep breaking down at 0 s with seed 319"):
        run()


def test_a_singular_innovation_also_restarts_the_track(monkeypatch, capsys):
    solve, calls = np.linalg.solve, []

    def fail_once(*args):
        calls.append(1)
        if len(calls) == 5:
            raise np.linalg.LinAlgError("Singular matrix")
        return solve(*args)

    monkeypatch.setattr(np.linalg, "solve", fail_once)
    assert all(map(sound, run(3, scenario="linear")))
    assert "T-03 as T-21" in capsys.readouterr().out
