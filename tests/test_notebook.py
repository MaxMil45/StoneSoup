"""Tests for self-contained notebook replay, standalone HTML export, and live widget assets."""

import base64
import html
import re
import struct
import sys
import warnings
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from stonesoup.types.groundtruth import GroundTruthPath, GroundTruthState
from stonesoup.types.state import GaussianState
from stonesoup.types.track import Track
from stonesoup_webgpu_codec import pack_recording

from stonesoup_webgpu import Replay, monitor, show, viewer
from stonesoup_webgpu.fixing import EXPLAINS, HIDES, UNSURE, Fix
from stonesoup_webgpu.notebook import (
    MAX_INLINE_BYTES,
    WARN_INLINE_BYTES,
    ReplayView,
    _document,
    _validate_recording,
)
from stonesoup_webgpu.reader import open_session
from stonesoup_webgpu.scoring import Score

REPO_ROOT = Path(__file__).resolve().parent.parent
GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden.ssr"


@pytest.fixture(autouse=True)
def _viewer_files(tmp_path_factory, monkeypatch):
    """Use a small stand-in page when the viewer has not been built, as in a plain checkout."""
    if viewer.has_bundled_viewer():
        return
    root = tmp_path_factory.mktemp("viewer")
    (root / "assets").mkdir()
    (root / "assets/a.js").write_bytes(b"// viewer")
    (root / "assets/a.css").write_bytes(b"body{}")
    (root / "index.html").write_text(
        '<!doctype html><html><head><meta charset="utf-8"><title>Viewer</title>'
        '<meta http-equiv="Content-Security-Policy" content="old">'
        '<script type="module" crossorigin src="./assets/a.js"></script>'
        '<link rel="stylesheet" crossorigin href="./assets/a.css"></head><body></body></html>',
        encoding="utf-8",
    )
    monkeypatch.setattr(viewer, "VIEWER_DIR", root)


def _golden_frame() -> bytes:
    """Extract the first frame payload from tests/fixtures/golden.ssr."""
    data = GOLDEN.read_bytes()
    offset = 4
    if data[:4] == b"SSR2":
        meta_size = struct.unpack_from("<I", data, offset)[0]
        offset += 4 + meta_size
    else:
        assert data[:4] == b"SSR1"
    size = struct.unpack_from("<I", data, offset)[0]
    return data[offset + 4 : offset + 4 + size]


def _make_ssr2(metadata: dict, frames: list[bytes] | None = None) -> bytes:
    payload = [_golden_frame()] if frames is None else frames
    return pack_recording(payload, metadata)


def _extract_embedded_bytes(doc: str) -> bytes:
    match = re.search(
        r'<script type="application/octet-stream" id="embedded-recording">([^<]+)</script>',
        doc,
    )
    assert match is not None, "Missing embedded recording data block"
    return base64.b64decode(match.group(1), validate=True)


def test_self_contained_replay_works_without_anywidget(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "anywidget", None)
    path = tmp_path / "run.ssr"
    raw = GOLDEN.read_bytes()
    path.write_bytes(raw)

    view = show(path, height=480)
    assert isinstance(view, ReplayView)
    assert view.frames == 1
    assert view.recording == raw
    assert _extract_embedded_bytes(view.viewer) == raw

    embed = view._repr_html_()
    assert 'sandbox="allow-scripts allow-downloads"' in embed
    assert "allow-same-origin" not in embed
    assert 'srcdoc="' in embed
    assert 'height="480"' in embed
    assert "connect-src &#x27;none&#x27;" in embed
    assert not re.search(r'<(?:script|link|img|iframe)[^>]+(?:src|href)="https?:', view.viewer, re.I)

    plain = repr(view)
    assert "Stone Soup replay" in plain
    assert "trust this notebook or run this cell again" in plain
    assert "embedded-recording" not in plain and "<!doctype" not in plain.lower()
    assert html.escape(plain) in embed
    assert embed.index(html.escape(plain)) > embed.index("<iframe")
    assert embed.endswith("</iframe>")

    saved = view.save(tmp_path / "out.html")
    assert saved == tmp_path / "out.html"
    assert saved.read_text(encoding="utf-8") == view.viewer


def test_hosted_fallback_without_bundled_viewer_never_embeds_private_data(tmp_path, monkeypatch):
    monkeypatch.setattr(viewer, "VIEWER_DIR", tmp_path / "missing")
    path = tmp_path / "private.ssr"
    path.write_bytes(_make_ssr2({"scenario": "secret-run"}))

    html_out = show(path)._repr_html_()
    assert "https://maxmil45.github.io/StoneSoup/" in html_out
    assert "secret-run" not in html_out and "private.ssr" not in html_out
    assert "embedded-recording" not in html_out

    with pytest.raises(FileNotFoundError, match="stage_viewer.py"):
        show(path, save=tmp_path / "out.html")

    path.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="not a recording"):
        show(path)


def test_widget_assets_local_and_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(viewer, "VIEWER_DIR", tmp_path)
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/a.js").write_bytes(b"test")
    (tmp_path / "assets/a.css").write_bytes(b"body{}</style><script>alert(1)</script>")
    (tmp_path / "index.html").write_text(
        "<title>Old</title>"
        '<meta http-equiv="Content-Security-Policy" content="old">'
        '<script type="module" crossorigin src="./assets/a.js"></script>'
        '<link rel="stylesheet" crossorigin href="./assets/a.css">'
    )
    doc = _document(title="A <B> & \"C\" 'D'")
    assert "./assets/" not in doc
    assert "connect-src 'none'" in doc
    assert "data:text/javascript;base64,dGVzdA==" in doc
    assert "<style>body{}<\\/style><script>alert(1)</script></style>" in doc
    assert "<title>A &lt;B&gt; &amp; &quot;C&quot; &#x27;D&#x27;</title>" in doc
    assert doc != _document()


def test_injection_payloads_in_metadata_and_labels_cannot_break_out(tmp_path):
    evil = '</script><script>alert(1)</script><!--"quotes"\'single\'\u2028\u2029'
    raw = _make_ssr2(
        {
            "scenario": evil,
            "attribution": evil,
            "labels": {"1": evil},
            "compare_labels": {"1": evil},
            "story": {"title": evil, "question": evil, "captions": [{"time": 0, "text": evil}]},
        }
    )
    path = tmp_path / "evil.ssr"
    path.write_bytes(raw)

    view = show(path)
    assert _extract_embedded_bytes(view.viewer) == raw
    assert "<script>alert(1)</script>" not in view.viewer
    assert "<!--" not in view.viewer
    assert "</script><script>" not in view.viewer
    assert "\u2028" not in view.viewer
    assert "\u2029" not in view.viewer
    # Raw unescaped tags must not appear in the title either.
    title_match = re.search(r"<title>(.*?)</title>", view.viewer)
    assert title_match is not None
    assert "<script>" not in title_match.group(1)
    assert "&lt;/script&gt;" in title_match.group(1)

    embed = view._repr_html_()
    assert "<script>alert(1)</script>" not in embed
    assert html.unescape(re.search(r'srcdoc="([^"]+)"', embed).group(1)) == view.viewer


def test_two_players_are_isolated(tmp_path):
    first_path = tmp_path / "a.ssr"
    second_path = tmp_path / "b.ssr"
    first_path.write_bytes(_make_ssr2({"scenario": "Run A"}))
    second_path.write_bytes(_make_ssr2({"scenario": "Run B"}))

    a, b = show(first_path), show(second_path)
    nonce_a = re.search(r"script-src 'nonce-([^']+)'", a.viewer).group(1)
    nonce_b = re.search(r"script-src 'nonce-([^']+)'", b.viewer).group(1)
    assert nonce_a != nonce_b
    assert "Run A" in a.title and "Run B" in b.title
    assert "allow-same-origin" not in a._repr_html_()
    assert "allow-same-origin" not in b._repr_html_()


def test_size_limits_warn_refuse_and_allow_save(tmp_path, monkeypatch):
    monkeypatch.setattr("stonesoup_webgpu.notebook.WARN_INLINE_BYTES", 200)
    monkeypatch.setattr("stonesoup_webgpu.notebook.MAX_INLINE_BYTES", 500)
    path = tmp_path / "medium.ssr"
    path.write_bytes(_make_ssr2({"scenario": "Medium"}))
    assert 200 < path.stat().st_size < 500

    with pytest.warns(UserWarning, match="stonesoup-webgpu export"):
        view = show(path, max_bytes=500)
    assert isinstance(view, ReplayView)

    big = tmp_path / "big.ssr"
    big.write_bytes(_make_ssr2({"scenario": "Big"}, frames=[_golden_frame()] * 4))
    assert big.stat().st_size > 500

    with pytest.raises(ValueError, match=r'save="replay\.html".*stonesoup-webgpu export'):
        show(big, max_bytes=500)

    out = show(big, save=tmp_path / "big.html", max_bytes=500)
    assert out == tmp_path / "big.html"
    assert _extract_embedded_bytes(out.read_text(encoding="utf-8")) == big.read_bytes()
    assert WARN_INLINE_BYTES == 2 * 1024 * 1024
    assert MAX_INLINE_BYTES == 8 * 1024 * 1024


@pytest.mark.parametrize(
    "payload, pattern",
    [
        (b"", "empty"),
        (b"NOPE12345678", "not a recording"),
        (b"SSR1\x00\x00\x00\x00", "damaged|no scans"),
        (b"SSR1", "Invalid recording size|not a recording"),
        (b"SSR2\xff\x00\x00\x00{}", "metadata"),
        (b"SSR2\x04\x00\x00\x00{bad", "JSON"),
        (b"SSR2\x02\x00\x00\x00[]\x01\x00\x00\x00\x00", "JSON object"),
        (b"SSR2\x02\x00\x00\x00{}", "no scans"),
        (b"SSR1\x01\x00\x00\x00A\x01\x00", "cut off"),
        (b"SSR1\x10\x00\x00\x00ABCD", "damaged or cut off"),
        (b"SSR1\x00\x00\x00\x00\x01\x00\x00\x00", "damaged or cut off"),
    ],
)
def test_damaged_and_empty_recordings_are_rejected(tmp_path, payload, pattern):
    path = tmp_path / "bad.ssr"
    path.write_bytes(payload)
    with pytest.raises(ValueError, match=pattern):
        show(path)
    if len(payload) >= 8 and payload[:4] in (b"SSR1", b"SSR2"):
        with pytest.raises(ValueError, match=pattern):
            _validate_recording(payload)


def test_one_scan_legacy_and_compare_recordings(tmp_path):
    frame = _golden_frame()
    legacy_path = tmp_path / "legacy.ssr"
    legacy_raw = b"SSR1" + struct.pack("<I", len(frame)) + frame
    legacy_path.write_bytes(legacy_raw)
    legacy_frames, legacy_meta = _validate_recording(legacy_raw)
    assert legacy_frames == 1 and legacy_meta == {}
    legacy_view = show(legacy_path)
    assert legacy_view.frames == 1
    assert legacy_view.title == "Stone Soup recording"

    golden_frames, golden_meta = _validate_recording(GOLDEN.read_bytes())
    assert golden_frames == 1 and golden_meta.get("scenario") == "golden"

    compare_path = REPO_ROOT / "examples" / "compare.ssr"
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        compare_view = show(compare_path)
    assert not caught
    assert compare_view.frames == 240
    assert _extract_embedded_bytes(compare_view.viewer) == compare_path.read_bytes()


def test_show_accepts_recorded_monitor_handle_and_rejects_invalid_handles(tmp_path):
    start = datetime(2026, 1, 1)
    track = Track([GaussianState([0.0, 1.0, 0.0, 0.0], np.diag([4.0, 1.0, 4.0, 1.0]), start)], id="t1")
    rec_path = tmp_path / "run.ssr"

    handle = monitor(track, port=0, rate_hz=1000, block=False, linger=False, record=rec_path)
    handle.wait()
    view = show(handle)
    assert view.recording == rec_path.read_bytes()
    assert view.frames == 1

    saved = show(handle, save=tmp_path / "run.html")
    assert saved.is_file() and _extract_embedded_bytes(saved.read_text(encoding="utf-8")) == rec_path.read_bytes()

    unrecorded = monitor(track, port=0, rate_hz=1000, block=False, linger=False)
    unrecorded.wait()
    with pytest.raises(ValueError, match="record='run.ssr'"):
        show(unrecorded)

    still_running = monitor(track, port=0, rate_hz=1000, block=False, linger=True, record=tmp_path / "live.ssr")
    try:
        with pytest.raises(ValueError, match="still running"):
            show(still_running)
    finally:
        still_running.stop()

    with pytest.raises(TypeError, match="Expected a recording path"):
        show(123)


def test_cli_export_writes_standalone_html_and_guards_errors(tmp_path, capsys):
    src = tmp_path / "demo.ssr"
    src.write_bytes(GOLDEN.read_bytes())

    with patch.object(sys, "argv", ["stonesoup-webgpu", "export", str(src)]):
        with pytest.raises(SystemExit) as exc:
            viewer.cli()
    assert exc.value.code == 0
    out = tmp_path / "demo.html"
    assert out.is_file()
    assert "Wrote" in capsys.readouterr().out
    assert _extract_embedded_bytes(out.read_text(encoding="utf-8")) == src.read_bytes()
    assert 'srcdoc="' not in out.read_text(encoding="utf-8")

    # Refuses to overwrite an existing output file without --force.
    out.write_text("KEEP ME", encoding="utf-8")
    with patch.object(sys, "argv", ["stonesoup-webgpu", "export", str(src)]):
        with pytest.raises(SystemExit) as exc:
            viewer.cli()
    assert exc.value.code == 2
    assert "--force" in capsys.readouterr().err
    assert out.read_text(encoding="utf-8") == "KEEP ME"

    # Overwrites when --force is explicitly given.
    with patch.object(sys, "argv", ["stonesoup-webgpu", "export", str(src), "--force"]):
        with pytest.raises(SystemExit) as exc:
            viewer.cli()
    assert exc.value.code == 0
    assert _extract_embedded_bytes(out.read_text(encoding="utf-8")) == src.read_bytes()

    # Refuses a directory target cleanly.
    folder = tmp_path / "dir_out"
    folder.mkdir()
    with patch.object(sys, "argv", ["stonesoup-webgpu", "export", str(src), "-o", str(folder)]):
        with pytest.raises(SystemExit) as exc:
            viewer.cli()
    assert exc.value.code == 2
    assert "folder" in capsys.readouterr().err

    with patch.object(sys, "argv", ["stonesoup-webgpu", "export", str(src), "-o", str(src)]):
        with pytest.raises(SystemExit) as exc:
            viewer.cli()
    assert exc.value.code == 2
    assert "different" in capsys.readouterr().err

    bad = tmp_path / "bad.ssr"
    bad.write_bytes(b"SSR1\x01\x00")
    with patch.object(sys, "argv", ["stonesoup-webgpu", "export", str(bad)]):
        with pytest.raises(SystemExit) as exc:
            viewer.cli()
    assert exc.value.code == 2


def _make_track(track_id: str, times: list[datetime], *, dim: int = 4, offset: float = 0.0, name: str | None = None):
    cov = np.diag([4.0, 1.0, 4.0, 1.0] if dim == 4 else [4.0, 1.0, 4.0, 1.0, 4.0, 1.0])
    states = []
    for k, stamp in enumerate(times):
        vec = [offset + k * 2.0, 2.0, offset, 0.0] if dim == 4 else [offset + k * 2.0, 2.0, offset, 0.0, 10.0, 0.0]
        states.append(GaussianState(vec, cov, stamp))
    metadata = {"name": name} if name is not None else {}
    return Track(states, id=track_id, init_metadata=metadata)


def test_show_tracks_single_collection_replay_and_no_mutation(tmp_path):
    start = datetime(2026, 1, 1)
    t1 = _make_track("t1", [start], dim=4)
    single_view = show(t1, name="Single state")
    assert isinstance(single_view, ReplayView)
    assert single_view.frames == 1
    assert single_view.title == "Single state \u00b7 StoneSoup replay"
    frames, meta = open_session(single_view.recording)
    assert len(frames) == 1 and len(frames[0].tracks) == 1
    assert meta["scenario"] == "Single state"

    # Tracks with different start and end times inside an input set that must not change.
    t2 = _make_track("t2", [start + timedelta(seconds=k) for k in range(3)], dim=4, offset=50.0)
    t3 = _make_track("t3", [start + timedelta(seconds=k) for k in range(2, 5)], dim=4, offset=-50.0)
    input_set = {t2, t3}
    snapshot_ids = {t.id for t in input_set}
    snapshot_lens = {t.id: len(t.states) for t in input_set}

    view = show(input_set, name="Set run")
    assert view.frames == 5
    assert {t.id for t in input_set} == snapshot_ids
    assert {t.id: len(t.states) for t in input_set} == snapshot_lens

    frames, _ = open_session(view.recording)
    assert [len(f.tracks) for f in frames] == [1, 1, 2, 1, 1]

    # Replay instance and list/tuple also work, and compare= works with finished tracks.
    replay_view = show(Replay([t2, t3]), name="Replay run")
    assert replay_view.frames == 5
    cmp_view = show([t2], compare=[t3], name="Run A", compare_name="Run B")
    _, cmp_meta = open_session(cmp_view.recording)
    assert cmp_meta["comparison"] == "trackers"
    assert cmp_meta["filters"] == ["Run A", "Run B"]

    # Standalone HTML export works for tracks.
    saved = show([t2, t3], save=tmp_path / "tracks.html")
    assert saved == tmp_path / "tracks.html"
    saved_frames, saved_meta = open_session(_extract_embedded_bytes(saved.read_text(encoding="utf-8")))
    assert len(saved_frames) == 5
    assert saved_meta["frame_count"] == 5


def test_show_tracks_empty_and_untimestamped_are_rejected():
    for empty in (set(), [], (), frozenset()):
        with pytest.raises(ValueError, match="No tracks to show"):
            show(empty)

    with pytest.raises(ValueError, match="No scans to show"):
        show(Replay([]))
    with pytest.raises(ValueError, match="No scans to show"):
        show(Track())
    with pytest.raises(ValueError, match="No scans to show"):
        show(Track([GaussianState([0.0, 1.0, 0.0, 0.0], np.eye(4), timestamp=None)]))

    t = _make_track("t1", [datetime(2026, 1, 1)])
    with pytest.raises(TypeError, match="Expected only tracks"):
        show([t, "not a track"])
    with pytest.raises(ValueError, match="No tracks to compare"):
        show([t], compare=[])
    with pytest.raises(TypeError, match="Expected compare to be finished tracks"):
        show([t], compare=[1, 2])
    with pytest.raises(TypeError, match="Expected a recording path"):
        show([1, 2, 3])
    with pytest.raises(TypeError, match="Expected a recording path"):
        show(b"SSR1xxxx")


def test_show_tracks_2d_position_mapping_and_partial_truth():
    start = datetime(2026, 1, 1)
    times = [start + timedelta(seconds=k) for k in range(3)]
    # Constant-acceleration layout [x, vx, ax, y, vy, ay] with position_mapping=(0, 3).
    cov = np.diag([4.0, 1.0, 0.5, 4.0, 1.0, 0.5])
    ca_track = Track(
        [GaussianState([k * 2.0, 2.0, 0.0, 10.0, 0.0, 0.0], cov, stamp) for k, stamp in enumerate(times)],
        id="ca",
    )
    second = Track(
        [GaussianState([k * 2.0, 2.0, 0.0, 200.0, 0.0, 0.0], cov, stamp) for k, stamp in enumerate(times)],
        id="no-truth",
    )
    # Truth exists only for the first track and only on the first two scans.
    truth = GroundTruthPath(
        [GroundTruthState([k * 2.0, 2.0, 0.0, 10.0, 0.0, 0.0], timestamp=stamp) for k, stamp in enumerate(times[:2])],
        id="gt-ca",
    )

    view = show([ca_track, second], truths=truth, position_mapping=(0, 3), name="CA 2D")
    frames, _ = open_session(view.recording)
    assert len(frames) == 3
    for idx in (0, 1):
        assert frames[idx].truth is not None
        matched = sum(1 for row in frames[idx].truth if row is not None and np.isfinite(row[0]))
        assert matched == 1
    assert frames[2].truth is None or sum(1 for row in frames[2].truth if row is not None and np.isfinite(row[0])) == 0


def test_show_tracks_escapes_script_tags_and_rejects_live_trackers(tmp_path):
    evil = "</script><script>alert(1)</script>"
    start = datetime(2026, 1, 1)
    t1 = _make_track("t1", [start], name=evil)
    t2 = _make_track("t2", [start], offset=20.0, name=evil)

    view = show([t1], name=evil)
    assert "<script>alert(1)</script>" not in view.viewer
    assert "&lt;/script&gt;" in re.search(r"<title>(.*?)</title>", view.viewer).group(1)
    embed = view._repr_html_()
    assert "<script>alert(1)</script>" not in embed

    cmp_view = show([t1], compare=[t2], name=evil, compare_name=evil)
    assert "<script>alert(1)</script>" not in cmp_view.viewer

    # Live generator must never be advanced.
    started = False

    def live_gen():
        nonlocal started
        started = True
        yield start, {t1}

    gen = live_gen()
    with pytest.raises(TypeError, match="monitor\\(tracker\\).*record\\(tracker.*tracker\\.tracks"):
        show(gen, save=tmp_path / "never.html")
    assert not started
    assert not (tmp_path / "never.html").exists()

    # Live tracker object with detector/update_tracker must never be run.
    class FakeTracker:
        @property
        def detector(self):
            raise AssertionError("detector must not be accessed")

        def update_tracker(self, time, detections):
            raise AssertionError("update_tracker must not be called")

    with pytest.raises(TypeError, match="does not run a live"):
        show(FakeTracker())

    with pytest.raises(TypeError, match="does not run a live"):
        show([t1], compare=live_gen())
    assert not started

    with pytest.raises(TypeError, match="does not run a live"):
        show(live_gen)


def test_show_tracks_cleans_up_temp_dir_and_honours_options(tmp_path, monkeypatch):
    import tempfile

    created: list[Path] = []
    real_tmpdir = tempfile.TemporaryDirectory

    def tracking_tmpdir(*args, **kwargs):
        cm = real_tmpdir(*args, **kwargs)
        created.append(Path(cm.name))
        return cm

    monkeypatch.setattr(tempfile, "TemporaryDirectory", tracking_tmpdir)
    start = datetime(2026, 1, 1)
    t1 = _make_track("t1", [start])

    show(t1)
    assert created and not created[-1].exists()

    # Error inside record() must still remove the temporary directory.
    with pytest.raises(ValueError, match="truth_gate"):
        show(t1, truth_gate=-1)
    assert len(created) == 2 and not created[-1].exists()

    # Recording options passed with a path or MonitorHandle are rejected cleanly.
    path = tmp_path / "run.ssr"
    path.write_bytes(GOLDEN.read_bytes())
    with pytest.raises(TypeError, match="not a saved recording"):
        show(path, name="nope")

    handle = monitor(t1, port=0, rate_hz=1000, block=False, linger=False, record=tmp_path / "h.ssr")
    handle.wait()
    with pytest.raises(TypeError, match="not a MonitorHandle"):
        show(handle, truths=[])

    with pytest.raises(TypeError, match="unexpected keyword argument"):
        show(t1, not_a_real_option=True)


def test_show_size_limits_for_tracks_and_fix_do_not_fake_file_path(monkeypatch):
    monkeypatch.setattr("stonesoup_webgpu.notebook.WARN_INLINE_BYTES", 200)
    monkeypatch.setattr("stonesoup_webgpu.notebook.MAX_INLINE_BYTES", 500)
    start = datetime(2026, 1, 1)
    times = [start + timedelta(seconds=k) for k in range(3)]
    t1 = _make_track("t1", times)

    with pytest.warns(UserWarning) as caught:
        view = show(t1, max_bytes=10_000)
    assert isinstance(view, ReplayView)
    msg = str(caught[0].message)
    assert 'show(tracks, save="replay.html")' in msg
    assert "stonesoup-webgpu export" not in msg
    assert "run.ssr" not in msg

    with pytest.raises(ValueError) as exc:
        show(t1, max_bytes=500)
    assert 'show(tracks, save="replay.html")' in str(exc.value)
    assert "stonesoup-webgpu export" not in str(exc.value)
    assert "run.ssr" not in str(exc.value)

    fix = Fix(
        cause=None,
        verdict=UNSURE,
        reason="No alert.",
        before=Score("Demo"),
        _tracks=((times, [t1]),),
    )
    with pytest.warns(UserWarning, match="No change was made"), pytest.raises(ValueError) as fix_exc:
        show(fix, max_bytes=500)
    assert 'show(fix, save="fix.html")' in str(fix_exc.value)
    assert "stonesoup-webgpu export" not in str(fix_exc.value)
    assert "run.ssr" not in str(fix_exc.value)


def test_show_fix_with_and_without_change(tmp_path):
    start = datetime(2026, 1, 1)
    times = [start + timedelta(seconds=k) for k in range(3)]
    t1 = _make_track("t1", times)
    t2 = _make_track("t1", times, offset=5.0)

    # Fix with no recorded run is refused cleanly.
    with pytest.raises(ValueError, match="no recorded run"):
        show(Fix(cause=None, verdict=UNSURE, reason="empty", before=Score("Empty")))

    # Fix with no change warns plainly and does not invent a second run.
    no_change = Fix(
        cause=None,
        verdict=UNSURE,
        reason="The run has no alert.",
        before=Score("Steady run"),
        _tracks=((times, [t1]),),
    )
    with pytest.warns(UserWarning, match="No change was made"):
        single_view = show(no_change)
    _, single_meta = open_session(single_view.recording)
    assert "comparison" not in single_meta
    assert single_meta["scenario"] == "Steady run"
    assert single_meta["fix"]["verdict"] == UNSURE
    assert single_meta["fix"]["after"] is None
    assert single_meta["fix"]["session_id"] == single_meta["session_id"]

    # Honest verdicts remain intact in comparison mode with neutral labels.
    evil = "</script><script>alert(1)</script>"
    for verdict in (HIDES, UNSURE, EXPLAINS):
        fix = Fix(
            cause="bearing",
            verdict=verdict,
            reason=f"Reason {evil}",
            before=Score(f"Run {evil}"),
            after=Score(f"Run {evil}"),
            _tracks=((times, [t1]), (times, [t2])),
        )
        view = show(fix)
        _, meta = open_session(view.recording)
        assert meta["comparison"] == "trackers"
        assert meta["filters"] == ["Before", "After"]
        assert meta["scenario"] == "Before vs After"
        assert meta["fix"]["verdict"] == verdict
        assert meta["fix"]["session_id"] == meta["session_id"]
        assert "<script>alert(1)</script>" not in view.viewer

    # Rejects compare=/fix= overrides on a Fix.
    two_run = Fix(
        cause="bearing",
        verdict=EXPLAINS,
        reason="Explains it.",
        before=Score("Radar"),
        after=Score("Radar"),
        _tracks=((times, [t1]), (times, [t2])),
    )
    with pytest.raises(ValueError, match="already holds"):
        show(two_run, compare=[t1])
    with pytest.raises(ValueError, match="already holds"):
        show(two_run, fix=two_run)

    # Standalone HTML export works for a Fix.
    saved = show(two_run, save=tmp_path / "fix.html")
    assert saved == tmp_path / "fix.html"
    saved_frames, saved_meta = open_session(_extract_embedded_bytes(saved.read_text(encoding="utf-8")))
    assert len(saved_frames) == 3
    assert saved_meta["comparison"] == "trackers"
    assert saved_meta["filters"] == ["Before", "After"]
    assert saved_meta["fix"]["verdict"] == EXPLAINS
    assert saved_meta["fix"]["session_id"] == saved_meta["session_id"]


def test_show_fix_real_try_fix_result(tmp_path):
    from scripts.check_fixes import CASES, TUNE, scenario
    from stonesoup_webgpu import try_fix

    _, radar, _ = TUNE
    tracker, truths = scenario(10013, radar, **CASES["bearing 10 sd"][1])
    fix = try_fix(tracker, truths, cause="bearing", truth_gate=1e6, name="Harbour radar")
    assert fix.verdict == EXPLAINS

    saved = show(fix, truths=truths, truth_gate=1e6, save=tmp_path / "real_fix.html")
    raw = _extract_embedded_bytes(saved.read_text(encoding="utf-8"))
    frames, meta = open_session(raw)
    assert frames
    assert meta["comparison"] == "trackers"
    assert meta["filters"] == ["Before", "After"]
    assert meta["fix"]["verdict"] == EXPLAINS
    assert meta["fix"]["cause"] == "bearing"
    assert meta["fix"]["session_id"] == meta["session_id"]
