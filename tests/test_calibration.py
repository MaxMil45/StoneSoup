import pytest

from scripts.check_radar import calibration


def test_independent_gaussian_trials():
    calibration()
    with pytest.raises(ValueError, match="coverage"):
        calibration(scale=2)
