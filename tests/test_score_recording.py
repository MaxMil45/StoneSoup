"""score() and ``stonesoup-webgpu score`` judge a saved recording."""

import io
import json
from math import isclose
from pathlib import Path

import pytest
from stonesoup_webgpu_codec import pack_frame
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


SOURCE = Path("examples/crossing.ssr").read_bytes()
START = 8 + int.from_bytes(SOURCE[4:8], "little")
INFO, BODY = json.loads(SOURCE[8:START]), SOURCE[START:]
FIRST = BODY[: 4 + int.from_bytes(BODY[:4], "little")]
EMPTY = pack_frame(0, 0.0, [])


def recording(info, body=BODY):
    info = info if isinstance(info, bytes) else json.dumps(info).encode()
    return b"SSR2" + len(info).to_bytes(4, "little") + info + body


def message(tmp_path, monkeypatch, capsys, data):
    path = tmp_path / "bad.ssr"
    path.write_bytes(data)
    monkeypatch.setattr("sys.argv", ["stonesoup-webgpu", "score", str(path)])
    with pytest.raises(SystemExit) as stop:
        cli()
    assert stop.value.code == 2
    return capsys.readouterr().err.strip().splitlines()[-1].partition("bad.ssr: ")[2]


DAMAGED = "The recording is damaged or incomplete"


@pytest.mark.parametrize(
    "data, expected",
    [
        (b"", "The file is empty"),
        (b"\x89PNG", "This is not a recording"),
        (b"SSR2", DAMAGED),
        (b"SSR2\xff\xff\xff\xff", DAMAGED),
        (SOURCE[:-1], DAMAGED),
        (recording(INFO, FIRST), "The recording is incomplete: it has 1 of its 40 scans"),
        (recording(INFO, b""), DAMAGED),
        (recording(b"{nope"), DAMAGED),
        (recording(b"\xff{}"), DAMAGED),
        (recording(b"[" * 60000), DAMAGED),
        (
            recording({}, b"\x28\0\0\0SSX1\x09\0\0\0\x1c\0\0\0" + bytes(28)),
            "A newer version made this recording. Update stonesoup-webgpu to read it",
        ),
        (
            recording({}, (len(EMPTY).to_bytes(4, "little") + EMPTY) * 1601),
            "The recording has more than 1,600 scans, the most that can be read",
        ),
        (b"SSR2" + bytes(32 * 1024 * 1024), "The recording is larger than 32 MiB, the most that can be opened"),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_a_bad_file_gets_a_plain_message(tmp_path, monkeypatch, capsys, data, expected):
    assert message(tmp_path, monkeypatch, capsys, data) == expected


def test_a_folder_and_a_missing_file_get_a_plain_message(tmp_path, monkeypatch, capsys):
    (tmp_path / "folder.ssr").mkdir()
    for name, expected in (("folder", "This is a folder, not a recording"), ("none", "No such file or directory")):
        monkeypatch.setattr("sys.argv", ["stonesoup-webgpu", "score", str(tmp_path / f"{name}.ssr")])
        with pytest.raises(SystemExit):
            cli()
        assert capsys.readouterr().err.strip().endswith(f"{name}.ssr: {expected}")


@pytest.mark.parametrize("extra", [{"filters": ["one"]}, {"filters": 7}, {"labels": [1]}, {"filters": None}])
def test_odd_metadata_does_not_stop_a_score(tmp_path, extra):
    path = tmp_path / "odd.ssr"
    path.write_bytes(recording({**INFO, **extra}))

    assert [s.nis for s in score(path)] == [s.nis for s in score("examples/crossing.ssr")]


def test_names_print_on_any_terminal(tmp_path, monkeypatch):
    path = tmp_path / "names.ssr"
    path.write_bytes(recording({**INFO, "filters": ["A \u2192 B\x1b[31m\n", "\u8ffd"]}))
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr("sys.argv", ["stonesoup-webgpu", "score", str(path)])
    monkeypatch.setattr("sys.stdout", out)

    with pytest.raises(SystemExit) as stop:
        cli()

    out.flush()
    text = out.buffer.getvalue().decode("cp1252")
    assert stop.value.code == 0 and "A \\u2192 B[31m: 40 scans" in text and "\x1b" not in text


@pytest.mark.parametrize("path", sorted(Path("examples").glob("*.ssr")), ids=lambda path: path.stem)
def test_every_bundled_recording_scores(path):
    found = score(path)

    for result in found if isinstance(found, tuple) else (found,):
        assert result.nis.count and result.scans
