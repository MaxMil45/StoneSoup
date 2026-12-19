#!/usr/bin/env python3
"""Build the Vite viewer and stage its static assets inside stonesoup_webgpu/_viewer."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = REPO_ROOT / "frontend"
DIST_DIR = FRONTEND_DIR / "dist"
TARGET_DIR = REPO_ROOT / "stonesoup_webgpu" / "_viewer"


def stage_dist(src: Path, dst: Path) -> list[Path]:
    """Copy a built Vite dist directory into ``dst`` and verify core assets exist."""
    if not (src / "index.html").is_file():
        raise FileNotFoundError(f"Expected built viewer at {src / 'index.html'}")
    assets = src / "assets"
    if not assets.is_dir() or not any(assets.glob("*.js")) or not any(assets.glob("*.css")):
        raise FileNotFoundError(f"Expected JS and CSS bundles under {assets}")

    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    files = sorted(p for p in dst.rglob("*") if p.is_file())
    return files


def build_frontend(samples: str, install: bool) -> None:
    """Run Vite production build inside frontend/ with the requested sample selection."""
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if npm is None:
        raise RuntimeError("npm was not found on PATH; Node 24+ is required to build the viewer.")

    env = os.environ.copy()
    env["STONESOUP_PACKAGE"] = "1"
    env["STONESOUP_BUNDLE_SAMPLES"] = samples

    if install or not (FRONTEND_DIR / "node_modules").is_dir():
        subprocess.run([npm, "ci"], cwd=FRONTEND_DIR, env=env, check=True)
    subprocess.run([npm, "run", "build"], cwd=FRONTEND_DIR, env=env, check=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--samples",
        default="0",
        help="Value for STONESOUP_BUNDLE_SAMPLES (default '0' omits the 12.0 MiB example .ssr files from the wheel).",
    )
    parser.add_argument(
        "--install",
        action="store_true",
        help="Run `npm ci` in frontend/ before building.",
    )
    parser.add_argument(
        "--no-build",
        action="store_true",
        help="Skip running npm and copy an existing frontend/dist directory.",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Remove staged stonesoup_webgpu/_viewer assets and exit.",
    )
    args = parser.parse_args(argv)

    if args.clean:
        if TARGET_DIR.exists():
            shutil.rmtree(TARGET_DIR)
            print(f"Removed {TARGET_DIR}")
        return 0

    if not args.no_build:
        build_frontend(samples=args.samples, install=args.install)

    files = stage_dist(DIST_DIR, TARGET_DIR)
    total = sum(p.stat().st_size for p in files)
    print(f"Staged {len(files)} files ({total:,} bytes) into {TARGET_DIR}")
    for path in files:
        rel = path.relative_to(TARGET_DIR)
        print(f"  {rel} ({path.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
