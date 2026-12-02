"""Render docs/system_diagram.mmd to docs/system_diagram.png without Node.js.

Uses a local Chrome or Edge in headless mode to run Mermaid (loaded from the
jsDelivr CDN, so an internet connection is needed), then screenshots the result.

usage: python docs/render_diagram.py [in.mmd] [out.png] [--scale 2] [--svg out.svg]

Set the CHROME environment variable to the browser's path if it isn't found.
"""
import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DOCS = Path(__file__).resolve().parent
MERMAID = "https://cdn.jsdelivr.net/npm/mermaid@11.4.1/dist/mermaid.min.js"
CONFIG = {
    "startOnLoad": False,
    "theme": "default",
    "fontFamily": "Arial, Helvetica, sans-serif",
    "flowchart": {"htmlLabels": True, "curve": "basis",
                  "nodeSpacing": 40, "rankSpacing": 55, "padding": 12},
}
BROWSERS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]


def find_browser():
    if os.environ.get("CHROME"):
        return os.environ["CHROME"]
    for p in BROWSERS:
        if Path(p).exists():
            return p
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "msedge"):
        if shutil.which(name):
            return shutil.which(name)
    sys.exit("Chrome or Edge not found; set CHROME to the browser's path")


def headless(browser, profile, args):
    cmd = [browser, "--headless=new", "--disable-gpu", "--no-first-run",
           "--no-default-browser-check", f"--user-data-dir={profile}", *args]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=180)


def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mmd", nargs="?", default=DOCS / "system_diagram.mmd", type=Path)
    ap.add_argument("png", nargs="?", default=DOCS / "system_diagram.png", type=Path)
    ap.add_argument("--scale", type=float, default=2.0, help="pixels per CSS pixel (default 2)")
    ap.add_argument("--pad", type=int, default=24, help="white border in CSS pixels")
    ap.add_argument("--svg", type=Path, help="also save Mermaid's SVG here")
    a = ap.parse_args()

    browser = find_browser()
    src = a.mmd.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="render_diagram_", ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        profile = tmp / "profile"

        # 1. Run Mermaid and read the SVG back out of the page.
        page = tmp / "render.html"
        page.write_text(f"""<!doctype html><html><head><meta charset="utf-8">
<script src="{MERMAID}"></script></head><body>
<div id="src" style="display:none">{html.escape(src)}</div>
<div id="out"></div>
<script>
mermaid.initialize({json.dumps(CONFIG)});
mermaid.render('diagram', document.getElementById('src').textContent)
  .then(r => {{ document.getElementById('out').textContent = r.svg; }})
  .catch(e => {{ document.getElementById('out').textContent = 'ERROR ' + e; }});
</script></body></html>""", encoding="utf-8")
        r = headless(browser, profile, ["--virtual-time-budget=30000", "--dump-dom", page.as_uri()])
        m = re.search(r'<div id="out">(.*?)</div>', r.stdout, re.S)
        svg = html.unescape(m.group(1)) if m else ""
        if not svg.startswith("<svg"):
            sys.exit("Mermaid did not render (no internet, or a syntax error in the .mmd):\n"
                     + (svg or r.stderr)[-2000:])
        vb = re.search(r'viewBox="[-\d.]+ [-\d.]+ ([\d.]+) ([\d.]+)"', svg)
        w, h = float(vb.group(1)), float(vb.group(2))
        if a.svg:
            a.svg.write_text(svg, encoding="utf-8", newline="\n")

        # 2. Screenshot the SVG at its natural size on a white background.
        W, H = round(w + 2 * a.pad), round(h + 2 * a.pad)
        view = tmp / "view.html"
        view.write_text(f"""<!doctype html><html><head><meta charset="utf-8"><style>
html, body {{ margin: 0; background: #fff; overflow: hidden; }}
#d {{ padding: {a.pad}px; }}
#d svg {{ width: {w}px !important; height: {h}px !important; max-width: none !important; }}
</style></head><body><div id="d">{svg}</div></body></html>""", encoding="utf-8")
        out = a.png.resolve()
        out.unlink(missing_ok=True)
        r = headless(browser, profile, [f"--window-size={W},{H}", f"--force-device-scale-factor={a.scale}",
                                        "--hide-scrollbars", "--virtual-time-budget=5000",
                                        f"--screenshot={out}", view.as_uri()])
        if not out.exists():
            sys.exit("screenshot failed:\n" + r.stderr[-2000:])
    print(f"wrote {out} ({round(W * a.scale)} x {round(H * a.scale)} px)")


if __name__ == "__main__":
    main()
