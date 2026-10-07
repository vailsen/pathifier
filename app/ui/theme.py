"""Central theme: light, warm neutral background, a single outdoor accent, Inter."""

from pathlib import Path

from nicegui import app, ui

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

# Accent is still an open question in ROADMAP.md (Waldgrün vs. Signal-Orange); change it here.
ACCENT = "#2F6B4F"  # Waldgrün
BACKGROUND = "#F7F4EE"
SURFACE = "#FFFFFF"
TEXT = "#26241F"
MUTED = "#6E685E"
BORDER = "#E6E0D6"

_LATIN = (
    "U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,"
    "U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD"
)
_LATIN_EXT = (
    "U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,U+0329,"
    "U+1D00-1DBF,U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C0,U+2113,U+2C60-2C7F,"
    "U+A720-A7FF"
)


def _font_face(file: str, unicode_range: str) -> str:
    return (
        "@font-face{font-family:'Inter';font-style:normal;font-display:swap;"
        f"font-weight:100 900;src:url('/static/fonts/{file}') format('woff2');"
        f"unicode-range:{unicode_range};}}"
    )


_CSS = f"""
<style>
{_font_face("inter-latin-ext-wght-normal.woff2", _LATIN_EXT)}
{_font_face("inter-latin-wght-normal.woff2", _LATIN)}
:root {{
  --pf-accent: {ACCENT};
  --pf-bg: {BACKGROUND};
  --pf-surface: {SURFACE};
  --pf-text: {TEXT};
  --pf-muted: {MUTED};
  --pf-border: {BORDER};
}}
body {{
  background: var(--pf-bg);
  color: var(--pf-text);
  font-family: 'Inter', system-ui, -apple-system, 'Segoe UI', sans-serif;
  -webkit-font-smoothing: antialiased;
}}
.q-header.pf-header {{
  background: var(--pf-surface);
  color: var(--pf-text);
  border-bottom: 1px solid var(--pf-border);
}}
.q-drawer {{ background: var(--pf-surface); }}
.q-drawer--bordered.q-drawer--left {{ border-right: 1px solid var(--pf-border); }}
.q-card {{
  border-radius: 14px;
  box-shadow: 0 1px 2px rgba(38, 36, 31, .06), 0 4px 16px rgba(38, 36, 31, .06);
}}
.q-btn {{ letter-spacing: 0; border-radius: 10px; }}
.pf-muted {{ color: var(--pf-muted); }}
.pf-section-title {{
  font-size: .75rem; font-weight: 600; letter-spacing: .06em;
  text-transform: uppercase; color: var(--pf-muted);
}}
.pf-map-placeholder {{
  background:
    repeating-radial-gradient(circle at 30% 40%, transparent 0 38px, rgba(47,107,79,.07) 39px 40px),
    repeating-radial-gradient(circle at 75% 70%, transparent 0 30px, rgba(47,107,79,.05) 31px 32px),
    #EEF0E8;
}}
</style>
"""


def setup_theme() -> None:
    """Once per process: static files, font, CSS and element defaults."""
    # always revalidate (ETag -> cheap 304): after an update, phones and the installed app
    # would otherwise mix new map components with an hour-old stylesheet
    app.add_static_files("/static", STATIC_DIR, max_cache_age=0)
    ui.add_head_html(_CSS, shared=True)
    ui.add_head_html(
        '<link rel="stylesheet" href="/static/vendor/maplibre/maplibre-gl.css">'
        '<link rel="stylesheet" href="/static/css/pathifier.css">',
        shared=True,
    )
    ui.button.default_props("no-caps unelevated")
    ui.input.default_props("outlined dense")


def apply_colors() -> None:
    """Per page: Quasar brand colors."""
    ui.colors(
        primary=ACCENT,
        secondary=MUTED,
        accent=ACCENT,
        positive=ACCENT,
        negative="#B3261E",
        warning="#C77700",
        info="#3A6F8F",
    )
