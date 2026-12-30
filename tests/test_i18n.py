"""The English translation: complete, consistent, and chosen per user."""

import ast
import gc
import re
import shutil
import string
import subprocess
from pathlib import Path

import pytest
from nicegui import ui
from nicegui.testing import User

from app import i18n, prefs
from app.config import get_settings
from app.db import get_db
from app.ingest.symbols import SYMBOLS
from app.ingest.types import ACTIVITY_TYPES
from app.integrations import garmin_gear, garmin_summary, overpass, weather
from app.lang.en import TEXTS
from app.library import garmin_tree, tree
from app.library.paths import PLANS_FOLDER
from app.routing import profiles
from app.routing.segments import PRESETS
from app.ui import appearance, library_panel, map_settings
from app.ui.pages import admin_system
from tests.test_ui import login

APP = Path(__file__).parent.parent / "app"
WORD = re.compile(r"[^\W\d_]{2}")
# the same word in both languages needs no entry
SAME = {"Name", "Tour", "Symbol", "Start", "Element", "bike"}


def _keys() -> set[str]:
    """Every literal handed to ``tr`` (also as a branch: ``tr("a" if x else "b")``)."""
    found = set()

    def literals(node: ast.AST) -> None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.add(node.value)
        elif isinstance(node, ast.IfExp):
            literals(node.body)
            literals(node.orelse)
        elif isinstance(node, ast.BoolOp):
            for v in node.values:
                literals(v)

    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "tr" and node.args:
                literals(node.args[0])
    return found


def test_every_text_has_an_english_one() -> None:
    assert sorted(k for k in _keys() - TEXTS.keys() - SAME if WORD.search(k)) == []


def test_labels_translated_at_display_have_an_english_one() -> None:
    labels = [
        *(t.name for t in ACTIVITY_TYPES), *(s.label for s in SYMBOLS), PLANS_FOLDER, *PRESETS,
        *garmin_gear.KIND_LABELS.values(), *garmin_gear.STYLE_LABELS.values(),
        *garmin_summary.EFFECTS.values(), *overpass.KIND_LABELS.values(),
        *weather.LABELS.values(), *garmin_tree.MONTHS, *garmin_tree.MODES.values(),
        *tree.FILE_SORTS.values(),
        *tree.FOLDER_SORTS.values(), *appearance.OPTIONS.values(),
        *map_settings.STYLE_OPTIONS.values(), *library_panel._PATTERN_LABELS.values(),
        *admin_system.STATE_LABELS.values(),
        *(p.label for p in profiles.PROFILES.values()),
        *(q.label for p in profiles.PROFILES.values() for q in p.params),
        *(c[1] for p in profiles.PROFILES.values() for q in p.params for c in q.choices),
    ]  # fmt: skip
    english = {  # spelled the same
        *SAME, "April", "August", "September", "November", "DACH", "Mountainbike", "Gravelbike",
        "Kajak", "Ski", "Trailrunning", "Restaurant", "Information", "Bar", "Hotel", "Camping",
        "ok", "Mountainbiking", "Gravel", "Tempo", "Basis", "Museum", "Park", "egal",
        "Bus", "Café", "Fitness", "MTB", "Sprint",
        "T1", "T2", "T3", "T4", "T5", "VO2max", "WC", "neutral",
    }  # fmt: skip
    assert sorted({x for x in labels if x not in TEXTS and x not in english}) == []


def test_names_the_browser_shows_are_in_its_catalogue() -> None:
    source = (APP / "static/js/pathifier_lang_en.js").read_text()
    names = [
        *(t.name for t in ACTIVITY_TYPES), *garmin_gear.KIND_LABELS.values(),
        *garmin_gear.STYLE_LABELS.values(), *overpass.KIND_LABELS.values(),
        *weather.LABELS.values(),
    ]  # fmt: skip
    assert [n for n in names if n in TEXTS and f'  "{n}": ' not in source] == []


def test_placeholders_survive_the_translation() -> None:
    def fields(text: str) -> set[str]:
        return {f for _, f, _, _ in string.Formatter().parse(text) if f and f.isdigit()}

    wrong = [k for k, v in TEXTS.items() if "{{" not in k and not fields(v) <= fields(k)]
    assert wrong == []


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_browser_catalogue_is_complete() -> None:
    """The same for the JS modules: ``tr("…")``, tagged templates and ``tpl`` markup."""
    script = Path(__file__).parent / "js" / "i18n_test.mjs"
    subprocess.run(["node", str(script)], check=True, timeout=60)


@pytest.mark.parametrize(
    ("header", "language"),
    [("de-DE,de;q=0.9,en;q=0.8", "de"), ("en-GB,en;q=0.9", "en"), ("fr,en;q=0.5", "en"),
     ("fr-FR", "en"), ("", None)],
)  # fmt: skip
def test_the_browser_language_decides(header: str, language: str | None) -> None:
    assert i18n.accepted(header) == language


def test_stored_german_messages_are_shown_in_english() -> None:
    text = i18n.in_language("de", i18n.tr, "Ziel: {0}", "Kettenweg")
    assert text == "Ziel: Kettenweg"
    assert i18n.in_language("en", i18n.late, text) == "Target: Kettenweg"
    assert i18n.in_language("de", i18n.late, text) == text
    assert i18n.in_language("en", i18n.late, "not ours") == "not ours"


async def test_a_handler_that_removed_its_own_button_keeps_the_language(user: User) -> None:
    seen: list[str] = []

    @ui.page("/probe")
    def probe() -> None:
        i18n.activate("en")
        box = ui.column()

        def click() -> None:
            box.clear()
            gc.collect()
            seen.append(i18n.tr("Abbrechen"))

        with box:
            ui.button("probe", on_click=click)

    await user.open("/probe")
    button = next(iter(user.find("probe").elements))
    listener = next(x for x in button._event_listeners.values() if x.type == "click")
    msg = {"id": button.id, "listener_id": listener.id, "args": []}
    client = button.client
    del button, listener
    client.handle_event(msg)
    assert seen == ["Cancel"]


async def test_a_user_picks_the_language(user: User) -> None:
    await login(user)
    await user.should_see("Bibliothek")
    await user.open("/account")
    await user.should_see("Passwort ändern")
    with get_db().transaction() as conn:
        uid = conn.execute("SELECT id FROM users").fetchone()[0]
        prefs.set_language(conn, uid, "xx")  # ignored
        assert prefs.language(conn, uid) == "auto"
        prefs.set_language(conn, uid, "en")
    await user.open("/account")
    await user.should_see("Change password")
    await user.should_not_see("Passwort ändern")
    page = await user.http_client.get("/account")
    assert '<html lang="en' in page.text or 'lang="en' in page.text
    assert "Account · Pathifier" in page.text
    api = await user.http_client.get("/api/items/999999")
    assert api.status_code == 404 and "nicht" not in api.text


def test_the_server_can_set_the_language(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATHIFIER_LANGUAGE", "en")
    get_settings.cache_clear()
    assert get_settings().language == "en"
