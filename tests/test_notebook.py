"""Tests for self-contained notebook replay, standalone HTML export, and live widget assets."""

import base64
import html
import re
import struct
import sys
import warnings
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from stonesoup.types.state import GaussianState
from stonesoup.types.track import Track
from stonesoup_webgpu_codec import pack_recording

from stonesoup_webgpu import monitor, show, viewer
from stonesoup_webgpu.notebook import (
    MAX_INLINE_BYTES,
    WARN_INLINE_BYTES,
    ReplayView,
    _document,
    _validate_recording,
)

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
