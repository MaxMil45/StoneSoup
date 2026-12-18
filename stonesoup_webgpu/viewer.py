"""Locate the bundled static viewer assets shipped inside the Python package."""

from __future__ import annotations

from pathlib import Path

VIEWER_DIR = Path(__file__).resolve().parent / "_viewer"


def has_bundled_viewer(path: Path | None = None) -> bool:
    """Return True when the staged Vite viewer bundle is present at ``path``."""
    root = VIEWER_DIR if path is None else Path(path)
    assets = root / "assets"
    return (root / "index.html").is_file() and assets.is_dir() and any(assets.glob("*.js"))


def viewer_dir(path: Path | None = None) -> Path:
    """Return the directory containing the bundled viewer assets.

    Raises ``FileNotFoundError`` when running from an unstaged Git or editable
    checkout without built frontend assets.
    """
    root = VIEWER_DIR if path is None else Path(path)
    if not has_bundled_viewer(root):
        raise FileNotFoundError(
            f"Bundled viewer assets were not found at {root}. "
            "Install a published wheel or run `python scripts/stage_viewer.py` from a source checkout."
        )
    return root
