"""The README's example runs as printed and shows what the README says it shows."""

import runpy
from pathlib import Path

import numpy as np
import pytest
from scipy.stats import chi2

import stonesoup_webgpu

root = Path(__file__).parents[1]
script = root / "examples" / "quickstart.py"


def test_readme_shows_the_script():
    code = script.read_text(encoding="utf8").split('"""', 2)[2].strip()
    assert code in (root / "README.md").read_text(encoding="utf8")


def test_alert_follows_the_turn(monkeypatch):
    calls = []
    monkeypatch.setattr(stonesoup_webgpu, "monitor", lambda tracker, **kwargs: calls.append((list(tracker), kwargs)))
    runpy.run_path(str(script))
    ((scans, options),) = calls
    (track,) = scans[-1][1]
    (truth,) = options["truths"]
    scores = []
    for state in track[1:]:
        predicted = state.hypothesis.measurement_prediction
        residual = np.asarray(state.hypothesis.measurement.state_vector - predicted.state_vector, float).ravel()
        scores.append(residual @ np.linalg.solve(np.asarray(predicted.covar, float), residual))
    limit = chi2.ppf(0.95, 30) / 10
    alerts = [k + 1 for k in range(9, 400) if np.mean(scores[k - 9 : k + 1]) > limit]
    first = next(k for k in alerts if k > 100)
    assert first / 10 == pytest.approx(11.8)
