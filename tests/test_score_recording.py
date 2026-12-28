"""score() and ``stonesoup-webgpu score`` judge a saved recording."""

from math import isclose

import pytest
from test_updater_model import Tracker

from stonesoup_webgpu import record, score
from stonesoup_webgpu.viewer import cli


def test_a_recording_scores_like_the_run_it_was_made_from(tmp_path):
    path = tmp_path / "run.ssr"
    record(Tracker(), path)

    live, saved = score(Tracker()), score(path)

    assert (saved.scans, saved.nis.count, saved.nis.verdict) == (live.scans, live.nis.count, "overconfident")
    assert isclose(saved.nis.ratio, live.nis.ratio, rel_tol=1e-5)
    assert saved.alert_rate == live.alert_rate
    with pytest.raises(TypeError):
        score(path, truth_gate=10)


@pytest.mark.parametrize("args, code", [([], 0), (["--check"], 1)])
def test_check_sets_the_exit_code(tmp_path, monkeypatch, capsys, args, code):
    path = tmp_path / "run.ssr"
    record(Tracker(), path)
    monkeypatch.setattr("sys.argv", ["stonesoup-webgpu", "score", str(path), *args])

    with pytest.raises(SystemExit) as stop:
        cli()

    assert stop.value.code == code
    assert "overconfident" in capsys.readouterr().out


def test_a_file_that_is_no_recording_is_an_error(tmp_path, monkeypatch, capsys):
    path = tmp_path / "bad.ssr"
    path.write_bytes(b"SSR2\xff\xff\xff\xff")
    monkeypatch.setattr("sys.argv", ["stonesoup-webgpu", "score", str(path)])

    with pytest.raises(SystemExit) as stop:
        cli()

    assert stop.value.code == 2
    assert "bad.ssr" in capsys.readouterr().err
