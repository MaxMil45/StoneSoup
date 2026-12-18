"""Covariance and innovation maths held to the fixtures that frontend/numeric.test.ts also reads."""
import json
from pathlib import Path

import numpy as np
import pytest
from stonesoup.types.hypothesis import SingleHypothesis

from stonesoup_webgpu.monitor import (
    PIVOT_RATIO, _drawable, _factor_position, _frames, _gospa, _innovation_score, _nees_available, _viewable, monitor)
from stonesoup_webgpu.stream import _bound
from test_monitor import COVAR, NIS, NO_SCORE, at, cloud, endless, one, path, track, update

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "numeric_contract.json").read_text())
TOLERANCE = FIXTURE["tolerance"]


def close(actual, expected, tolerance):
    assert abs(actual - expected) <= tolerance * max(abs(expected), 1e-300)


@pytest.mark.parametrize("case", FIXTURE["positionCovariances"], ids=lambda c: c["name"])
def test_position_factor_agrees_with_the_viewer_fixture(case):
    factor = _factor_position(case["upper"])
    assert (factor is not None) == case["valid"]
    for actual, expected in zip(factor or (), case["factor"] or ()):
        close(actual, expected, TOLERANCE["factor"]) if expected else (actual == 0 or pytest.fail())


@pytest.mark.parametrize("case", FIXTURE["innovations"], ids=lambda c: c["name"])
def test_innovation_score_agrees_with_the_viewer_fixture(case):
    score = _innovation_score(np.array(case["residual"]), np.array(case["covariance"]))
    assert (score is not None) == case["valid"]
    if case["valid"]:
        close(score, case["nis"], TOLERANCE["nis"])


@pytest.mark.parametrize("case", FIXTURE["chiSquare"], ids=lambda c: f"{c['p']}-{c['dof']}")
def test_chi_square_reference_values(case):
    # The producer's window bound is the 0.95 quantile; the others only check the fixture itself.
    if case["p"] == 0.95:
        close(_bound(case["dof"], 1), case["value"], TOLERANCE["chiSquare"])


def covariance_with(block):
    covar = np.eye(4)
    covar[0, 0], covar[0, 2], covar[2, 0], covar[2, 2] = block[0][0], block[0][1], block[1][0], block[1][1]
    return covar


def gaussian_with_innovation(covariance, residual=(2., 0.)):
    state = update(0, miss=residual[0])
    state.hypothesis.measurement_prediction.covar[:] = covariance
    state.hypothesis.measurement.state_vector[:] = np.array(residual).reshape(-1, 1)
    return state


def test_an_indefinite_innovation_covariance_cannot_earn_a_nominal_score():
    # Residual (2, 0) with diag(4, -4) used to be scored as NIS 1.
    state = gaussian_with_innovation(np.diag([4., -4.]))
    with pytest.raises(np.linalg.LinAlgError, match="positive definite"):
        one([(at(0), [track("g", state)])])


def test_a_particle_track_with_an_indefinite_innovation_has_no_score():
    state = cloud(0)
    state.hypothesis.measurement_prediction.covar[:] = np.diag([4., -4.])
    state.hypothesis.measurement_prediction.state_vector[:] = 0
    (rows, n), = one([(at(0), [track("p", state)])])
    assert n == 1 and rows[0][2] == NO_SCORE and np.isnan(rows[0][NIS])


def test_a_nan_innovation_covariance_is_invalid():
    with pytest.raises(ValueError, match="Invalid NIS"):
        one([(at(0), [track("g", gaussian_with_innovation(np.full((2, 2), np.nan)))])])


def test_a_badly_asymmetric_innovation_covariance_is_invalid():
    assert _innovation_score(np.array([1., 1.]), np.array([[4., 1.], [0., 4.]])) is None
    assert _innovation_score(np.array([1., 1.]), np.array([[4., 1e-12], [0., 4.]])) is not None


def test_east_north_block_is_drawn_unchanged():
    # Python and the viewer both accept it, so a particle cloud with it is not jittered.
    block = FIXTURE["innovations"][6]["covariance"]
    covar = covariance_with(block)
    assert _drawable(covar) is not None and np.array_equal(_drawable(covar), covar)
    # With the second pivot negative, jitter is not enough to hide the damage: it stays drawable only by
    # adding a diagonal, as for any other particle covariance that is not positive definite.
    broken = covariance_with([[0.11, 0.3], [0.3, 0.8181]])
    assert _drawable(broken)[2, 2] > 0.8181


def test_gaussian_state_the_viewer_would_reject_is_refused_by_the_producer():
    state = update(0)
    state.covar[0, 0] = -1.
    with pytest.raises(ValueError, match="covariance"):
        one([(at(0), [track("g", state)])])
    big = update(0)
    big.covar[0, 0] = 1e39  # Infinite as a float32
    with pytest.raises(ValueError, match="covariance"):
        one([(at(0), [track("g", big)])])
    nan = update(0, state=(float("nan"), 1., 20., 2.))
    with pytest.raises(ValueError, match="covariance"):
        one([(at(0), [track("g", nan)])])


def test_a_valid_gaussian_covariance_passes_unchanged():
    state = update(0)
    state.covar[0, 2] = state.covar[2, 0] = 0.3
    state.covar[0, 0], state.covar[2, 2] = 0.11, 0.81818193
    (rows, _), = one([(at(0), [track("g", state)])])
    assert rows[0][COVAR][2] == pytest.approx(0.3, rel=1e-6)


def test_particle_covariance_beyond_float32_is_not_drawn():
    state = cloud(0, spread=1e20)
    (rows, n), = one([(at(0), [track("p", state)])])
    assert n == 0


@pytest.mark.parametrize("order", [1., 2., 10., 200., 1e4])
def test_gospa_stays_finite_for_large_orders(order):
    distance, local, missed, false = _gospa([(0., 0., 0.), (100., 0., 0.)], [(3., 4., 0.), (-3000., 0., 0.)], 50., order)
    assert (missed, false) == (1, 1)
    # Local part tends to the largest match (5) and the whole to the cut-off as the order grows.
    assert 5. <= local <= 5. * 1.0001 or order < 3
    assert np.isfinite(distance) and local <= distance <= 55.001


def test_gospa_large_order_matches_the_closed_form():
    # Two matches at 5 m and 7 m: (5^p + 7^p)^(1/p) with p = 1000 is 7 (1 + (5/7)^1000)^(1/p).
    distance, local, *_ = _gospa([(0., 0., 0.), (100., 0., 0.)], [(3., 4., 0.), (107., 0., 0.)], 50., 1000.)
    assert local == pytest.approx(7., rel=1e-9) and distance == pytest.approx(7., rel=1e-9)


def test_gospa_cutoff_must_fit_float32():
    with pytest.raises(ValueError, match="gospa_cutoff"):
        monitor(endless(), gospa_cutoff=1e39, block=False)


def test_dof_range_agrees_with_the_viewer():
    # The viewer's chi-square quantile covers 1 to 65,535, the whole uint16 range the producer accepts.
    assert np.isfinite(_bound(65535, 1)) and np.isfinite(_bound(1, 1))


def test_pivot_ratio_matches_the_fixture():
    assert PIVOT_RATIO == FIXTURE["pivotRatio"]


@pytest.mark.parametrize("case", FIXTURE["states"], ids=lambda c: c["name"])
def test_state_admission_agrees_with_the_viewer_fixture(case):
    covariance = np.array(case["covariance"])
    assert _viewable(case["mean"], covariance) == case["viewable"]
    if case["viewable"]:
        assert _nees_available(covariance) == case["nees"]


def test_a_gaussian_track_with_zero_velocity_variance_is_drawn():
    # The viewer only factors the position block. NEES is unavailable for this state, not the frame.
    state = update(0)
    state.covar[1, 1] = 0.
    (rows, n), = one([(at(0), [track("g", state)])])
    assert n == 1 and rows[0][COVAR][6] == 0


def test_a_non_finite_residual_is_an_error_for_gaussian_and_unscored_for_particles():
    state = gaussian_with_innovation(np.eye(2) * 4, residual=(float("nan"), 0.))
    with pytest.raises(ValueError, match="Invalid NIS"):
        one([(at(0), [track("g", state)])])
    particle = cloud(0)
    particle.hypothesis.measurement.state_vector[:] = np.array([[np.inf], [0.]])
    (rows, n), = one([(at(0), [track("p", particle)])])
    assert n == 1 and rows[0][2] == NO_SCORE and np.isnan(rows[0][NIS])


def test_a_particle_mean_beyond_float32_is_not_drawn():
    state = cloud(0)
    state.state_vector[0, :] = state.state_vector[0, :] + 2.0 ** 130
    (rows, n), = one([(at(0), [track("p", state)])])
    assert n == 0


def test_reversed_identical_sets_have_zero_gospa():
    # Every cost used to underflow to 0 and the assignment picked the wrong pairing.
    a, b = [(0., 0., 0.), (0.1, 0., 0.)], [(0.1, 0., 0.), (0., 0., 0.)]
    for order in (1., 2., 50., 100., 1000., 1e5):
        distance, local, missed, false = _gospa(a, b, 1000., order)
        assert (distance, local, missed, false) == (0., 0., 0, 0), order


def test_gospa_is_invariant_under_permuting_either_set():
    rng = np.random.default_rng(3)
    for order in (1., 2., 20., 100., 1000.):
        for scale in (1e-3, 1., 400.):
            base = rng.uniform(0, scale, (6, 3))
            other = np.vstack([base[:4] + rng.normal(0, scale * 1e-3, (4, 3)), rng.uniform(0, scale, (2, 3))])
            reference = _gospa(base, other, 1000., order)
            for _ in range(5):
                got = _gospa(base[rng.permutation(6)], other[rng.permutation(6)], 1000., order)
                assert got[2:] == reference[2:]
                assert got[0] == pytest.approx(reference[0], rel=1e-9) and got[1] == pytest.approx(reference[1], rel=1e-9)
    same = rng.uniform(0, 1, (5, 3))
    for order in (1., 100., 1000.):
        assert _gospa(same, same[::-1], 1000., order)[:2] == (0., 0.)


def test_gospa_that_does_not_fit_float32_is_refused_before_packing():
    scans = [(at(0), [])]
    truths = [path(k, [0], x) for k, x in (("a", 0.), ("b", 1e3), ("c", 2e3))]
    with pytest.raises(ValueError, match="float32"):
        list(_frames(scans, truths=truths, gospa=(3e38, 1.)))
    with pytest.raises(ValueError, match="gospa_cutoff"):
        monitor(endless(), gospa_cutoff=3e38, block=False)
