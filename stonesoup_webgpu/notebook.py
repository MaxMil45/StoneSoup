"""Recording review without a browser connection to the kernel's loopback port."""

import re
import secrets
from base64 import b64encode
from pathlib import Path

from .viewer import has_bundled_viewer, read_recording, viewer_dir

_RENDER = """
export default {
  render({model, el}) {
    const frame = document.createElement("iframe");
    frame.title = "Stone Soup recording";
    frame.sandbox = "allow-scripts allow-downloads";
    frame.width = "100%";
    frame.height = "560";
    frame.addEventListener("load", () => {
      const bytes = model.get("recording");
      const copy = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
      frame.contentWindow.postMessage(copy, "*", [copy]);
    }, {once:true});
    frame.srcdoc = model.get("viewer");
    el.append(frame);
    return () => frame.remove();
  }
};
"""


def _document() -> str:
    """Inline only the staged build's script and stylesheet, never recording data."""
    root = viewer_dir()
    html = (root / "index.html").read_text(encoding="utf-8")
    nonce = secrets.token_urlsafe()
    policy = (
        f"default-src 'none'; base-uri 'none'; script-src 'nonce-{nonce}'; "
        "style-src 'unsafe-inline'; img-src data:; connect-src 'none'"
    )
    html, count = re.subn(
        r'<meta http-equiv="Content-Security-Policy" content="[^"]+"\s*/?>',
        f'<meta http-equiv="Content-Security-Policy" content="{policy}"><meta name="viewer-mode" content="widget">',
        html,
    )
    if not count:
        raise ValueError("Missing viewer policy. Rebuild the staged viewer.")

    def inline(match):
        name = match.group(1)
        data = (root / "assets" / name).read_bytes()
        if name.endswith(".css"):
            return "<style>" + data.decode() + "</style>"
        src = "data:text/javascript;base64," + b64encode(data).decode()
        return f'<script type="module" nonce="{nonce}" src="{src}"></script>'

    html, count = re.subn(
        r'<(?:script|link)[^>]*(?:src|href)="\./assets/([\w.-]+\.(?:css|js))"[^>]*>(?:</script>)?',
        inline,
        html,
    )
    if count != 2:
        raise ValueError("Expected one viewer script and stylesheet. Rebuild the staged viewer.")
    return html


class _HostedViewer:
    def _repr_html_(self):
        return (
            "<p>Install stonesoup-webgpu[notebook] with bundled assets to transfer a recording. "
            "Otherwise use Open in the hosted viewer to select a browser-local copy.</p>"
            '<iframe title="Stone Soup viewer" src="https://maxmil45.github.io/StoneSoup/" '
            'width="100%" height="560"></iframe>'
        )


def show(path: str | Path):
    """Return a notebook widget for an SSR file, or the manual hosted viewer fallback."""
    data = read_recording(path)
    try:
        import anywidget
        import traitlets
    except ImportError:
        return _HostedViewer()
    if not has_bundled_viewer():
        return _HostedViewer()

    class RecordingWidget(anywidget.AnyWidget):
        _esm = _RENDER
        viewer = traitlets.Unicode().tag(sync=True)
        recording = traitlets.Bytes().tag(sync=True)

    return RecordingWidget(viewer=_document(), recording=data)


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
