"""Locate the bundled static viewer assets shipped inside the Python package."""

from __future__ import annotations

import errno
import sys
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
    if Path(path).is_dir():
        raise IsADirectoryError(errno.EISDIR, "This is a folder, not a recording", str(path))
    with Path(path).open("rb") as source:
        data = source.read(limit + 1)
    if data[:4] not in (b"SSR1", b"SSR2"):
        raise ValueError("This is not a recording" if data else "The file is empty")
    if len(data) > limit:
        raise ValueError("The recording is larger than 32 MiB, the most that can be opened")
    return data


def _score_files(parser, files, check):
    """Print the score of each recording. With ``check``, 1 when one is overconfident or can't be judged."""
    from .scoring import score

    if hasattr(sys.stdout, "reconfigure"):  # A name may have letters that a Windows code page lacks.
        sys.stdout.reconfigure(errors="backslashreplace")
    failed = False
    for path in files:
        try:
            found = score(path)
        except OSError as exc:
            parser.error(f"{path}: {exc.strerror or exc}")
        except ValueError as exc:
            parser.error(f"{path}: {exc}")
        print(path)
        for result in found if isinstance(found, tuple) else (found,):
            print(result)
            failed |= result.nis.verdict in ("overconfident", "not scored")
    return int(check and failed)


def _export_file(parser, source: Path, output: Path | None, force: bool = False) -> int:
    from .notebook import show

    target = output if output is not None else source.with_suffix(".html")
    try:
        saved = show(source, save=target, overwrite=force)
    except FileExistsError:
        parser.error(f"{target} already exists. Pass --force to overwrite it, or choose another path with -o.")
    except (OSError, ValueError, OverflowError) as exc:
        parser.error(str(exc))
    print(f"Wrote {saved} ({saved.stat().st_size:,} bytes)")
    return 0


def cli():
    import argparse
    import asyncio

    parser = argparse.ArgumentParser(prog="stonesoup-webgpu")
    commands = parser.add_subparsers(required=True, dest="command")
    view = commands.add_parser("view", help="open a recording in the browser")
    view.add_argument("file", type=Path)
    view.add_argument("--port", type=int, default=0)
    view.add_argument("--no-browser", action="store_true")
    export = commands.add_parser("export", help="save a recording as one standalone HTML file")
    export.add_argument("file", type=Path)
    export.add_argument("-o", "--output", type=Path, default=None, help="output HTML path (default: FILE.html)")
    export.add_argument("-f", "--force", action="store_true", help="overwrite an existing output file")
    judge = commands.add_parser("score", help="say whether the tracker in a recording is as good as it claims")
    judge.add_argument("files", type=Path, nargs="+", metavar="file")
    judge.add_argument(
        "--check", action="store_true", help="exit with 1 if a run is overconfident or has nothing to score"
    )
    args = parser.parse_args()
    if args.command == "score":
        raise SystemExit(_score_files(parser, args.files, args.check))
    if args.command == "export":
        raise SystemExit(_export_file(parser, args.file, args.output, args.force))
    try:
        viewer_dir()
        asyncio.run(_view(read_recording(args.file), args.port, not args.no_browser))
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, OverflowError) as exc:
        parser.error(str(exc))
