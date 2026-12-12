"""The website and the web app share one design system: tokens.css and the font files must be
the same in both places, so the two can't drift apart."""

from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEBSITE = ROOT / "website"
WEB_APP = ROOT / "src" / "lumida" / "web"


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_tokens_are_identical() -> None:
    assert _digest(WEBSITE / "tokens.css") == _digest(WEB_APP / "tokens.css"), (
        "website/tokens.css and src/lumida/web/tokens.css differ: copy one over the other"
    )


def test_fonts_are_identical_and_complete() -> None:
    site_fonts = {p.name: _digest(p) for p in (WEBSITE / "fonts").iterdir()}
    app_fonts = {p.name: _digest(p) for p in (WEB_APP / "fonts").iterdir()}
    assert site_fonts == app_fonts
    referenced = {
        line.split('url("fonts/')[1].split('"')[0]
        for line in (WEB_APP / "tokens.css").read_text(encoding="utf-8").splitlines()
        if 'url("fonts/' in line
    }
    assert referenced <= set(app_fonts), referenced - set(app_fonts)


def test_pages_load_nothing_from_other_sites() -> None:
    for page in (WEBSITE / "index.html", WEB_APP / "index.html"):
        html = page.read_text(encoding="utf-8")
        assert "fonts.googleapis.com" not in html
        assert 'href="tokens.css"' in html
