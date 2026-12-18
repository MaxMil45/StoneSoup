import numpy as np

from examples.seeded import track


def test_tutorial_score():
    rows = list(track())
    assert len(rows) == 100
    assert round(float(np.mean([row[2] for row in rows])), 6) == 2.562613
