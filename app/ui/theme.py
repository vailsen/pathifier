"""Central theme: light, warm neutral background, a single outdoor accent, Inter."""

import copy
import hashlib
from pathlib import Path

from nicegui import app, ui
from nicegui.dependencies import register_importmap_override

from app import i18n

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

# Accent is still an open question in ROADMAP.md (Waldgrün vs. Signal-Orange); change it here.
ACCENT = "#2F6B4F"  # Waldgrün
BACKGROUND = "#F7F4EE"
SURFACE = "#FFFFFF"
TEXT = "#26241F"
MUTED = "#6E685E"
BORDER = "#E6E0D6"

# Dark mode (a choice per user, light stays the default): the same warm neutrals, dimmed -
# warm near-black instead of blue-grey, the forest green lightened so it reads on dark
# (as text and lines; filled buttons then carry dark text, see pathifier.css).
DARK_ACCENT = "#7DBE97"
DARK_BACKGROUND = "#161512"
DARK_SURFACE = "#1F1D19"
DARK_TEXT = "#ECE6DA"
DARK_MUTED = "#A69E90"
DARK_BORDER = "#36322C"
THEMES = ("light", "dark", "auto")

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
  --pf-accent-rgb: 47, 107, 79;
  --pf-on-accent: #FFFFFF;
  --pf-accent-soft: #EAF1EC;
  --pf-bg: {BACKGROUND};
  --pf-surface: {SURFACE};
  --pf-text: {TEXT};
  --pf-muted: {MUTED};
  --pf-border: {BORDER};
  --pf-soft: #EEF0E8;
  --pf-raised: #FFFFFF;
  --pf-strong: #1F2937;
  --pf-line: #F1EDE6;
  --pf-glass: rgba(255, 255, 255, .92);
  --pf-halo: rgba(255, 255, 255, .9);
  --pf-bar-out: #D9D4CA;
  --pf-photo-out: #EFE4D2;
  --pf-warn-bg: #FFF7F4;
  --pf-warn-border: #E9B6A8;
  --pf-good: #2F6B4F;
  --pf-caution: #9A5B00;
  --pf-star: #D08C00;
  --pf-bad: #B3261E;
  --pf-orange-text: #B4641A;
  --pf-sun-night: #26344F;
  --pf-sun-twilight: #EFA35E;
  --pf-sun-day: #F7E3A0;
  --pf-sun-shade: rgba(250, 248, 243, .78);
  --pf-sun-on-night: #E8ECF3;
  --pf-sun-on-day: #5B4417;
  color-scheme: light;
}}
body.body--dark, .pf-dark-scope {{
  --pf-accent: {DARK_ACCENT};
  --pf-accent-rgb: 125, 190, 151;
  --pf-on-accent: #0F2218;
  --pf-accent-soft: #24362B;
  --pf-bg: {DARK_BACKGROUND};
  --pf-surface: {DARK_SURFACE};
  --pf-text: {DARK_TEXT};
  --pf-muted: {DARK_MUTED};
  --pf-border: {DARK_BORDER};
  --pf-soft: #2A2723;
  --pf-raised: #2C2A25;
  --pf-strong: #ECE6DA;
  --pf-line: #2B2824;
  --pf-glass: rgba(31, 29, 25, .92);
  --pf-halo: rgba(22, 21, 18, .9);
  --pf-bar-out: #3B3731;
  --pf-photo-out: #3D3426;
  --pf-warn-bg: #2E1F1B;
  --pf-warn-border: #6B3A30;
  --pf-good: {DARK_ACCENT};
  --pf-caution: #E3A84F;
  --pf-star: #F0B44A;
  --pf-bad: #F2877E;
  --pf-orange-text: #EBA061;
  --pf-sun-night: #1B2438;
  --pf-sun-twilight: #B8743C;
  --pf-sun-day: #C9B46E;
  --pf-sun-shade: rgba(22, 21, 18, .72);
  --pf-sun-on-night: #C9D1DE;
  --pf-sun-on-day: #2A2010;
  /* Quasar's brand colours are set inline on <body> (ui.colors): the lighter green wins */
  --q-primary: {DARK_ACCENT} !important;
  --q-accent: {DARK_ACCENT} !important;
  --q-positive: {DARK_ACCENT} !important;
  --q-secondary: {DARK_MUTED} !important;
  --q-negative: #F2877E !important;
  color-scheme: dark;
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
.body--dark .pf-map-placeholder {{
  background:
    repeating-radial-gradient(circle at 30% 40%, transparent 0 38px,
      rgba(125,190,151,.06) 39px 40px),
    repeating-radial-gradient(circle at 75% 70%, transparent 0 30px,
      rgba(125,190,151,.04) 31px 32px),
    #1C1B17;
}}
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


def versioned(url: str) -> str:
    """``/static/…`` with a short hash of the file's content as query."""
    data = (STATIC_DIR / url.removeprefix("/static/")).read_bytes()
    return f"{url}?v={hashlib.sha256(data).hexdigest()[:10]}"


def setup_theme() -> None:
    """Once per process: static files, font, CSS and element defaults."""
    # always revalidate (ETag -> cheap 304): after an update, phones and the installed app
    # would otherwise mix new map components with an hour-old stylesheet
    app.add_static_files("/static", STATIC_DIR, max_cache_age=0)
    # versioned URLs (content hash): a cache in between (e.g. "Cache Assets" in Nginx Proxy
    # Manager) keys by URL, so after an update the browser gets the new files right away.
    # The import map rewrites the plain "/static/js/…" imports of the map components.
    for path in sorted((STATIC_DIR / "js").glob("*.js")):
        url = f"/static/js/{path.name}"
        register_importmap_override(url, versioned(url))
    ui.add_head_html(_CSS, shared=True)
    ui.add_head_html(
        f'<link rel="stylesheet" href="{versioned("/static/vendor/maplibre/maplibre-gl.css")}">'
        f'<link rel="stylesheet" href="{versioned("/static/css/pathifier.css")}">',
        shared=True,
    )
    ui.button.default_props("no-caps unelevated")
    ui.input.default_props("outlined dense")


EARLY_DARK_JS = """<script>(() => {
  if (__AUTO__ && !matchMedia("(prefers-color-scheme: dark)").matches) return;
  const set = () => {
    if (!document.body) return false;
    document.body.classList.add("body--dark");
    return true;
  };
  if (set()) return;
  const mo = new MutationObserver(() => { if (set()) mo.disconnect(); });
  mo.observe(document.documentElement, { childList: true });
})();</script>"""


def theme_mode(theme: str) -> bool | None:
    """light / dark / auto (the device's setting) -> ``ui.dark_mode`` value."""
    return {"dark": True, "auto": None}.get(theme, False)


def apply_colors(theme: str = "light") -> ui.dark_mode:
    """Per page: Quasar brand colors and the user's light/dark choice (the returned element
    switches it on the open page)."""
    mode = theme_mode(theme)
    client = ui.context.client
    if not hasattr(client, "pf_lang"):  # a page without a login (reset)
        i18n.activate()
    # Quasar starts in the user's mode (else it starts light and the dark-mode element
    # switches a moment later - a white flash on every page change); a copy of the page
    # object: it is shared by all clients of the route
    page = copy.copy(client.page)
    page.dark = mode
    client.page = page
    # ... and dark even before Vue: the body gets Quasar's class as soon as it exists
    if mode is not False:
        ui.add_head_html(EARLY_DARK_JS.replace("__AUTO__", "true" if mode is None else "false"))
    dark = ui.dark_mode(mode)
    client.pf_dark_mode = dark  # type: ignore[attr-defined]
    ui.colors(
        dark=DARK_SURFACE,
        dark_page=DARK_BACKGROUND,
        primary=ACCENT,
        secondary=MUTED,
        accent=ACCENT,
        positive=ACCENT,
        negative="#B3261E",
        warning="#C77700",
        info="#3A6F8F",
    )
    return dark
