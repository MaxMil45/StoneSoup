"""Explain an existing high ANIS flag from the same ten updates."""

from math import hypot, sqrt
from typing import NamedTuple

import numpy as np
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.measurement.nonlinear import CartesianToBearingRange, CartesianToElevationBearingRange

from .detections import model_of


class Polar(NamedTuple):
    # What a radar measured minus what the track predicted, in predicted standard deviations.
    bearing: float
    range: float
    # The bearing and range these standard deviations stand for, in radians and metres.
    bearing_sd: float
    range_sd: float
    # The same per metre on the ground: multiplying a ground displacement by conjugate line gives
    # range + i*bearing in metres, and these turn its two parts into standard deviations.
    line: complex
    range_scale: float
    bearing_scale: float


class Miss(NamedTuple):
    # Complex numbers encode east + i*north. Multiplication by conjugate heading
    # rotates a displacement into forward + i*left in the target frame.
    raw: complex
    white: complex
    velocity: complex
    sensor: str | int | None
    polar: Polar | None = None


RADARS = (CartesianToBearingRange, CartesianToElevationBearingRange)
UNCLEAR, LEFT, RIGHT, BIAS, NOISE, BEARING, RANGE, CLOCK = range(8)

# Past this predicted bearing error (11 degrees) an arc is no longer close to a straight line, so the
# misses of a radar can't be read as east and north. A target passing close to the radar gets there.
MAX_BEARING_SD = 0.2


def _radar(model, delta, covar, state):
    """East and north miss, whitened miss and polar miss of one range and bearing update, or None."""
    if any(model.rotation_offset.ravel()[:2]):
        return None  # Only a radar turned about the vertical measures bearing in the ground plane.
    # Elevation, if there is one, comes first.
    bearing, distance = (float(x) for x in delta[-2:])
    (var_b, cross), (_, var_r) = ((float(x) for x in row[-2:]) for row in covar[-2:])
    if var_b > MAX_BEARING_SD**2:
        return None
    # The state is in viewer order here, and an elevation model has a third axis.
    offset = [float(x) for x in model.translation_offset.ravel()]
    place = [float(state.state_vector[2 * i, 0]) - offset[i] for i in range(delta.size)]
    ground = hypot(*place[:2])
    if not ground:
        return None
    line = complex(*place[:2]) / ground
    slope = ground / hypot(*place)
    sd_b, sd_r = sqrt(var_b), sqrt(var_r)
    raw = line * complex(distance * slope, bearing * ground)
    white = line * complex((distance - cross / var_b * bearing) / sqrt(var_r - cross**2 / var_b), bearing / sd_b)
    return raw, white, Polar(bearing / sd_b, distance / sd_r, sd_b, sd_r, line, slope / sd_r, 1 / (ground * sd_b))


def sample(measurement, delta, solved, state, mapping=None, covar=None, model=None):
    model = model_of(measurement, model)
    axes = tuple(mapping[::2]) if mapping else (0, 2, 4)
    if type(model) not in (LinearGaussian, *RADARS) or tuple(model.mapping) not in (axes[:2], axes):
        return None
    if type(model) is LinearGaussian:
        found = complex(delta[0], delta[1]), complex(solved[0], solved[1]), None
    elif covar is None or (found := _radar(model, delta, covar, state)) is None:
        return None
    sensor = (getattr(measurement, "metadata", None) or {}).get("sensor_id")
    if type(sensor) not in (str, int) or sensor == "":
        sensor = None
    v = state.state_vector
    raw, white, polar = found
    return Miss(raw, white, complex(v[1, 0], v[3, 0]), sensor, polar)


def _individual(rows):
    z = [r.white for r in rows]
    mean = sum(z) / len(z)
    centered = [v - mean for v in z]
    power = [abs(v) ** 2 for v in centered]
    total = sum(power)
    # Smaller eigenvalue of the centred 2D covariance, in predicted variance units.
    minor = (total - abs(sum(v * v for v in centered))) / (2 * (len(z) - 1))
    lag = sum((a.conjugate() * b).real for a, b in zip(centered, centered[1:]))
    # Require diffuse scatter, little drift or serial dependence and no dominant outlier.
    if (
        minor > 3
        and minor * (len(z) - 1) > total / 4
        and abs(mean) ** 2 < total / 80
        and max(power) < 0.4 * total
        and abs(lag) < 0.35 * total
    ):
        return NOISE

    # Demand a bend in the estimated course (~7 degrees), fairly steady
    # speed and growing lateral misses rather than a single abrupt step.
    speed = [abs(r.velocity) for r in rows]
    if min(speed) < 1 or min(speed) < 0.9 * max(speed):
        return UNCLEAR
    heading = [r.velocity / s for r, s in zip(rows, speed)]
    bend = (heading[-1] * heading[0].conjugate()).imag
    if abs(bend) < 0.12:
        return UNCLEAR
    sign = 1 if bend > 0 else -1
    across = [sign * (r.raw * h.conjugate()).imag for r, h in zip(rows, heading)]
    # A fixed displacement can steer the estimate too. Look for the
    # displacement itself to rotate in the same direction as the course.
    early = sum(r.raw for r in rows[-6:-3])
    late = sum(r.raw for r in rows[-3:])
    if (
        sign * (late * early.conjugate()).imag > 0.06 * abs(early) * abs(late)
        and all(a > 0.75 * abs(r.raw) and abs(r.white) > 2 for a, r in zip(across[-6:], rows[-6:]))
        and across[-1] > 2 * abs(across[0])
        and max(b - a for a, b in zip(across, across[1:])) < 0.55 * across[-1]
        # A radar's cross-range noise can bend the course after a jump, but the misses then shrink.
        and (rows[-1].polar is None or abs(late) > abs(early))
    ):
        return LEFT if bend > 0 else RIGHT
    return UNCLEAR


def _left_over(seen, columns):
    """The squared misses, in predicted variances, that the best multiple of the columns can't explain."""
    fit = np.linalg.lstsq(columns, seen, rcond=None)[0]
    return float(np.sum((seen - columns @ fit) ** 2))


def _on_ground(rows, way):
    """Displacements on the ground (east + i*north) as each row measures them, in predicted standard deviations."""
    if rows[0].polar is None:
        parts = [w * abs(r.white) / abs(r.raw) for w, r in zip(way, rows)]
        return np.array([p.real for p in parts] + [p.imag for p in parts])
    parts = [w * r.polar.line.conjugate() for w, r in zip(way, rows)]
    across = [r.polar.bearing_scale * p.imag for p, r in zip(parts, rows)]
    return np.array(across + [r.polar.range_scale * p.real for p, r in zip(parts, rows)])


def _shift_or_clock(rows):
    """Whether one time error explains the misses, and whether one shift on the ground fits better than that."""
    n = len(rows)
    polar = [r.polar for r in rows if r.polar is not None]
    seen = (
        np.array([p.bearing for p in polar] + [p.range for p in polar])
        if polar
        else _on_ground(rows, [r.raw for r in rows])
    )
    # A stamp that is late by t seconds makes every target look t seconds behind on its own path.
    path = _on_ground(rows, [r.velocity for r in rows])
    aside = _on_ground(rows, [1j * r.velocity for r in rows])
    rivals = [
        np.column_stack([_on_ground(rows, [w] * n) for w in (1, 1j)]),
        aside[:, None],
    ]
    if polar:
        blank = np.zeros(n)
        rivals += [
            np.concatenate(([1 / p.bearing_sd for p in polar], blank))[:, None],
            np.concatenate((blank, [1 / p.range_sd for p in polar]))[:, None],
        ]
    left = [_left_over(seen, columns) for columns in rivals]
    clock = _left_over(seen, path[:, None])
    late = -(seen[:n] * path[:n] + seen[n:] * path[n:]) / (path[:n] ** 2 + path[n:] ** 2)
    common = late.mean()
    return bool(np.all(np.abs(late - common) < 0.65 * abs(common)) and clock < 0.5 * min(left)), left[0] < clock


def _offset(rows):
    """Tell a radar's constant bearing or range offset from everything else that shifts tracks together."""
    polar = [r.polar for r in rows]
    bearing, distance = np.array([p.bearing for p in polar]), np.array([p.range for p in polar])
    seen, blank = np.concatenate((bearing, distance)), np.zeros(len(rows))
    # The rivals: one shift on the ground, one manoeuvre by every target, and one time error.
    rivals = []
    for way in (
        [1 for r in rows],
        [r.velocity / abs(r.velocity) for r in rows],
        [r.velocity for r in rows],
    ):
        step = np.array([w * p.line.conjugate() for w, p in zip(way, polar)])
        across, along = np.array([p.bearing_scale for p in polar]), np.array([p.range_scale for p in polar])
        columns = [np.concatenate((across * v.imag, along * v.real)) for v in (step, 1j * step)]
        rivals.append(_left_over(seen, np.column_stack(columns)))
    for code, own, other, scale in (
        (BEARING, bearing, distance, [1 / p.bearing_sd for p in polar]),
        (RANGE, distance, bearing, [1 / p.range_sd for p in polar]),
    ):
        actual = own / np.array(scale)
        common = actual.mean()
        column = np.concatenate((scale, blank) if code == BEARING else (blank, scale))
        if (
            np.all(np.abs(actual - common) < 0.65 * abs(common))
            and abs(other.sum()) < 0.25 * abs(own.sum())
            and _left_over(seen, column[:, None]) < 0.5 * min(rivals)
        ):
            return code
    return UNCLEAR


def diagnose(alerts):
    """Only complete, contiguous histories for tracks already flagged by the encoder."""
    result = {}
    groups: dict = {}
    for key, rows in alerts.items():
        if len(rows) != 10 or any(
            r.sensor != rows[-1].sensor or (r.polar is None) != (rows[-1].polar is None) for r in rows
        ):
            continue
        result[key] = _individual(rows)
        sensor = rows[-1].sensor
        if sensor is None:
            continue
        # A step in sensor coordinates that persists as the filter catches up.
        onset = next((i for i, r in enumerate(rows) if abs(r.white) > 3.5), len(rows))
        if 2 <= onset <= 7 and all(abs(r.white) > 2 for r in rows[onset:]):
            groups.setdefault((sensor, onset, rows[-1].polar is None), []).append(key)
    # One turning target doesn't disturb a radar's other tracks. When three or more of them alert together, a
    # turn needs half of them to agree.
    radars: dict = {}
    for key, rows in alerts.items():
        if rows[-1].polar is not None:
            radars.setdefault(rows[-1].sensor, []).append(key)
    for keys in radars.values():
        for side in (LEFT, RIGHT):
            turning = [k for k in keys if result.get(k) == side]
            if len(keys) >= 3 and 2 * len(turning) < len(keys):
                result.update(dict.fromkeys(turning, UNCLEAR))
    for (_, onset, linear), keys in groups.items():
        if len(keys) < 3:
            continue
        shifted = [r for k in keys for r in alerts[k][onset:]]
        if not linear and all(abs(r.velocity) > 1 for r in shifted) and (cause := _offset(shifted)):
            result.update(dict.fromkeys(keys, cause))
            continue
        clock, shift = _shift_or_clock(shifted) if all(abs(r.velocity) > 1 for r in shifted) else (False, True)
        if clock:
            result.update(dict.fromkeys(keys, CLOCK))
            continue
        offsets = [r.raw for r in shifted]
        common = sum(offsets) / len(offsets)
        vs = [alerts[k][-1].velocity for k in keys]
        if (
            shift
            and all(abs(v - common) < 0.65 * abs(common) for v in offsets)
            and min(map(abs, vs)) > 1
            and abs(sum(v / abs(v) for v in vs)) < 0.8 * len(vs)
        ):
            result.update(dict.fromkeys(keys, BIAS))
    return result
