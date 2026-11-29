import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def inject_app_script():
    for path in sorted(ROOT.glob("*.html")):
        html = path.read_text(encoding="utf-8")
        if path.name.startswith(("galeria-", "portal")) and path.name != "galeria-config.html":
            continue
        if re.search(r'<script\b[^>]*\bsrc=["\x27]/?app\.js(?=[?"\x27])', html):
            continue
        updated = html.replace("</body>", '  <script src="/app.js"></script>\n</body>', 1)
        if updated != html:
            path.write_text(updated, encoding="utf-8")


if __name__ == "__main__":
    inject_app_script()
