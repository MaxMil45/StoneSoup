"""Build and check the project-relative Pages artifact after the frontend build."""

from pathlib import Path
from urllib.parse import urljoin, urlsplit
import re
import markdown

root = Path("frontend/dist")
out = root / "docs"
out.mkdir(exist_ok=True)
pages = {"index": Path("docs/start.md").read_text(encoding="utf8")}
for script in ("stonesoup_tracker.py", "compare_trackers.py", "adsb_live.py"):
    (out / script).write_bytes((Path("examples") / script).read_bytes())
nav = '<a href="../">Viewer</a> ? <a href="./">Guides</a>'
for name, source in pages.items():
    body = markdown.markdown(source, extensions=["fenced_code", "tables", "toc"])
    html = f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Stone Soup ? {name}</title><style>body{{max-width:48rem;margin:auto;padding:2rem;font:18px/1.6 system-ui;color:#183547}}nav{{border-bottom:3px solid #007973;padding-bottom:1rem}}a{{color:#006459}}pre{{background:#eef5f6;padding:1rem;overflow:auto}}code{{overflow-wrap:anywhere}}</style>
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
