"""Build and check the project-relative Pages artifact after the frontend build."""

import inspect
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import markdown

import stonesoup_webgpu as package

root = Path("frontend/dist")
out = root / "docs"
out.mkdir(exist_ok=True)
pages = {
    "index": Path("docs/start.md").read_text(encoding="utf8"),
    "gallery": Path("docs/gallery.md").read_text(encoding="utf8"),
}
for script in ("seeded.py", "stonesoup_tracker.py", "compare_trackers.py", "adsb_live.py"):
    (out / script).write_bytes((Path("examples") / script).read_bytes())
nav = '<a href="../">Viewer</a> | <a href="./">Guides</a>'
nav += ' | <a href="gallery.html">Examples</a> | <a href="api.html">Python API</a>'
entries = ["# Python API", "Import these names from `stonesoup_webgpu`."]
for name in package.__all__:
    obj = getattr(package, name)
    doc = inspect.getdoc(obj)
    if not doc:
        raise ValueError(f"Missing public documentation for {name}")
    entries.extend([f"## {name}", f"```python\n{name}{inspect.signature(obj)}\n```", doc])
    if inspect.isclass(obj):
        for method, fn in inspect.getmembers(obj, inspect.isfunction):
            if not method.startswith("_"):
                entries.append(f"### {method}\n\n`{method}{inspect.signature(fn)}`\n\n{inspect.getdoc(fn) or ''}")
pages["api"] = "\n\n".join(entries)
for name, source in pages.items():
    body = markdown.markdown(source, extensions=["fenced_code", "tables", "toc"])
    html = f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Stone Soup - {name}</title><style>body{{max-width:48rem;margin:auto;padding:2rem;font:18px/1.6 system-ui;color:#183547}}nav{{border-bottom:3px solid #007973;padding-bottom:1rem}}a{{color:#006459}}pre{{background:#eef5f6;padding:1rem;overflow:auto}}code{{overflow-wrap:anywhere}}</style>
<nav>{nav}</nav><main>{body}</main></html>"""
    (out / f"{name}.html").write_text(html, encoding="utf8")
for page in [root / "index.html", *out.glob("*.html")]:
    for link in re.findall(r'(?:href|src)="([^"]+)"', page.read_text(encoding="utf8")):
        if urlsplit(link).scheme:
            continue
        path = urljoin("/StoneSoup/" + page.relative_to(root).as_posix(), link).split("?")[0].split("#")[0]
        if not path.startswith("/StoneSoup/"):
            raise ValueError(link)
        target = root / path[len("/StoneSoup/") :]
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            raise FileNotFoundError(target)
print("Pages links verified")
