"""Unit tests for stonesoup_webgpu.monitor built from hand-made Stone Soup states."""
import struct
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.types.array import StateVectors
from stonesoup.types.detection import Detection
from stonesoup.types.groundtruth import GroundTruthPath, GroundTruthState
from stonesoup.types.hypothesis import SingleHypothesis
from stonesoup.types.prediction import (
    GaussianMeasurementPrediction,
    GaussianStatePrediction,
    ParticleMeasurementPrediction,
    ParticleStatePrediction,
)
from stonesoup.types.state import GaussianState, State
from stonesoup.types.update import GaussianStateUpdate, ParticleStateUpdate

from stonesoup_webgpu import monitor
from stonesoup_webgpu.monitor import MonitorHandle, _frames, _gospa
from stream import unpack_frame

T0 = datetime(2024, 1, 1, tzinfo=timezone.utc)
HEADER, ROW = 16, 128

# Row layout from unpack_frame: id, filter, flags, dof, 30 floats.
STATE, COVAR, NIS, AVG, BOUND = slice(4, 10), slice(10, 31), 31, 32, 33
COASTING = 2


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def update(seconds, state=(10., 1., 20., 2.), miss=2.):
    """A Gaussian update whose NIS is miss**2 / 4 (innovation (miss, 0), S = 4 I)."""
    ndim = len(state)
    model = LinearGaussian(ndim, [0, 2], np.eye(2))
    stamp = at(seconds)
    vector = np.array(state, dtype=float).reshape(-1, 1)
    prediction = GaussianStatePrediction(vector, np.eye(ndim), timestamp=stamp)
    detection = Detection(np.array([[miss], [0.]]), timestamp=stamp, measurement_model=model)
    expected = GaussianMeasurementPrediction(np.zeros((2, 1)), np.eye(2) * 4, timestamp=stamp)
    return GaussianStateUpdate(vector, np.eye(ndim), SingleHypothesis(prediction, detection, expected),
                               timestamp=stamp)


def prediction(seconds, ndim=4):
    return GaussianStatePrediction(np.zeros((ndim, 1)), np.eye(ndim), timestamp=at(seconds))


def track(key, state, **metadata):
    return SimpleNamespace(id=key, state=state, metadata=metadata)


def decode(packet, count):
    return unpack_frame(packet[:HEADER + ROW * count])[2]


def truth_rows(packet, count):
    return np.frombuffer(packet, "<f4", 6 * count, HEADER + ROW * count).reshape(count, 6)


def one(scans, **kwargs):
    """Run scans through _frames and return the decoded rows of each."""
    return [(decode(packet, n), n) for packet, n, _ in _frames(scans, **kwargs)]


def test_four_dimensional_state_is_padded():
    (rows, n), = one([(at(0), [track("a", update(0))])])
    assert n == 1 and rows[0][3] == 2  # measurement DOF
    assert rows[0][STATE] == pytest.approx((10, 1, 20, 2, 0, 0))
    covar = rows[0][COVAR]
    assert covar[0] == 1 and covar[18] == 1 and covar[20] == 1  # (0,0), (4,4), (5,5)
    assert covar[15] == 1  # (3,3) is the original covariance, (4,5) padding stays zero
    assert covar[19] == 0


def test_six_dimensional_state_passes_through():
    (rows, _), = one([(at(0), [track("a", update(0, (1., 2., 3., 4., 5., 6.)))])])
    assert rows[0][STATE] == pytest.approx((1, 2, 3, 4, 5, 6))


def test_wrong_dimension_is_rejected():
    with pytest.raises(ValueError, match="Expected"):
        one([(at(0), [track("a", update(0, (1., 2., 3., 4., 5.)))])])


def test_ungaussian_and_untimestamped_states_are_skipped():
    plain = State(np.zeros((4, 1)), timestamp=at(0))
    untimed = GaussianState(np.zeros((4, 1)), np.eye(4))
    scan = [track("plain", plain), track("untimed", untimed), track("ok", update(0))]
    (rows, n), = one([(at(0), scan)])
    assert n == 1 and len(rows) == 1


def test_scan_with_only_skipped_states_is_an_empty_scene():
    packets = list(_frames([(at(0), [track("plain", State(np.zeros((4, 1)), timestamp=at(0)))])]))
    packet, n, total = packets[0]
    assert (len(packet), n, total) == (HEADER, 0, 0)


def test_nis_is_innovation_quadratic_form():
    (rows, _), = one([(at(0), [track("a", update(0, miss=4.))])])
    assert rows[0][NIS] == pytest.approx(4.0)  # 4 * 4 / 4
    assert rows[0][AVG] == pytest.approx(4.0)


def test_coast_keeps_track_and_anis_window():
    scans = [(at(0), [track("a", update(0, miss=2.))]),
             (at(1), [track("a", prediction(1))]),
             (at(2), [track("a", update(2, miss=4.))])]
    (first, _), (coast, n), (after, _) = one(scans, coast=True)
    assert n == 1 and coast[0][2] & COASTING
    assert coast[0][NIS:BOUND + 1] == first[0][NIS:BOUND + 1]
    assert not after[0][2] & COASTING
    assert after[0][NIS] == pytest.approx(4.0)
    assert after[0][AVG] == pytest.approx(2.5)  # window of (1, 4) survived the miss


def test_without_coast_missed_track_is_omitted_and_history_resets():
    scans = [(at(0), [track("a", update(0, miss=2.))]),
             (at(1), [track("a", prediction(1))]),
             (at(2), [track("a", update(2, miss=4.))])]
    (_, _), (_, n), (after, _) = one(scans, coast=False)
    assert n == 0
    assert after[0][AVG] == pytest.approx(4.0)  # window restarted at one score


def test_tracks_without_a_score_are_drawn_and_counted():
    plain = GaussianState([1., 2., 3., 4.], np.eye(4), timestamp=at(0))  # As PHD filters and custom ones yield
    (rows, n), = one([(at(0), [track("a", prediction(0)), track("b", plain)])], coast=True)
    assert n == 2 and [r[2] for r in rows] == [COASTING | NO_SCORE, NO_SCORE]


def test_stale_state_before_previous_scan_is_ignored():
    scans = [(at(0), [track("a", update(0))]), (at(1), [track("a", update(0))])]
    assert [n for _, n in one(scans)] == [1, 0]


def test_scans_at_the_same_time_keep_tracks_and_score_each_update():
    scans = [(at(i // 2), [track("a", update(i // 2, miss=m))]) for i, m in enumerate([2., 4., 2., 6.])]
    results = one(scans, coast=True)
    assert [n for _, n in results] == [1] * 4 and [rows[0][2] for rows, _ in results] == [0, 0, 0, 0]
    assert [rows[0][NIS] for rows, _ in results] == pytest.approx([1., 4., 1., 9.])
    assert [rows[0][AVG] for rows, _ in results] == pytest.approx([1., 2.5, 2., 3.75])


def test_same_time_scan_that_does_not_touch_a_track_coasts_without_scoring_twice():
    held = update(0, miss=4.)
    scans = [(at(0), [track("a", held)]), (at(0), [track("a", held)]), (at(1), [track("a", update(1, miss=2.))])]
    (_, _), (rows, n), (after, _) = one(scans, coast=True)
    assert n == 1 and rows[0][2] == COASTING and rows[0][NIS] == pytest.approx(4.)
    assert after[0][AVG] == pytest.approx(2.5)  # (4, 1), so the repeated state was not counted again


@pytest.mark.parametrize("meta, expected", [
    ({"label": "L", "name": "N", "callsign": "C"}, "L"),
    ({"name": "N", "callsign": "C"}, "N"),
    ({"callsign": "C"}, "C"),
    ({}, None),
])
def test_label_from_metadata_in_priority_order(meta, expected):
    info = {}
    list(_frames([(at(0), [track("a", update(0), **meta)])], metadata=info))
    assert info["labels"] == ({} if expected is None else {"1": expected})


def test_label_callable_replaces_metadata_lookup():
    info = {}
    scan = [track("a", update(0), label="ignored"), track("b", update(0), label="also ignored")]
    list(_frames([(at(0), scan)], label=lambda t: None if t.id == "b" else f"X-{t.id}", metadata=info))
    assert info["labels"] == {"1": "X-a"}


def test_labels_are_printable_stripped_and_truncated():
    info = {}
    scan = [track("a", update(0), label="  AB\x00\x07CD  "), track("b", update(0), label="0123456789ABCDEFGHIJ")]
    list(_frames([(at(0), scan)], metadata=info))
    assert info["labels"] == {"1": "ABCD", "2": "0123456789ABCDEF"}


def test_non_string_label_is_ignored():
    info = {}
    list(_frames([(at(0), [track("a", update(0))])], label=lambda t: 42, metadata=info))
    assert info["labels"] == {}


def test_row_limit_boundary():
    state = update(0)
    ok = [track(i, state) for i in range(1024)]
    (rows, n), = one([(at(0), ok)])
    assert n == len(rows) == 1024
    with pytest.raises(ValueError, match=r"1,024"):
        next(_frames([(at(0), ok + [track(1024, state)])], strict=True))
    with pytest.warns(UserWarning, match="1,024"):
        (rows, n), = one([(at(0), ok + [track(1024, state)])])
    assert n == 1024


# Truth association. All states are 4D and the default gate is 200 m.

def path(key, seconds, x, y=0.):
    return GroundTruthPath([GroundTruthState([x, 1., y, 2.], timestamp=at(s)) for s in seconds], id=key)


def truth_of(packet, count, row):
    return truth_rows(packet, count)[row]


def expected(x, y=0.):
    return np.array([x, 1, y, 2, 0, 0], dtype="<f4")


def matched(scans, paths, **kwargs):
    return [(packet, n) for packet, n, _ in _frames(scans, truths=paths, **kwargs)]


def test_truth_requires_exact_timestamp():
    scans = [(at(1), [track("a", update(1, (0., 1., 0., 2.)))])]
    (packet, n), = matched(scans, [path("x", [0, 2], 0.)])
    assert np.isnan(truth_rows(packet, n)).all()
    (packet, n), = matched(scans, [path("x", [0, 1, 2], 0.)])
    assert truth_rows(packet, n)[0] == pytest.approx(expected(0))


def test_truth_accepts_callable_and_iterator():
    scans = [(at(0), [track("a", update(0, (0., 1., 0., 2.)))])]
    paths = [path("x", [0], 0.)]
    for source in (lambda stamp: paths, iter(paths)):
        (packet, n), = matched(scans, source)
        assert truth_rows(packet, n)[0] == pytest.approx(expected(0))


def test_truth_match_is_sticky_inside_the_gate():
    X, Y = path("x", [0, 1, 2], 0.), path("y", [0, 1, 2], 150.)
    scans = [
        (at(0), [track("a", update(0, (0., 1., 0., 2.))), track("b", update(0, (150., 1., 0., 2.)))]),
        # Y is much closer to A, but A is still within 200 m of its previous match X.
        (at(1), [track("a", update(1, (110., 1., 0., 2.)))]),
        # B was omitted, which released Y. Close to X, it matches X rather than staying on Y.
        (at(2), [track("b", update(2, (5., 1., 0., 2.)))]),
    ]
    (p0, n0), (p1, n1), (p2, n2) = matched(scans, [X, Y])
    assert truth_rows(p0, n0) == pytest.approx(np.stack([expected(0), expected(150)]))
    assert truth_rows(p1, n1)[0] == pytest.approx(expected(0))
    assert truth_rows(p2, n2)[0] == pytest.approx(expected(0))


def test_truth_assignment_maximises_matches_before_distance():
    # Gate 150 m. B is 1 m from X, but A-X (140 m) with B-Y (139 m) gives two matches.
    # The cheaper pairing A-Y (155 m, outside the gate) with B-X leaves A unmatched.
    scans = [(at(0), [track("a", update(0, (54.19, 1., 129.1, 2.))), track("b", update(0, (1., 1., 0., 2.)))])]
    X, Y = path("x", [0], 0.), path("y", [0], 140.)
    (packet, n), = matched(scans, [X, Y], truth_gate=150.)
    assert truth_rows(packet, n) == pytest.approx(np.stack([expected(0), expected(140)]))


def test_truth_outside_gate_is_nan():
    scans = [(at(0), [track("a", update(0, (0., 1., 0., 2.)))])]
    (packet, n), = matched(scans, [path("x", [0], 500.)])
    assert np.isnan(truth_rows(packet, n)).all()


def test_truth_must_be_finite_and_4d_or_6d():
    scans = [(at(0), [track("a", update(0))])]
    bad = GroundTruthPath([GroundTruthState([float("nan"), 0., 0., 0.], timestamp=at(0))])
    with pytest.raises(ValueError, match="finite"):
        matched(scans, [bad])
    short = GroundTruthPath([GroundTruthState([0., 0.], timestamp=at(0))])
    with pytest.raises(ValueError, match="4D or 6D"):
        matched(scans, [short])


# Scene metrics (SM01 trailer)

def scene_of(packet, count):
    """The SM01 trailer after the rows and truth rows, or None."""
    offset = HEADER + (ROW + 24) * count
    if len(packet) == offset:
        return None
    assert len(packet) == offset + 24
    magic, *values = struct.unpack_from("<4s5f", packet, offset)
    assert magic == b"SM01"
    return values


def test_gospa_splits_into_its_parts():
    estimates, truths = [(0., 0., 0.), (100., 0., 0.)], [(3., 4., 0.)]
    # One match 5 m away, one false track costing c / 2.
    assert _gospa(estimates, truths, 50., 1.) == pytest.approx((30., 5., 0, 1))
    assert _gospa(estimates, truths, 50., 2.) == pytest.approx((np.sqrt(25 + 1250), 5., 0, 1))
    # Pairs at or beyond the cut-off count as one missed truth and one false track.
    assert _gospa([(60., 0., 0.)], truths, 50., 1.) == pytest.approx((50., 0., 1, 1))
    assert _gospa([], truths, 50., 1.) == pytest.approx((25., 0., 1, 0))
    assert _gospa([], [], 50., 1.) == pytest.approx((0., 0., 0, 0))


def test_gospa_matches_stone_soup():
    from stonesoup.measures import Euclidean
    from stonesoup.metricgenerator.ospametric import GOSPAMetric

    rng = np.random.default_rng(7)
    for order in (1., 2., 10.):
        estimates, truths = rng.uniform(0, 300, (6, 3)), rng.uniform(0, 300, (4, 3))
        metric = GOSPAMetric(c=120., p=order, measure=Euclidean())
        result = metric.compute_gospa_metric([State(e.reshape(-1, 1)) for e in estimates],
                                             [State(t.reshape(-1, 1)) for t in truths])
        value = (result[0] if isinstance(result, tuple) else result).value
        distance, local, missed, false = _gospa(estimates, truths, 120., order)
        assert distance == pytest.approx(value["distance"])
        assert local ** order == pytest.approx(value["localisation"], rel=1e-9, abs=1e-9)
        half_cp = 120. ** order / 2
        assert missed == round(value["missed"] / half_cp)
        assert false == round(value["false"] / half_cp)


def test_scene_trailer_counts_misses_false_tracks_and_switches():
    X, Y, Z = (path(k, [0, 1, 2], x) for k, x in (("x", 0.), ("y", 1000.), ("z", 5000.)))
    a, b = lambda t, x: track("a", update(t, (x, 1., 0., 2.))), lambda t, x: track("b", update(t, (x, 1., 0., 2.)))
    scans = [
        (at(0), [a(0, 3.), b(0, 1000.)]),
        (at(1), [a(1, 1000.), b(1, 0.)]),  # The two tracks swap truths: two switches
        (at(2), [a(2, 1000.), b(2, 0.), track("c", update(2, (-3000., 1., 0., 2.)))]),
    ]
    frames = [(p, n) for p, n, _ in _frames(scans, truths=[X, Y, Z], gospa=(200., 1.))]
    (p0, n0), (p1, n1), (p2, n2) = frames
    # Z is never tracked: one miss costs 100 (c / 2) each scan.
    assert scene_of(p0, n0) == pytest.approx([103., 3., 1, 0, 0])
    assert scene_of(p1, n1) == pytest.approx([100., 0., 1, 0, 2])
    assert scene_of(p2, n2) == pytest.approx([200., 0., 1, 1, 0])


def test_scene_trailer_needs_truths_and_gospa():
    scans = [(at(0), [track("a", update(0))])]
    (packet, n), = matched(scans, [path("x", [0], 10.)])
    assert scene_of(packet, n) is None
    packet, n, _ = next(_frames(scans, gospa=(200., 1.)))
    assert len(packet) == HEADER + ROW * n
    # Before any track exists the trailer still counts every truth as missed.
    packet, n, _ = next(_frames([(at(0), [])], truths=[path("x", [0], 10.)], gospa=(200., 1.)))
    assert n == 0 and scene_of(packet, 0) == pytest.approx([100., 0., 1, 0, 0])


# State, truth and scan time alignment

def moving_path(key, samples):
    """A 4-D GroundTruthPath from (seconds, x, vx) tuples."""
    return GroundTruthPath(
        [GroundTruthState([x, vx, 0., 0.], timestamp=at(s)) for s, x, vx in samples],
        id=key,
    )


def frame_time(packet):
    return struct.unpack_from("<4sIIf", packet, 0)[3]


def test_between_scan_update_gets_no_cross_time_truth_or_scene_score():
    # Truth is far away at 0.5 s (outside the 200 m gate) and moves onto the track's
    # 0.5 s position by 1.0 s. The 0.5 s update inside the 1.0 s frame must not match
    # the 1.0 s truth or produce a cross-time scene score.
    truth = moving_path("x", [(0.0, 500., 0.), (0.5, 500., -1000.), (1.0, 0., -1000.)])
    first_only = [(at(1), [track("a", update(0.5, (0., 0., 0., 0.)))])]
    (p_first, n_first, _), = _frames(first_only, truths=[truth], gospa=(200., 1.))
    assert n_first == 1 and frame_time(p_first) == pytest.approx(0.0)
    assert decode(p_first, n_first)[0][NIS] == pytest.approx(1.0)
    assert np.isnan(truth_rows(p_first, n_first)).all()
    assert scene_of(p_first, n_first) is None

    after_zero = [(at(0), []), (at(1), [track("a", update(0.5, (0., 0., 0., 0.)))])]
    (_, _), (p1, n1) = [(p, n) for p, n, _ in _frames(after_zero, truths=[truth], gospa=(200., 1.))]
    assert n1 == 1 and frame_time(p1) == pytest.approx(1.0)
    assert np.isnan(truth_rows(p1, n1)).all()
    assert scene_of(p1, n1) is None


def test_moving_truth_exact_between_scan_coast_and_delayed_update():
    truth = moving_path("x", [(s, 100. * s, 100.) for s in (0., 0.5, 1., 2., 3., 4.)])
    coast_at_2 = GaussianStatePrediction(np.array([[200.], [100.], [0.], [0.]]), np.eye(4), timestamp=at(2))
    scans = [
        (at(0), [track("a", update(0., (0., 100., 0., 0.), miss=2.))]),      # Exact update
        (at(1), [track("a", update(0.5, (50., 100., 0., 0.), miss=4.))]),    # Between-scan update
        (at(2), [track("a", coast_at_2)]),                                    # Coast at scan stamp
        (at(3), [track("a", update(1.5, (150., 100., 0., 0.), miss=2.))]),   # Delayed <= previous (2 s)
        (at(4), [track("a", update(4., (400., 100., 0., 0.), miss=2.))]),    # Exact update
    ]
    frames = [(p, n) for p, n, _ in _frames(scans, truths=[truth], coast=True, gospa=(200., 1.))]
    (p0, n0), (p1, n1), (p2, n2), (p3, n3), (p4, n4) = frames

    # Transmitted frame timestamps are always elapsed scan times.
    assert [frame_time(p) for p, _ in frames] == pytest.approx([0., 1., 2., 3., 4.])

    # Scan 0: exact update matches truth at 0 s and emits SM01.
    assert n0 == 1
    assert truth_rows(p0, n0)[0] == pytest.approx([0., 100., 0., 0., 0., 0.])
    assert scene_of(p0, n0) == pytest.approx([0., 0., 0, 0, 0])

    # Scan 1: between-scan update at 0.5 s is drawn with its NIS/ANIS, gets no truth, withholds SM01.
    assert n1 == 1
    row1 = decode(p1, n1)[0]
    assert not row1[2] & COASTING
    assert row1[NIS] == pytest.approx(4.0)
    assert row1[AVG] == pytest.approx(2.5)
    assert np.isnan(truth_rows(p1, n1)).all()
    assert scene_of(p1, n1) is None

    # Scan 2: coasting prediction at 2.0 s is on-epoch, matches truth at 2 s, and emits SM01 with 0 switches.
    assert n2 == 1
    row2 = decode(p2, n2)[0]
    assert row2[2] & COASTING
    assert row2[NIS:BOUND + 1] == row1[NIS:BOUND + 1]
    assert truth_rows(p2, n2)[0] == pytest.approx([200., 100., 0., 0., 0., 0.])
    assert scene_of(p2, n2) == pytest.approx([0., 0., 0, 0, 0])

    # Scan 3: delayed update at 1.5 s (<= previous scan 2 s) is skipped; SM01 counts truth as missed.
    assert n3 == 0
    assert scene_of(p3, n3) == pytest.approx([100., 0., 1, 0, 0])

    # Scan 4: exact update resumes matching and restarts ANIS after the omitted scan.
    assert n4 == 1
    assert decode(p4, n4)[0][AVG] == pytest.approx(1.0)
    assert truth_rows(p4, n4)[0] == pytest.approx([400., 100., 0., 0., 0., 0.])
    assert scene_of(p4, n4) == pytest.approx([0., 0., 0, 0, 0])


def test_mixed_scan_matches_exact_track_and_withholds_scene_score():
    X = moving_path("x", [(0., 0., 100.), (0.5, 50., 100.), (1., 100., 100.)])
    Y = moving_path("y", [(0., 1000., 0.), (1., 1000., 0.)])
    scans = [
        (at(0), []),
        (at(1), [
            track("a", update(0.5, (50., 100., 0., 0.))),     # Off-stamp, within 200 m gate of X(1) = 100
            track("b", update(1.0, (1005., 0., 0., 0.))),     # Exact at 1 s, matches Y(1) = 1000
        ]),
    ]
    (_, _), (p1, n1) = [(p, n) for p, n, _ in _frames(scans, truths=[X, Y], gospa=(200., 1.))]
    assert n1 == 2
    assert np.isnan(truth_rows(p1, n1)[0]).all()
    assert truth_rows(p1, n1)[1] == pytest.approx([1000., 0., 0., 0., 0., 0.])
    # Withholding SM01 avoids both cross-time scoring of track a and a false missed count on X.
    assert scene_of(p1, n1) is None


def test_between_scan_update_releases_sticky_link_without_losing_id_switches():
    X, Y = path("x", [0, 1, 2], 0.), path("y", [0, 1, 2], 1000.)
    scans = [
        (at(0), [track("a", update(0., (0., 1., 0., 2.))), track("b", update(0., (1000., 1., 0., 2.)))]),
        # a is off-stamp so it releases X; b moves onto X at 1 s and matches X; SM01 is withheld.
        (at(1), [track("a", update(0.5, (0., 1., 0., 2.))), track("b", update(1., (5., 1., 0., 2.)))]),
        # Both are on-stamp at 2 s with swapped truths: both switches are still reported.
        (at(2), [track("a", update(2., (1000., 1., 0., 2.))), track("b", update(2., (0., 1., 0., 2.)))]),
    ]
    (p0, n0), (p1, n1), (p2, n2) = [(p, n) for p, n, _ in _frames(scans, truths=[X, Y], gospa=(200., 1.))]
    assert scene_of(p0, n0) == pytest.approx([0., 0., 0, 0, 0])
    assert np.isnan(truth_rows(p1, n1)[0]).all()
    assert truth_rows(p1, n1)[1] == pytest.approx(expected(0))
    assert scene_of(p1, n1) is None
    assert scene_of(p2, n2) == pytest.approx([0., 0., 0, 0, 2])


def test_six_dimensional_and_particle_between_scan_updates_align_with_scan_time():
    truth_6d = GroundTruthPath(
        [GroundTruthState([10., 1., 20., 2., 300., 0.], timestamp=at(s)) for s in (0., 1.)], id="x")
    # 6-D Gaussian: off-stamp vs exact
    (p_off, n_off, _), = _frames([(at(1), [track("g", update(0.5, (10., 1., 20., 2., 300., 0.)))])],
                                 truths=[truth_6d], gospa=(200., 1.))
    assert n_off == 1 and np.isnan(truth_rows(p_off, n_off)).all() and scene_of(p_off, n_off) is None
    (p_ok, n_ok, _), = _frames([(at(1), [track("g", update(1.0, (10., 1., 20., 2., 300., 0.)))])],
                               truths=[truth_6d], gospa=(200., 1.))
    assert n_ok == 1 and np.isfinite(truth_rows(p_ok, n_ok)).all() and scene_of(p_ok, n_ok) is not None

    # 4-D and 6-D Particle: off-stamp vs exact
    truth_4d = GroundTruthPath([GroundTruthState([10., 1., 20., 2.], timestamp=at(s)) for s in (0., 1.)], id="x4")
    for ndim, truth in ((4, truth_4d), (6, truth_6d)):
        (p_off, n_off, _), = _frames([(at(1), [track("p", cloud(0.5, ndim=ndim))])],
                                     truths=[truth], gospa=(200., 1.))
        assert n_off == 1 and np.isnan(truth_rows(p_off, n_off)).all() and scene_of(p_off, n_off) is None
        (p_ok, n_ok, _), = _frames([(at(1), [track("p", cloud(1.0, ndim=ndim))])],
                                   truths=[truth], gospa=(200., 1.))
        assert n_ok == 1 and np.isfinite(truth_rows(p_ok, n_ok)).all() and scene_of(p_ok, n_ok) is not None


def test_off_stamp_prediction_future_state_and_backwards_scans():
    # Off-stamp prediction is not coasted; future update is skipped.
    scans = [
        (at(0), [track("a", update(0))]),
        (at(1), [track("a", prediction(0.5)), track("b", update(1.5))]),
    ]
    assert [n for _, n in one(scans, coast=True)] == [1, 0]

    # Backwards scan timestamps raise ValueError instead of moving the clock backwards.
    with pytest.raises(ValueError, match="backwards"):
        list(_frames([(at(1), [track("a", update(1))]), (at(0), [track("a", update(0))])]))


def test_compare_withholds_scene_trailer_only_for_off_stamp_side():
    from stonesoup.types.track import Track

    truth = moving_path("x", [(0., 0., 100.), (1., 100., 100.)])
    tracker_a = SimpleNamespace(
        detector=[(at(0), []), (at(1), [])],
        update_tracker=lambda stamp, _det: (
            stamp,
            [Track([update(0. if stamp == at(0) else 0.5, (0. if stamp == at(0) else 50., 100., 0., 0.))], id="a")],
        ),
    )
    tracker_b = SimpleNamespace(
        update_tracker=lambda stamp, _det: (
            stamp,
            [Track([update(0. if stamp == at(0) else 1.0, (0. if stamp == at(0) else 100., 100., 0., 0.))], id="b")],
        ),
    )
    (_, _, _), (packet, active, _) = list(_frames(tracker_a, truths=[truth], compare=tracker_b, gospa=(200., 1.)))
    assert packet[:4] == b"SSP1" and active == [1, 1]
    size_a, = struct.unpack_from("<I", packet, 4)
    left = packet[8:8 + size_a]
    size_b, = struct.unpack_from("<I", packet, 8 + size_a)
    right = packet[12 + size_a:12 + size_a + size_b]
    assert frame_time(left) == pytest.approx(1.0) and frame_time(right) == pytest.approx(1.0)
    assert np.isnan(truth_rows(left, 1)).all() and scene_of(left, 1) is None
    assert truth_rows(right, 1)[0] == pytest.approx([100., 100., 0., 0., 0., 0.])
    assert scene_of(right, 1) == pytest.approx([0., 0., 0, 0, 0])


# monitor() and MonitorHandle

def endless(error=None):
    """A tracker that yields empty scans forever, or raises error after one."""
    def scans():
        yield at(0), []
        if error:
            raise error
        n = 1
        while True:
            yield at(n), []
            n += 1
    return scans()


def test_stop_ends_a_running_monitor_without_error():
    handle = monitor(endless(), port=0, rate_hz=1000, block=False)
    assert handle.running and handle.url.startswith("ws://127.0.0.1:")
    handle.stop()
    assert not handle.running
    handle.wait()  # No error to re-raise.


def test_tracker_error_is_reraised_by_wait_and_stop():
    handle = monitor(endless(RuntimeError("boom")), port=0, rate_hz=1000, block=False)
    with pytest.raises(RuntimeError, match="boom"):
        handle.wait()
    with pytest.raises(RuntimeError, match="boom"):
        handle.stop()
    assert "failed" in handle._repr_html_()


def test_startup_failure_is_raised_by_monitor():
    first = monitor(endless(), port=0, rate_hz=1000, block=False)
    try:
        port = int(first.url.rsplit(":", 1)[1])
        with pytest.raises(OSError, match="already in use"):
            monitor(endless(), port=port, rate_hz=1000, block=False)
    finally:
        first.stop()


def test_monitor_validates_arguments():
    with pytest.raises(ValueError, match="truth_gate"):
        monitor(endless(), truth_gate=0, block=False)
    with pytest.raises(ValueError, match="rate_hz"):
        monitor(endless(), rate_hz=float("nan"), block=False)
    with pytest.raises(ValueError, match="gospa_cutoff"):
        monitor(endless(), gospa_cutoff=-1, block=False)
    with pytest.raises(ValueError, match="gospa_order"):
        monitor(endless(), gospa_order=0.5, block=False)
    with pytest.raises(ValueError, match="gospa_order"):
        monitor(endless(), gospa_order=11, block=False)
    with pytest.raises(TypeError):
        monitor(endless(), compare=endless(), block=False)


def test_blocking_monitor_refuses_a_running_event_loop():
    import asyncio

    async def run():
        monitor(endless(), port=0)

    with pytest.raises(RuntimeError, match="block=False"):
        asyncio.run(run())


def test_handle_type():
    handle = monitor(endless(), port=0, rate_hz=1000, block=False)
    try:
        assert isinstance(handle, MonitorHandle)
        assert handle.hosted_url.startswith("https://maxmil45.github.io/StoneSoup/?producer=ws%3A")
    finally:
        handle.stop()


# Particle states: moment matching, and rows without a NIS.

NO_SCORE = 4


def cloud(seconds, seed=1, ndim=4, spread=3.0, measurement="particles", miss=2.0):
    """A ParticleStateUpdate of 300 particles, plus the moments the monitor should draw."""
    rng = np.random.default_rng(seed)
    centre = np.array([10., 1., 20., 2., 300., 0.][:ndim])
    particles = centre[:, None] + spread * rng.standard_normal((ndim, 300))
    weight = rng.random(300)
    weight /= weight.sum()
    stamp = at(seconds)
    model = LinearGaussian(ndim, [0, 2], np.eye(2))
    detection = Detection(np.array([[10. + miss], [20.]]), timestamp=stamp, measurement_model=model)
    prior = ParticleStatePrediction(StateVectors(particles), weight=weight, timestamp=stamp)
    expected = None
    if measurement == "particles":
        # The predicted measurement carries noise, as Stone Soup's ParticleUpdater produces.
        predicted = particles[[0, 2]] + rng.standard_normal((2, 300))
        expected = ParticleMeasurementPrediction(StateVectors(predicted), weight=weight, timestamp=stamp)
    elif measurement == "degenerate":
        expected = ParticleMeasurementPrediction(StateVectors(np.ones((2, 300))), weight=weight, timestamp=stamp)
    state = ParticleStateUpdate(StateVectors(particles), weight=weight,
                                hypothesis=SingleHypothesis(prior, detection, expected), timestamp=stamp)
    return state


def test_particle_state_is_drawn_as_its_weighted_mean_and_covariance():
    state = cloud(0)
    (rows, n), = one([(at(0), [track("p", state)])])
    assert n == 1 and rows[0][3] == 2 and rows[0][2] == 0
    assert rows[0][STATE] == pytest.approx(tuple(np.asarray(state.mean).ravel()) + (0, 0), rel=1e-5)
    covar = np.asarray(state.covar)
    assert rows[0][COVAR][0] == pytest.approx(covar[0, 0], rel=1e-5)  # (0,0)
    assert rows[0][COVAR][6] == pytest.approx(covar[1, 1], rel=1e-5)  # (1,1)
    assert rows[0][COVAR][1] == pytest.approx(covar[0, 1], rel=1e-5)  # (0,1)
    assert rows[0][COVAR][18] == 1 and rows[0][COVAR][20] == 1  # Padded vertical axis


def test_particle_nis_uses_the_measurement_prediction_moments():
    state = cloud(0, miss=2.)
    prediction = state.hypothesis.measurement_prediction
    delta = np.array([12., 20.]) - np.asarray(prediction.mean).ravel()
    expected = float(delta @ np.linalg.solve(np.asarray(prediction.covar), delta))
    (rows, _), = one([(at(0), [track("p", state)])])
    assert rows[0][NIS] == pytest.approx(expected, rel=1e-4)
    assert rows[0][AVG] == pytest.approx(expected, rel=1e-4)


def test_six_dimensional_particle_state_passes_through():
    state = cloud(0, ndim=6)
    (rows, _), = one([(at(0), [track("p", state)])])
    assert rows[0][STATE] == pytest.approx(tuple(np.asarray(state.mean).ravel()), rel=1e-5)


def test_particle_update_without_a_measurement_prediction_has_no_score():
    state = cloud(0, measurement=None)
    (rows, n), = one([(at(0), [track("p", state)])])
    assert n == 1 and rows[0][2] == NO_SCORE and rows[0][3] == 2
    assert all(np.isnan(rows[0][NIS:BOUND + 1]))
    assert rows[0][STATE][0] == pytest.approx(float(np.asarray(state.mean).ravel()[0]), rel=1e-5)


def test_singular_particle_innovation_covariance_has_no_score_instead_of_failing():
    (rows, _), = one([(at(0), [track("p", cloud(0, measurement="degenerate"))])])
    assert rows[0][2] == NO_SCORE and np.isnan(rows[0][NIS])


def test_a_gaussian_track_with_a_bad_innovation_is_unscored_unless_strict():
    state = update(0)
    state.hypothesis.measurement_prediction.covar[:] = 0
    with pytest.raises(np.linalg.LinAlgError):
        one([(at(0), [track("g", state)])], strict=True)
    with pytest.warns(UserWarning, match="can't score"):
        (rows, n), = one([(at(0), [track("g", state)])])
    assert n == 1 and rows[0][2] == NO_SCORE


def test_unscored_rows_do_not_touch_the_anis_window():
    scans = [(at(0), [track("p", cloud(0, seed=1, miss=2.))]),
             (at(1), [track("p", cloud(1, seed=2, measurement=None))]),
             (at(2), [track("p", cloud(2, seed=3, miss=2.))])]
    (first, _), (blank, _), (third, _) = one(scans)
    assert blank[0][2] == NO_SCORE and not blank[0][2] & 1
    assert third[0][2] & NO_SCORE == 0
    assert third[0][AVG] == pytest.approx((first[0][NIS] + third[0][NIS]) / 2, rel=1e-4)


def test_unscored_track_coasts_with_flags_for_both():
    scans = [(at(0), [track("p", cloud(0, measurement=None))]),
             (at(1), [track("p", ParticleStatePrediction(cloud(1).state_vector, weight=cloud(1).weight,
                                                         timestamp=at(1)))])]
    (_, _), (coast, n) = one(scans, coast=True)
    assert n == 1 and coast[0][2] == COASTING | NO_SCORE and np.isnan(coast[0][AVG])
    (_, _), (_, n) = one(scans, coast=False)
    assert n == 0


def test_scored_particle_track_coasts_like_a_gaussian_one():
    scans = [(at(0), [track("p", cloud(0, miss=2.))]),
             (at(1), [track("p", ParticleStatePrediction(cloud(1).state_vector, weight=cloud(1).weight,
                                                         timestamp=at(1)))])]
    (first, _), (coast, _) = one(scans, coast=True)
    assert coast[0][2] == COASTING
    assert coast[0][NIS:BOUND + 1] == first[0][NIS:BOUND + 1]


def test_degenerate_particle_cloud_is_still_drawable():
    state = cloud(0, spread=0.0)  # Every particle identical, so the sample covariance is zero
    (rows, n), = one([(at(0), [track("p", state)])])
    assert n == 1 and all(np.isfinite(rows[0][STATE])) and rows[0][COVAR][0] > 0


def test_particle_and_gaussian_tracks_share_a_scan():
    scan = [track("g", update(0, miss=2.)), track("p", cloud(0))]
    (rows, n), = one([(at(0), scan)])
    assert n == 2 and rows[0][3] == rows[1][3] == 2


def update_dof(seconds, dof, nis, state=(10., 1., 20., 2., 30., 3.)):
    """A Gaussian update with `dof` measured position axes whose NIS is exactly `nis`."""
    ndim = len(state)
    stamp = at(seconds)
    model = LinearGaussian(ndim, [0, 2, 4][:dof], np.eye(dof))
    vector = np.array(state, dtype=float).reshape(-1, 1)
    prior = GaussianStatePrediction(vector, np.eye(ndim), timestamp=stamp)
    miss = np.zeros((dof, 1))
    miss[0] = np.sqrt(nis)  # S = I, so NIS = miss squared
    detection = Detection(miss, timestamp=stamp, measurement_model=model)
    expected = GaussianMeasurementPrediction(np.zeros((dof, 1)), np.eye(dof), timestamp=stamp)
    return GaussianStateUpdate(vector, np.eye(ndim), SingleHypothesis(prior, detection, expected),
                               timestamp=stamp)


def test_each_row_carries_its_own_measurement_dof():
    scan = [track("a", update_dof(0, 2, 1.)), track("b", update_dof(0, 3, 1.))]
    (rows, n), = one([(at(0), scan)])
    assert n == 2 and [r[3] for r in rows] == [2, 3]


def test_measurement_dof_may_change_within_one_track():
    scans = [(at(i), [track("a", update_dof(i, 3 if i % 2 else 2, 1.))]) for i in range(4)]
    assert [rows[0][3] for rows, _ in one(scans)] == [2, 3, 2, 3]


def test_anis_window_spanning_a_dof_change_uses_the_summed_dof():
    from scipy.stats import chi2

    nis, dofs = [1., 4., 2., 9., 5.], [2, 2, 3, 3, 2]
    scans = [(at(i), [track("a", update_dof(i, d, v))]) for i, (v, d) in enumerate(zip(nis, dofs))]
    results = one(scans)
    for i, (rows, _) in enumerate(results):
        n = i + 1
        row = rows[0]
        assert row[3] == dofs[i] and row[NIS] == pytest.approx(nis[i])
        assert row[AVG] == pytest.approx(sum(nis[:n]) / n)
        assert row[BOUND] == pytest.approx(chi2.ppf(.95, sum(dofs[:n])) / n, rel=1e-5)
    # The 3-DOF bound would be wrong here: a 2-DOF row contributes 2 degrees of freedom, not 3.
    assert results[-1][0][0][BOUND] != pytest.approx(chi2.ppf(.95, 3 * 5) / 5, rel=1e-3)


def test_anis_window_drops_old_dofs_when_it_slides():
    from scipy.stats import chi2

    dofs = [3] * 10 + [2] * 10  # A full window of 3-DOF rows is replaced one row at a time
    scans = [(at(i), [track("a", update_dof(i, d, 2.))]) for i, d in enumerate(dofs)]
    rows = [r[0] for r, _ in one(scans)]
    assert rows[9][BOUND] == pytest.approx(chi2.ppf(.95, 30) / 10, rel=1e-5)
    assert rows[14][BOUND] == pytest.approx(chi2.ppf(.95, 5 * 3 + 5 * 2) / 10, rel=1e-5)
    assert rows[19][BOUND] == pytest.approx(chi2.ppf(.95, 20) / 10, rel=1e-5)


def test_anis_alert_follows_the_mixed_bound():
    from scipy.stats import chi2

    # Average NIS 4.5 over two 2-DOF rows: bound chi2(4)/2 = 4.744, so no alert.
    # After a 3-DOF row it is 3 values of 4.5 over chi2(7)/3 = 4.676, still none; 4.8 alerts.
    low = [(at(i), [track("a", update_dof(i, d, 4.5))]) for i, d in enumerate([2, 2, 3])]
    assert [rows[0][2] for rows, _ in one(low)] == [0, 0, 0]
    high = [(at(i), [track("a", update_dof(i, d, 4.8))]) for i, d in enumerate([2, 2, 3])]
    assert [rows[0][2] for rows, _ in one(high)] == [0, 1, 1]  # One 2-DOF row: bound 5.99
    assert chi2.ppf(.95, 4) / 2 < 4.8 and chi2.ppf(.95, 7) / 3 < 4.8


def test_coasting_row_repeats_the_dof_of_its_last_update():
    scans = [(at(0), [track("a", update_dof(0, 2, 1.))]), (at(1), [track("a", prediction(1, 6))])]
    (first, _), (coast, _) = one(scans, coast=True)
    assert coast[0][2] == COASTING and coast[0][3] == first[0][3] == 2
    assert coast[0][BOUND] == first[0][BOUND]


def test_mixed_dimensions_with_particle_rows():
    odd = cloud(0, measurement="none")  # No predicted measurement, so the DOF comes from the model
    odd.hypothesis.measurement.measurement_model = LinearGaussian(4, [0, 1, 2], np.eye(3))
    odd.hypothesis.measurement.state_vector = np.zeros((3, 1))
    (rows, n), = one([(at(0), [track("g", update(0)), track("p", odd)])])
    assert n == 2 and [r[3] for r in rows] == [2, 3]


# Trackers built from Stone Soup's own components.

def planar_run(predictor, updater, prior, associate=None, empty=()):
    """Scans of one 2D track run by the given components, over one detection a second."""
    from stonesoup.types.track import Track

    rng = np.random.default_rng(3)
    model = updater.measurement_model
    path = Track([prior])
    for k in range(6):
        near = Detection(rng.normal([[10. * k], [0.]], 5), timestamp=at(k), measurement_model=model)
        if associate is None:
            path.append(updater.update(SingleHypothesis(predictor.predict(path, timestamp=at(k)), near)))
        else:
            path.append(updater.update(associate({path}, set() if k in empty else {near}, at(k))[path]))
        yield at(k), {path}


def planar_models():
    from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity

    return (CombinedLinearGaussianTransitionModel([ConstantVelocity(0.1)] * 2),
            LinearGaussian(4, [0, 2], np.eye(2) * 25))


@pytest.mark.parametrize("joint", [False, True])
def test_pda_and_jpda_tracks_are_drawn_without_a_score(joint):
    from stonesoup.dataassociator.probability import JPDA, PDA
    from stonesoup.hypothesiser.probability import PDAHypothesiser
    from stonesoup.predictor.kalman import KalmanPredictor
    from stonesoup.updater.kalman import KalmanUpdater
    from stonesoup.updater.probability import PDAUpdater

    motion, sensor = planar_models()
    predictor = KalmanPredictor(motion)
    hypothesiser = PDAHypothesiser(predictor, KalmanUpdater(sensor), clutter_spatial_density=1e-6, prob_detect=0.9)
    prior = GaussianState([0, 10, 0, 0], np.diag([25., 1., 25., 1.]), timestamp=at(-1))
    scans = list(planar_run(predictor, PDAUpdater(sensor), prior, (JPDA if joint else PDA)(hypothesiser).associate,
                            empty={3}))
    states = list(next(iter(scans[0][1])))[1:]
    # Hand each scan its own state, since the generator above has already run to the end.
    results = one([(stamp, [track("a", state)]) for (stamp, _), state in zip(scans, states)], coast=True)
    assert [n for _, n in results] == [1] * 6
    missed = [not any(state.hypothesis) for state in states]  # Every detection was absent or outside the gate
    assert missed[3] and not all(missed)
    assert [rows[0][2] for rows, _ in results] == [NO_SCORE | COASTING * miss for miss in missed]
    for (rows, _), state in zip(results, states):
        assert rows[0][3] == 2 and np.isnan(rows[0][NIS])
        assert rows[0][STATE][:4] == pytest.approx(np.ravel(state.state_vector).astype(float), rel=1e-5, abs=1e-5)


def test_blended_update_after_a_scored_one_is_not_called_coasting():
    from stonesoup.types.multihypothesis import MultipleHypothesis

    blended = update(1)
    blended.hypothesis = MultipleHypothesis([blended.hypothesis])
    (_, _), (rows, n) = one([(at(0), [track("a", update(0))]), (at(1), [track("a", blended)])])
    assert n == 1 and rows[0][2] == NO_SCORE


def test_particle_update_with_several_hypotheses_is_drawn():
    from stonesoup.types.multihypothesis import MultipleHypothesis

    state = cloud(0)
    state.hypothesis = MultipleHypothesis([state.hypothesis])
    (rows, n), = one([(at(0), [track("p", state)])])
    assert n == 1 and rows[0][2] == NO_SCORE


def test_square_root_filter_scores_like_the_kalman_filter():
    from stonesoup.predictor.kalman import KalmanPredictor, SqrtKalmanPredictor
    from stonesoup.types.state import SqrtGaussianState
    from stonesoup.updater.kalman import KalmanUpdater, SqrtKalmanUpdater

    motion, sensor = planar_models()
    plain = one(planar_run(KalmanPredictor(motion), KalmanUpdater(sensor),
                           GaussianState([0, 10, 0, 0], np.diag([25., 1., 25., 1.]), timestamp=at(-1))))
    root = one(planar_run(SqrtKalmanPredictor(motion), SqrtKalmanUpdater(sensor),
                          SqrtGaussianState([0, 10, 0, 0], np.diag([5., 1., 5., 1.]), timestamp=at(-1))))
    assert [n for _, n in root] == [1] * 6
    for (a, _), (b, _) in zip(plain, root):
        assert b[0][2] == a[0][2] and b[0][STATE.start:] == pytest.approx(a[0][STATE.start:], rel=1e-4, abs=1e-4)


def test_unsupported_state_is_left_out_with_a_warning():
    from stonesoup.types.state import EnsembleState

    ensemble = EnsembleState(StateVectors(np.random.default_rng(0).normal(size=(4, 20))), timestamp=at(0))
    with pytest.warns(UserWarning, match="EnsembleState"):
        (_, n), = one([(at(0), [track("e", ensemble), track("ok", update(0))])])
    assert n == 1


def test_stream_writes_nan_scores_for_unscored_rows():
    from stonesoup_webgpu import StoneSoupWebGPUStream

    stream = StoneSoupWebGPUStream(dof=2)
    gaussian = GaussianState(np.array([[1.], [0.], [2.], [0.], [3.], [0.]]), np.eye(6))
    packet = stream.plot_tracks({1: gaussian}, {}, 0., unscored={1})
    (row,) = unpack_frame(packet)[2]
    assert row[2] == NO_SCORE and all(np.isnan(row[NIS:BOUND + 1])) and 1 not in stream.history
    with pytest.raises(ValueError, match="Missing NIS"):
        stream.plot_tracks({1: gaussian}, {}, 0.05)


def test_origin_is_validated_and_sent_as_metadata():
    from stonesoup_webgpu.monitor import _origin
    assert _origin(None) is None
    assert _origin((51.47, -0.4543)) == {"lat": 51.47, "lon": -0.4543}
    assert _origin((51.47, -0.4543, "LHR")) == {"lat": 51.47, "lon": -0.4543, "name": "LHR"}
    for bad in [(91, 0), (0, -181), (float("nan"), 0), (1,), (1, 2, 3), (1, 2, "x", 4), "ab", 5]:
        with pytest.raises(ValueError, match="origin"):
            _origin(bad)
    with pytest.raises(ValueError, match="origin"):
        monitor(endless(), origin=(0, 200), block=False)


def test_origin_appears_in_served_metadata():
    import json
    from urllib.request import urlopen
    handle = monitor(endless(), port=0, rate_hz=1000, block=False, origin=(51.47, -0.4543, "LHR"))
    try:
        with urlopen(handle.url.replace("ws://", "http://") + "/metadata", timeout=5) as response:
            assert json.load(response)["origin"] == {"lat": 51.47, "lon": -0.4543, "name": "LHR"}
    finally:
        handle.stop()


def test_story_is_validated_and_appears_in_served_metadata():
    import json
    from urllib.request import urlopen
    story = {"title": "T", "question": "Q?", "captions": [{"time": 1, "text": "ok", "track": 2}, {"time": -1, "text": "bad"}]}
    handle = monitor(endless(), port=0, rate_hz=1000, block=False, story=story)
    try:
        with urlopen(handle.url.replace("ws://", "http://") + "/metadata", timeout=5) as response:
            assert json.load(response)["story"] == {
                "title": "T", "question": "Q?", "captions": [{"time": 1, "text": "ok", "track": 2}]}
    finally:
        handle.stop()
    handle = monitor(endless(), port=0, rate_hz=1000, block=False, story={"title": ""})
    try:
        with urlopen(handle.url.replace("ws://", "http://") + "/metadata", timeout=5) as response:
            assert "story" not in json.load(response)
    finally:
        handle.stop()


def test_overlays_are_validated_against_the_origin_and_appear_in_served_metadata():
    import json
    from urllib.request import urlopen
    overlays = [
        {"kind": "runway", "name": "09L", "points": [[51.4775, -0.4614], [51.4777, -0.4333]]},
        {"kind": "road", "points_enu_m": [[0, 0], [10, 5]]},
        {"kind": "river", "points_enu_m": [[0, 0], [10, 5]]},
    ]
    for origin, kept in (((51.47, -0.4543), 2), (None, 1)):
        handle = monitor(endless(), port=0, rate_hz=1000, block=False, origin=origin, overlays=overlays)
        try:
            with urlopen(handle.url.replace("ws://", "http://") + "/metadata", timeout=5) as response:
                served = json.load(response)["overlays"]
            assert len(served) == kept and served[-1] == overlays[1]
        finally:
            handle.stop()
    handle = monitor(endless(), port=0, rate_hz=1000, block=False, overlays=[{"kind": "river"}])
    try:
        with urlopen(handle.url.replace("ws://", "http://") + "/metadata", timeout=5) as response:
            assert "overlays" not in json.load(response)
    finally:
        handle.stop()


def test_slow_notebook_subscriber():
    handle = monitor([(at(i), []) for i in range(5)], port=0, rate_hz=1000, block=False)
    handle.wait()
    assert [handle._poll()[0]["metadata"]["tick"] for _ in range(2)] == [3, 4]
    assert handle._poll()[0]["ended"] == "Monitor stopped"
    handle._error = ValueError("tracker failure")
    assert handle._poll()[0]["ended"] == "tracker failure"


@pytest.mark.parametrize("dimension", [4, 6])
def test_original_state_dimensions(dimension):
    from stonesoup_webgpu.reader import decode_message

    truth = GroundTruthPath([GroundTruthState([0]*dimension, timestamp=at(0))])
    message, _, _ = next(_frames([(at(0), [track("a", update(0))])], truths=[truth], extensions=True))
    row = decode_message(message).tracks[0]
    assert (row.state_dim, row.truth_dim, row.jitter) == (4, dimension, 0)
    assert row.nees == 505 if dimension == 4 else np.isnan(row.nees)


def planar_tracks(count):
    """Endless scans of 2D Kalman tracks whose models match their targets, so their NEES is chi-square(4)."""
    rng = np.random.default_rng(4)
    F = np.kron(np.eye(2), [[1, 1], [0, 1]])
    Q = np.kron(np.eye(2), [[1 / 3, 1 / 2], [1 / 2, 1]])
    model = LinearGaussian(4, [0, 2], np.eye(2) * 25)
    H, R = model.matrix(), model.covar()
    start = np.zeros(4), np.diag([25., 1., 25., 1.])
    truths = [GroundTruthPath([GroundTruthState(np.r_[1000. * i, 0, 0, 0] + rng.multivariate_normal(*start),
                                                timestamp=at(-1))]) for i in range(count)]
    beliefs = [(np.r_[1000. * i, 0, 0, 0], start[1]) for i in range(count)]

    def scans():
        k = 0
        while True:
            rows = []
            for i, path in enumerate(truths):
                x = F @ np.ravel(path[-1].state_vector) + rng.multivariate_normal(np.zeros(4), Q)
                path.append(GroundTruthState(x, timestamp=at(k)))
                mean, P = F @ beliefs[i][0], F @ beliefs[i][1] @ F.T + Q
                S = H @ P @ H.T + R
                gain = P @ H.T @ np.linalg.inv(S)
                z = H @ x + rng.multivariate_normal(np.zeros(2), R)
                hypothesis = SingleHypothesis(
                    GaussianStatePrediction(mean, P, timestamp=at(k)),
                    Detection(z, timestamp=at(k), measurement_model=model),
                    GaussianMeasurementPrediction(H @ mean, S, timestamp=at(k)))
                P = P - gain @ S @ gain.T
                beliefs[i] = mean + gain @ (z - H @ mean), (P + P.T) / 2
                rows.append(track(str(i), GaussianStateUpdate(*beliefs[i], hypothesis, timestamp=at(k))))
            yield at(k), rows
            k += 1
    return scans(), truths


def test_consistent_2d_tracks_stay_inside_their_anees_band_by_default():
    from itertools import islice

    from scipy.stats import chi2

    from stonesoup_webgpu.reader import decode_message

    scans, truths = planar_tracks(25)
    outside = 0
    for packet, _, _ in _frames(islice(scans, 200), truths, extensions=None):
        rows = decode_message(packet).tracks
        assert len(rows) == 25 and {(t.state_dim, t.truth_dim) for t in rows} == {(4, 4)}
        low, high = chi2.ppf([0.025, 0.975], sum(t.state_dim for t in rows)) / len(rows)
        outside += not low <= sum(t.nees for t in rows) / len(rows) <= high
    assert outside < 40  # about 10 expected; 6D bounds put about 180 outside


@pytest.mark.parametrize("extensions, state_dim", [({}, 4), ({"extensions": False}, 6)])
@pytest.mark.parametrize("compare", [False, True])
def test_monitor_sends_2d_dimensions_with_truth(extensions, state_dim, compare):
    import json
    from urllib.request import urlopen

    from websockets.sync.client import connect

    from stonesoup_webgpu.reader import decode_message

    truths = [GroundTruthPath([GroundTruthState([0] * 4, timestamp=at(i)) for i in range(500)])]
    scans = [(at(i), [track("a", update(i))]) for i in range(500)]
    if compare:
        for t in (t for _, rows in scans for t in rows):
            t.state_vector = t.state.state_vector
        by_time = dict(scans)
        side = {"update_tracker": lambda stamp, _: (stamp, list(by_time[stamp]))}
        tracker = SimpleNamespace(detector=[(stamp, set()) for stamp, _ in scans], **side)
        extensions = {**extensions, "compare": SimpleNamespace(**side)}
    else:
        tracker = scans
    handle = monitor(tracker, truths=truths, port=0, rate_hz=50, block=False, **extensions)
    try:
        root = "ws://" + handle.url.split("/")[2]
        for path in ("/", "/compare"):
            with connect(root + path) as ws:
                frame = decode_message(ws.recv(timeout=5))
            sides = frame.pair or [frame]
            assert len(sides) == (2 if compare and path == "/compare" else 1)
            assert [t.state_dim for s in sides for t in s.tracks] == [state_dim] * len(sides)
        with urlopen(root.replace("ws://", "http://") + "/metadata", timeout=5) as response:
            assert json.load(response)["format_version"] == (2 if state_dim == 4 else 1)
    finally:
        handle.stop()


def test_automatic_envelope_leaves_other_streams_unchanged():
    solid = update(0, (1., 2., 3., 4., 5., 6.))
    truth = GroundTruthPath([GroundTruthState([0] * 6, timestamp=at(0))])
    for state, truths in [(solid, [truth]), (solid, None), (update(0), None)]:
        streams = [[p for p, _, _ in _frames([(at(0), [track("a", state)])], truths, extensions=mode)]
                   for mode in (None, False)]
        assert streams[0] == streams[1] and streams[0][0][:4] == b"SS01"
