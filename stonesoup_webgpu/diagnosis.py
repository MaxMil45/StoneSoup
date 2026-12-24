"""Explain an existing high ANIS flag from the same ten updates."""

from typing import NamedTuple

from stonesoup.models.measurement.linear import LinearGaussian


class Miss(NamedTuple):
    # Complex numbers encode east + i*north. Multiplication by conjugate heading
    # rotates a displacement into forward + i*left in the target frame.
    raw: complex
    white: complex
    velocity: complex
    sensor: str | int | None


UNCLEAR, LEFT, RIGHT, BIAS, NOISE = range(5)


def sample(measurement, delta, solved, state, mapping=None):
    model = measurement.measurement_model
    axes = tuple(mapping[::2]) if mapping else (0, 2, 4)
    if type(model) is not LinearGaussian or tuple(model.mapping) not in (axes[:2], axes):
        return None
    sensor = (getattr(measurement, "metadata", None) or {}).get("sensor_id")
    if type(sensor) not in (str, int) or sensor == "":
        sensor = None
    v = state.state_vector
    return Miss(complex(delta[0], delta[1]), complex(solved[0], solved[1]), complex(v[1, 0], v[3, 0]), sensor)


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
    ):
        return LEFT if bend > 0 else RIGHT
    return UNCLEAR


def diagnose(alerts):
    """Only complete, contiguous histories for tracks already flagged by the encoder."""
    result = {}
    groups: dict = {}
    for key, rows in alerts.items():
        if len(rows) != 10 or any(r.sensor != rows[-1].sensor for r in rows):
            continue
        result[key] = _individual(rows)
        sensor = rows[-1].sensor
        if sensor is None:
            continue
        # A step in sensor coordinates that persists as the filter catches up.
        onset = next((i for i, r in enumerate(rows) if abs(r.white) > 3.5), len(rows))
        if 2 <= onset <= 7 and all(abs(r.white) > 2 for r in rows[onset:]):
            groups.setdefault((sensor, onset), []).append(key)
    for (_, onset), keys in groups.items():
        if len(keys) < 3:
            continue
        offsets = [r.raw for k in keys for r in alerts[k][onset:]]
        common = sum(offsets) / len(offsets)
        vs = [alerts[k][-1].velocity for k in keys]
        if (
            all(abs(v - common) < 0.65 * abs(common) for v in offsets)
            and min(map(abs, vs)) > 1
            and abs(sum(v / abs(v) for v in vs)) < 0.8 * len(vs)
        ):
            result.update(dict.fromkeys(keys, BIAS))
    return result
