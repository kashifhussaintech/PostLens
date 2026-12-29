"""Run this file after changing the project to refresh the single-file demo."""

from pathlib import Path
from app import app


def build():
    """Use Flask to render the sample page, then include its CSS and JavaScript."""
    root = Path(__file__).parent
    with app.test_client() as client:
        response = client.get("/")
        if response.status_code != 200:
            raise ValueError("Check the sample data first.")
    css = (root / "static/style.css").read_text(encoding="utf-8")
    js = (root / "static/app.js").read_text(encoding="utf-8")
    html = response.text.replace('<link rel="stylesheet" href="/static/style.css">', f"<style>{css}</style>")
    html = html.replace('<script src="/static/app.js"></script>', f"<script>{js}</script>")
    html = html.replace('<head>', '''<head>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; form-action 'none'; base-uri 'none'">''')
    (root / "PostLens-Offline.html").write_text(html, encoding="utf-8")


if __name__ == "__main__":
    build()
