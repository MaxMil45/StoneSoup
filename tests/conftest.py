"""Shared fixtures. pytest puts the repo root and backend/ on sys.path (see pyproject.toml)."""
from itertools import islice

import pytest

from stream import StoneSoupWebGPUStream, simulation


@pytest.fixture(scope="session")
def packets():
    def make(scenario):
        return simulation(StoneSoupWebGPUStream(), scenario=scenario, compare=True)
    return make


@pytest.fixture(scope="session")
def linear_packets(packets):
    return list(packets("linear"))


@pytest.fixture(scope="session")
def radar_packets(packets):
    return list(islice(packets("radar"), 100))
