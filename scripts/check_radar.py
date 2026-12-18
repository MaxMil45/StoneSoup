"""Check published radar cells against the transmitted SSR2 recording."""

import hashlib
import platform
import sys
from importlib.metadata import version
from pathlib import Path

import numpy as np
from scipy.stats import chi2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from legacy_reader import open_session  # noqa: E402


def calibration(scale=1.0):
    # One independent whitened residual per trial, no rolling windows.
    rng = np.random.default_rng(42)
    for dof in (3, 6):
        scores = np.sum(rng.standard_normal((20000, dof)) ** 2, axis=1) / scale
        coverage = np.mean(scores <= chi2.ppf(0.95, dof))
        if abs(coverage - 0.95) > 0.008:
            raise ValueError(f"{dof} DOF coverage {coverage} outside 0.950 +/- 0.008")


def main():
    calibration()
    raw = (ROOT / "examples/radar.ssr").read_bytes()
    print("SHA256", hashlib.sha256(raw).hexdigest(), "Python", platform.python_version())
    print({p: version(p) for p in ("stonesoup", "numpy", "scipy")})
    frames, meta = open_session(raw)
    print("seed", meta.get("seed", 42), "exclude T-01, [0,5), [5,15), [0,40)")
    lines = (ROOT / "docs/performance.md").read_text(encoding="utf8").splitlines()
    for name, field in [("EKF", "ekf"), ("UKF", "sigma")]:
        rows = [[(t, y) for t, y in zip(getattr(f, field), f.truth) if t.id != 1] for f in frames]
        values = np.array(
            [[(t.nees, t.nis, np.linalg.norm(np.subtract(t.mean, y)[::2])) for t, y in scan] for scan in rows]
        )
        if values.shape != (800, 24, 3):
            raise ValueError(values.shape)
        n, nis, pos = values.transpose(2, 0, 1)
        high = n.mean(axis=1) > chi2.ppf(0.975, 144) / 24
        cells = [f"{x.mean():.2f}" for x in (n[:100], n[100:300], n)]
        cells += [
            f"{high[:100].mean():.1%}".replace("100.0%", "100%"),
            f"{high.mean():.1%}",
            f"{nis.mean():.3f}",
            f"{pos[:100].mean():.1f} m",
        ]
        print(name, cells)
        published = next(s for s in lines if s.startswith("| " + name + " |")).split("|")[2:-1]
        for i, (got, want) in enumerate(zip(cells, published, strict=True), 1):
            if got != want.strip():
                raise ValueError(f"{name} column {i}: {got} vs {want}")


if __name__ == "__main__":
    main()
