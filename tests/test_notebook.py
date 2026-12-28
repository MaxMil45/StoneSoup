import sys

import pytest

from stonesoup_webgpu import show, viewer
from stonesoup_webgpu.notebook import _document


def test_manual_fallback_does_not_embed_private_data(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "anywidget", None)
    path = tmp_path / "private.ssr"
    path.write_bytes(b"SSR2secret")
    html = show(path)._repr_html_()
    assert "https://maxmil45.github.io/StoneSoup/" in html
    assert "secret" not in html and "private.ssr" not in html
    path.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="not a recording"):
        show(path)


def test_widget_assets_local_and_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(viewer, "VIEWER_DIR", tmp_path)
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/a.js").write_bytes(b"test")
    (tmp_path / "assets/a.css").write_bytes(b"body{}")
    (tmp_path / "index.html").write_text(
        '<meta http-equiv="Content-Security-Policy" content="old">'
        '<script type="module" crossorigin src="./assets/a.js"></script>'
        '<link rel="stylesheet" crossorigin href="./assets/a.css">'
    )
    html = _document()
    assert "./assets/" not in html
    assert "connect-src 'none'" in html
    assert "data:text/javascript;base64,dGVzdA==" in html
    assert "<style>body{}</style>" in html
    assert html != _document()
