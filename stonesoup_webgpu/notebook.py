"""Self-contained recording replay and live widget support for notebooks."""

from __future__ import annotations

import errno
import html
import json
import os
import re
import secrets
import struct
import warnings
from base64 import b64encode
from dataclasses import dataclass
from pathlib import Path

from .viewer import has_bundled_viewer, read_recording, viewer_dir

MAX_FRAMES = 1600
MAX_METADATA = 64 * 1024
MAX_FILE_BYTES = 32 * 1024 * 1024
WARN_INLINE_BYTES = 2 * 1024 * 1024
MAX_INLINE_BYTES = 8 * 1024 * 1024

_STYLE_CLOSE = re.compile(r"</style", re.IGNORECASE)
_TITLE_TAG = re.compile(r"<title>.*?</title>", re.DOTALL | re.IGNORECASE)


def _validate_recording(data: bytes) -> tuple[int, dict]:
    """Validate SSR1/SSR2 framing quickly and return ``(frame_count, metadata)``."""
    if len(data) < 8 or len(data) > MAX_FILE_BYTES:
        raise ValueError("Invalid recording size")
    magic = data[:4]
    if magic not in (b"SSR1", b"SSR2"):
        raise ValueError("This is not a recording" if data else "The file is empty")
    offset = 4
    metadata: dict = {}
    if magic == b"SSR2":
        meta_size = struct.unpack_from("<I", data, offset)[0]
        offset += 4
        if meta_size > MAX_METADATA or offset + meta_size > len(data):
            raise ValueError("The recording metadata is damaged or incomplete")
        try:
            parsed = json.loads(data[offset : offset + meta_size].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("The recording metadata is not valid JSON") from exc
        if not isinstance(parsed, dict):
            raise ValueError("The recording metadata must be a JSON object")
        metadata = parsed
        offset += meta_size
    frames = 0
    while offset < len(data):
        if offset + 4 > len(data):
            raise ValueError("The recording is cut off before the end of a scan header")
        size = struct.unpack_from("<I", data, offset)[0]
        offset += 4
        if frames >= MAX_FRAMES:
            raise ValueError("The recording has more than 1,600 scans, the most that can be opened")
        if size == 0 or offset + size > len(data):
            raise ValueError("The recording is damaged or cut off")
        frames += 1
        offset += size
    if frames == 0:
        raise ValueError("The recording has no scans")
    return frames, metadata


def _clean_title(metadata: dict) -> str:
    scenario = metadata.get("scenario")
    if isinstance(scenario, str):
        cleaned = "".join(ch for ch in scenario if ch.isprintable() and ch not in "\u2028\u2029").strip()[:64]
        if cleaned:
            return f"{cleaned} \u00b7 StoneSoup replay"
    return "Stone Soup recording"


def _document(recording: bytes | None = None, *, title: str | None = None) -> str:
    """Inline the staged viewer's script, stylesheet, and optionally a base64-encoded recording."""
    root = viewer_dir()
    page = (root / "index.html").read_text(encoding="utf-8")
    nonce = secrets.token_urlsafe()
    policy = (
        f"default-src 'none'; base-uri 'none'; form-action 'none'; script-src 'nonce-{nonce}'; "
        "style-src 'unsafe-inline'; img-src data:; connect-src 'none'"
    )
    meta_tags = (
        f'<meta http-equiv="Content-Security-Policy" content="{policy}"><meta name="viewer-mode" content="widget">'
    )
    page, count = re.subn(
        r'<meta http-equiv="Content-Security-Policy" content="[^"]+"\s*/?>',
        lambda _: meta_tags,
        page,
    )
    if not count:
        raise ValueError("Missing viewer policy. Rebuild the staged viewer.")

    def inline(match: re.Match[str]) -> str:
        name = match.group(1)
        data = (root / "assets" / name).read_bytes()
        if name.endswith(".css"):
            css = _STYLE_CLOSE.sub(r"<\/style", data.decode("utf-8"))
            return "<style>" + css + "</style>"
        src = "data:text/javascript;base64," + b64encode(data).decode("ascii")
        return f'<script type="module" nonce="{nonce}" src="{src}"></script>'

    page, count = re.subn(
        r'<(?:script|link)[^>]*(?:src|href)="\./assets/([\w.-]+\.(?:css|js))"[^>]*>(?:</script>)?',
        inline,
        page,
    )
    if count != 2:
        raise ValueError("Expected one viewer script and stylesheet. Rebuild the staged viewer.")

    if title is not None:
        safe_title = f"<title>{html.escape(title, quote=True)}</title>"
        page, _ = _TITLE_TAG.subn(lambda _: safe_title, page, count=1)

    if recording is not None:
        payload = b64encode(recording).decode("ascii")
        tag = f'<script type="application/octet-stream" id="embedded-recording">{payload}</script>'
        if "</body>" in page:
            page = page.replace("</body>", tag + "</body>", 1)
        else:
            page += tag
    return page


class _HostedViewer:
    def _repr_html_(self):
        return (
            "<p>Bundled viewer assets were not found, so this recording was not embedded. "
            "Install a published wheel or run <code>python scripts/stage_viewer.py</code> to replay offline.</p>"
            '<iframe title="Stone Soup viewer" src="https://maxmil45.github.io/StoneSoup/" '
            'width="100%" height="560"></iframe>'
        )


@dataclass(frozen=True)
class ReplayView:
    """Self-contained replay player for a notebook cell and standalone HTML export."""

    recording: bytes
    viewer: str
    height: int = 560
    title: str = "Stone Soup recording"
    frames: int = 0

    def _repr_html_(self) -> str:
        safe_title = html.escape(self.title, quote=True)
        safe_srcdoc = html.escape(self.viewer, quote=True)
        return (
            f'<iframe title="{safe_title}" sandbox="allow-scripts allow-downloads" '
            f'srcdoc="{safe_srcdoc}" width="100%" height="{self.height}" '
            'style="width:100%;height:'
            f'{self.height}px;border:1px solid rgba(128,128,128,0.3);border-radius:6px;display:block"></iframe>'
        )

    def save(self, path: str | Path) -> Path:
        """Write the standalone single-file HTML player to ``path``."""
        target = Path(path)
        target.write_text(self.viewer, encoding="utf-8")
        return target


def _resolve_source(source) -> tuple[bytes, Path | None, str]:
    from .monitor import MonitorHandle

    if isinstance(source, MonitorHandle):
        if source.running:
            raise ValueError(
                "Monitor is still running. Call handle.wait() or handle.stop(), or use handle.show() for the live view."
            )
        recorder = getattr(source, "_recorder", None)
        if recorder is None:
            raise ValueError(
                "No recording was saved for this monitor run. "
                "Pass record='run.ssr' to monitor() to replay it after it finishes."
            )
        paths = list(recorder.paths)
        if not paths:
            raise ValueError("The monitor run recorded no scans.")
        if len(paths) > 1:
            warnings.warn(
                f"This monitor run spans {len(paths)} recordings; showing {paths[0].name}. "
                f"Pass another part path to show() to view it.",
                stacklevel=3,
            )
        path = paths[0]
        return read_recording(path), path, str(path)

    if isinstance(source, (str, os.PathLike)):
        path = Path(source)
        return read_recording(path), path, str(path)

    raise TypeError(f"Expected a recording path or a recorded MonitorHandle, not {type(source).__name__}.")


def _format_size(num_bytes: int) -> str:
    return f"{num_bytes / (1024 * 1024):.1f} MiB"


def show(
    source: str | os.PathLike[str] | object,
    *,
    save: str | os.PathLike[str] | None = None,
    overwrite: bool = True,
    max_bytes: int = MAX_INLINE_BYTES,
    height: int = 560,
):
    """Return a self-contained replay player for a notebook cell, or save it as one HTML file.

    ``source`` is a path to an ``.ssr`` recording or a finished ``MonitorHandle`` started with
    ``record="run.ssr"``. The notebook output embeds the bundled viewer and recording in a
    sandboxed iframe with no network access, no server and no extra runtime dependency, so it
    keeps working after the kernel stops and when the notebook is reopened.

    To avoid bloating notebooks, recordings larger than ``max_bytes`` (default 8 MiB raw,
    about 10.8 MiB as HTML) are refused unless ``save`` is given, and recordings above 2 MiB
    emit a warning. Pass ``save="run.html"`` (or run ``stonesoup-webgpu export run.ssr``) to
    write a standalone HTML file up to the full 32 MiB recording limit.
    """
    if isinstance(height, bool) or not isinstance(height, int) or height <= 0:
        raise ValueError("height must be a positive integer")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer")

    data, source_path, label = _resolve_source(source)
    frames, metadata = _validate_recording(data)
    title = _clean_title(metadata)

    if save is not None:
        target = Path(save)
        if source_path is not None and target.resolve() == source_path.resolve():
            raise ValueError("Output HTML path must be different from the input recording")
        if target.is_dir():
            raise IsADirectoryError(errno.EISDIR, "This is a folder, not a file", str(target))
        viewer_dir()
        with target.open("w" if overwrite else "x", encoding="utf-8") as out:
            out.write(_document(data, title=title))
        return target

    if not has_bundled_viewer():
        return _HostedViewer()

    export_hint = f'show("{label}", save="replay.html") or `stonesoup-webgpu export "{label}"`'
    if len(data) > max_bytes:
        raise ValueError(
            f"Recording is {_format_size(len(data))}, above the {_format_size(max_bytes)} notebook limit. "
            f"Save it as a standalone HTML file instead with {export_hint}, or raise max_bytes."
        )
    if len(data) > WARN_INLINE_BYTES and max_bytes > WARN_INLINE_BYTES:
        warnings.warn(
            f"Embedding a {_format_size(len(data))} recording will add about "
            f"{_format_size(int(len(data) * 4 / 3) + 140 * 1024)} to this notebook. "
            f"To keep the notebook small, save a standalone HTML file with {export_hint}.",
            stacklevel=2,
        )

    return ReplayView(
        recording=data,
        viewer=_document(data, title=title),
        height=height,
        title=title,
        frames=frames,
    )


_LIVE = """
export default {
  render({model, el}) {
    const frame = document.createElement("iframe");
    frame.title = "Stone Soup live";
    frame.sandbox = "allow-scripts allow-downloads";
    frame.width = "100%";
    frame.height = "560";
    let timer;
    const poll = () => model.send({poll:true});
    const receive = (message, buffers) => {
      const view = buffers[0];
      const data = view && view.buffer.slice(view.byteOffset, view.byteOffset + view.byteLength);
      frame.contentWindow?.postMessage({...message, data}, "*", data ? [data] : []);
      if (!message.ended) timer = setTimeout(poll, data ? 0 : 40);
    };
    model.on("msg:custom", receive);
    frame.onload = poll;
    frame.srcdoc = model.get("viewer");
    el.append(frame);
    return () => {
      clearTimeout(timer);
      model.off("msg:custom", receive);
      frame.remove();
    };
  }
};
"""


def live_widget(handle):
    """Pull one frame per acknowledgement so the comm cannot accumulate sends."""
    import anywidget
    import traitlets

    class LiveWidget(anywidget.AnyWidget):
        _esm = _LIVE
        viewer = traitlets.Unicode().tag(sync=True)

    widget = LiveWidget(viewer=_document().replace('content="widget"', 'content="kernel"'))

    def receive(sender, message, buffers):
        if sender is handle._widget and message.get("poll"):
            info, data = handle._poll()
            sender.send(info, buffers=[memoryview(data)] if data is not None else [])

    widget.on_msg(receive)
    return widget
