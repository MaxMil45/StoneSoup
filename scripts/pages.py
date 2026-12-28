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
titles = {"index": "Guides", "gallery": "Guided examples", "api": "Python API"}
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
<title>{titles[name]} - StoneSoup WebGPU</title><style>:root{{color-scheme:light dark;--bg:#fff;--fg:#183547;--a:#006459;--panel:#eef5f6;--line:#cbdce0}}@media(prefers-color-scheme:dark){{:root{{--bg:#07111c;--fg:#d9e6ec;--a:#64e8dc;--panel:#0e1b28;--line:#25394a}}}}
body{{max-width:46rem;margin:auto;padding:1.5rem 1.25rem 4rem;font:17px/1.65 system-ui;color:var(--fg);background:var(--bg)}}nav{{border-bottom:1px solid var(--line);padding-bottom:1rem;font-size:15px;line-height:2}}h1,h2,h3{{line-height:1.25;text-wrap:balance}}h2{{margin-top:2.75rem;padding-top:1.25rem;border-top:1px solid var(--line)}}h3{{margin-top:2rem}}
a{{color:var(--a);text-underline-offset:3px}}li{{margin:.35rem 0}}pre,code{{background:var(--panel);border-radius:6px}}code{{font-size:.88em;padding:.1em .3em;overflow-wrap:anywhere}}pre{{padding:1rem;overflow:auto}}pre code{{padding:0;overflow-wrap:normal}}img{{max-width:100%;height:auto}}table{{display:block;overflow-x:auto;border-collapse:collapse}}th,td{{border:1px solid var(--line);padding:.45rem .7rem;text-align:left}}th{{background:var(--panel)}}</style>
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
