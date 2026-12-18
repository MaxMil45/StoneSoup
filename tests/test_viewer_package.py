"""Tests for bundled viewer asset discovery and staging."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from stonesoup_webgpu import has_bundled_viewer, viewer_dir


def _load_stage_module():
    script = Path(__file__).resolve().parent.parent / "scripts" / "stage_viewer.py"
    spec = importlib.util.spec_from_file_location("stage_viewer", script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_viewer_dir_missing_raises(tmp_path: Path) -> None:
    missing = tmp_path / "_viewer"
    assert not has_bundled_viewer(missing)
    with pytest.raises(FileNotFoundError, match="stage_viewer.py"):
        viewer_dir(missing)


def test_viewer_dir_requires_js_asset(tmp_path: Path) -> None:
    root = tmp_path / "_viewer"
    root.mkdir()
    (root / "index.html").write_text("<!doctype html>", encoding="utf-8")
    assert not has_bundled_viewer(root)
    (root / "assets").mkdir()
    assert not has_bundled_viewer(root)
    (root / "assets" / "index-abc.js").write_text("console.log(1);", encoding="utf-8")
    assert has_bundled_viewer(root)
    assert viewer_dir(root) == root


def test_stage_dist_replaces_stale_files(tmp_path: Path) -> None:
    stage = _load_stage_module()
    src = tmp_path / "dist"
    (src / "assets").mkdir(parents=True)
    (src / "index.html").write_text("<!doctype html>", encoding="utf-8")
    (src / "assets" / "index-new.js").write_text("export {};", encoding="utf-8")
    (src / "assets" / "index-new.css").write_text("body{}", encoding="utf-8")

    dst = tmp_path / "_viewer"
    (dst / "assets").mkdir(parents=True)
    (dst / "assets" / "index-old.js").write_text("stale", encoding="utf-8")

    files = stage.stage_dist(src, dst)
    names = sorted(p.relative_to(dst).as_posix() for p in files)
    assert names == ["assets/index-new.css", "assets/index-new.js", "index.html"]
    assert has_bundled_viewer(dst)
    assert not (dst / "assets" / "index-old.js").exists()


def test_stage_dist_rejects_incomplete_build(tmp_path: Path) -> None:
    stage = _load_stage_module()
    src = tmp_path / "empty_dist"
    src.mkdir()
    with pytest.raises(FileNotFoundError):
        stage.stage_dist(src, tmp_path / "_viewer")
