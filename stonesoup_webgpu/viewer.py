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


def viewer_response(connection, path, mode, recording=None):
    """Serve exact package entries only. Never resolve request paths on disk."""
    path = path.partition("?")[0]
    if recording is not None and path == "/recording.ssr":
        data, mime = recording, "application/octet-stream"
    elif path in ("/", "/index.html"):
        data = (
            (viewer_dir() / "index.html")
            .read_bytes()
            .replace(b"<head>", f'<head><meta name="viewer-mode" content="{mode}">'.encode(), 1)
        )
        mime = "text/html; charset=utf-8"
    else:
        types = {".css": "text/css", ".js": "text/javascript", ".ssr": "application/octet-stream"}
        for folder in ("assets", "samples"):
            for asset in (viewer_dir() / folder).glob("*"):
                if (
                    path == f"/{folder}/{asset.name}"
                    and asset.suffix in types
                    and asset.is_file()
                    and not asset.is_symlink()
                ):
                    data, mime = asset.read_bytes(), types[asset.suffix]
                    break
            else:
                continue
            break
        else:
            return connection.respond(404, "Not found")
    response = connection.respond(200, "")
    response.body = data
    del response.headers["Content-Length"]
    del response.headers["Content-Type"]
    response.headers["Content-Length"] = str(len(data))
    response.headers["Content-Type"] = mime
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    return response


async def _view(data, port, launch):
    import asyncio
    import webbrowser

    from .stream import frame_server

    async with frame_server(None, metadata={}, port=port, recording=data) as server:
        url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/"
        print(url, flush=True)
        if launch:
            await asyncio.to_thread(webbrowser.open, url)
        await server.serve_forever()


def read_recording(path):
    limit = 32 * 1024 * 1024
    with Path(path).open("rb") as source:
        data = source.read(limit + 1)
    if len(data) > limit or data[:4] not in (b"SSR1", b"SSR2"):
        raise ValueError("Expected an SSR1 or SSR2 recording up to 32 MiB")
    return data


def cli():
    import argparse
    import asyncio

    parser = argparse.ArgumentParser()
    view = parser.add_subparsers(required=True).add_parser("view")
    view.add_argument("file", type=Path)
    view.add_argument("--port", type=int, default=0)
    view.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    try:
        viewer_dir()
        asyncio.run(_view(read_recording(args.file), args.port, not args.no_browser))
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, OverflowError) as exc:
        parser.error(str(exc))
