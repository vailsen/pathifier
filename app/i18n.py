"""Interface language: German texts in the code are the keys, ``app/lang/en.py`` the English ones.

    tr("Alle zeigen")                 a text
    tr("{0} Touren", n)               with values (``str.format``)
    late(message)                    a finished German text: stored states, job names, errors
                                     from background work (written without a user, so German)
    dec("12.5 km")                   decimal comma in German
    tpl("<div>Hinweis</div>")        texts, titles and quoted literals of a Vue slot template

The language belongs to the user (``prefs.language``: auto | de | en; auto = the browser's).
``activate`` puts it on the page: ``<html lang>`` tells the browser code (pathifier_i18n.js).
Where no page and no request is around - background work, worker processes - texts stay German
and are translated with ``late`` when somebody looks at them.
"""

import copy
import re
from collections.abc import Callable
from contextvars import ContextVar
from functools import lru_cache

from nicegui import Client, run, ui
from nicegui.slot import Slot, get_task_id
from starlette.types import ASGIApp, Receive, Scope, Send

from app.lang.en import TEXTS as _EN

SOURCE = "de"
LANGUAGES = {"de": "Deutsch", "en": "English"}
CHOICES = ("auto", *LANGUAGES)
COOKIE = "pf_lang"
_CATALOGUES: dict[str, dict[str, str]] = {"en": _EN}
_HTML_LANG = {"de": "de", "en": "en-GB"}

_request: ContextVar[str | None] = ContextVar("pathifier_lang", default=None)


def page_client() -> Client | None:
    """The page being built or handling an event; None in requests, background tasks, threads.
    (``ui.context`` would leave an empty stack behind for each task - and before the start of
    the app even create a page.)"""
    for slot in reversed(Slot.stacks.get(get_task_id()) or ()):
        try:
            return slot.parent.client
        except RuntimeError:  # the handler removed the very element it was called from
            continue
    return None


def _page_language() -> str | None:
    return getattr(page_client(), "pf_lang", None)


def current() -> str:
    return _page_language() or _request.get() or SOURCE


def _german(key: str) -> str:
    return key.partition("§")[0]  # "Rad§gear": the part after § only tells two meanings apart


def translate(lang: str, text: str, *values: object) -> str:
    out = _CATALOGUES.get(lang, {}).get(text)
    if out is None:
        out = _german(text)
    return out.format(*values) if values else out


def tr(text: str, *values: object) -> str:
    return translate(current(), text, *values)


def dec(text: str) -> str:
    """A number formatted with a point, as the language writes it."""
    return text.replace(".", ",") if current() == SOURCE else text


def thousands(n: int) -> str:
    return f"{n:,}".replace(",", ".") if current() == SOURCE else f"{n:,}"


# ---- finished German texts --------------------------------------------------------------

_FIELD = re.compile(r"\{\d*(![rsa])?(:[^{}]*)?\}")


def _pattern(key: str, value: str) -> str:
    parts, at = [], 0
    for m in _FIELD.finditer(key):
        parts.append(re.escape(key[at : m.start()].replace("{{", "{").replace("}}", "}")))
        parts.append(value)
        at = m.end()
    return "".join([*parts, re.escape(key[at:])])


@lru_cache
def _patterns(lang: str) -> tuple[list, list]:
    """(whole texts, parts with numbers only), the most specific ones first."""
    keys = [k for k in _CATALOGUES[lang] if _FIELD.search(k)]
    keys = [k for k in keys if len(re.findall(r"[^\W\d_]", _FIELD.sub("", k))) >= 4]
    keys.sort(key=lambda k: -len(_FIELD.sub("", k)))
    whole = [(re.compile(_pattern(k, "(.+?)"), re.S), k) for k in keys]
    parts = [(re.compile(_pattern(k, r"(\d+)")), k) for k in keys]
    return whole, parts


def _refill(lang: str, key: str, values: tuple[str, ...]) -> str:
    text = _CATALOGUES[lang][key]
    return _FIELD.sub(lambda m: values[int(re.match(r"\{(\d+)", m[0])[1])], text)


@lru_cache(maxsize=2048)
def _late(lang: str, text: str) -> str:
    catalogue = _CATALOGUES[lang]
    if text in catalogue:
        return catalogue[text]
    whole, parts = _patterns(lang)
    for pattern, key in whole:
        if m := pattern.fullmatch(text):
            return _refill(lang, key, tuple(_late(lang, v) for v in m.groups()))
    for pattern, key in parts:
        text = pattern.sub(lambda m, key=key: _refill(lang, key, m.groups()), text)
    return text


def late(message: object) -> str:
    text = str(message)
    lang = current()
    return text if lang == SOURCE or not text else _late(lang, text)


# names of automatically found groups: "Hausrunde · 12,3 km · nach Norden" (library/series.py)
_GROUP_TAIL = re.compile(r" · (\d+),(\d) km( · (?:nach (\w+)|Runde))?$")


def group_name(name: str | None) -> str:
    text = name or ""
    if current() == SOURCE or not (m := _GROUP_TAIL.search(text)):
        return text
    tail = m[3] or ""
    tail = tr(" · nach {0}", tr(m[4])) if m[4] else tr(tail) if tail else ""
    return f"{late(text[: m.start()])} · {m[1]}.{m[2]} km{tail}"


# ---- Vue slot templates -----------------------------------------------------------------

_TEXT = re.compile(r">([^<>]*[^\W\d_][^<>]*)<")
_LITERAL = re.compile(r"'([^'\n]*[^\W\d_][^'\n]*)'")
_TITLE = re.compile(r'(?<=[ \n])(title|aria-label|label|placeholder)="([^"]+)"')


def tpl(source: str) -> str:
    catalogue = _CATALOGUES.get(current())
    if catalogue is None:
        return source

    def text(m: re.Match) -> str:
        key = " ".join(m[1].split())
        return f">{m[1].replace(m[1].strip(), catalogue[key])}<" if key in catalogue else m[0]

    source = _TEXT.sub(text, source)
    source = _TITLE.sub(lambda m: f'{m[1]}="{catalogue.get(m[2], m[2])}"', source)
    return _LITERAL.sub(lambda m: f"'{catalogue.get(m[1], m[1])}'", source)


# ---- which language ---------------------------------------------------------------------


def accepted(header: str | None) -> str | None:
    """The first language of an Accept-Language header we have; any other one means English."""
    ranked = []
    for i, part in enumerate((header or "").split(",")):
        tag, _, q = part.strip().partition(";q=")
        try:
            weight = float(q) if q else 1.0
        except ValueError:
            weight = 0.0
        if tag and tag != "*" and weight > 0:
            ranked.append((-weight, i, tag[:2].lower()))
    for _, _, lang in sorted(ranked):
        if lang in LANGUAGES:
            return lang
    return "en" if ranked else None


class LanguageMiddleware:
    """Language of a request: the cookie of the user's choice, else the browser's language.
    ``default``: PATHIFIER_LANGUAGE (auto | de | en)."""

    def __init__(self, app: ASGIApp, default: str = "auto") -> None:
        self.app = app
        self.default = default

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        m = re.search(rf"(?:^|;\s*){COOKIE}=(\w+)", headers.get(b"cookie", b"").decode("latin-1"))
        if m and m[1] in LANGUAGES:
            lang = m[1]
        elif self.default in LANGUAGES:
            lang = self.default
        else:
            lang = accepted(headers.get(b"accept-language", b"").decode("latin-1"))
        token = _request.set(lang)
        try:
            await self.app(scope, receive, send)
        finally:
            _request.reset(token)


def activate(choice: str = "auto") -> None:
    """Fix the page's language (called with every page): the user's choice, else the request's."""
    lang = choice if choice in LANGUAGES else _request.get() or SOURCE
    _request.set(lang)
    client = ui.context.client
    client.pf_lang = lang  # type: ignore[attr-defined]
    page = copy.copy(client.page)  # shared by all clients of the route
    page.language = _HTML_LANG[lang]  # type: ignore[assignment]
    client.page = page
    if page.title:  # @ui.page(title=…) is written before there is a language
        client.title = late(page.title)


def remember(choice: str) -> None:
    """Keep the browser's cookie in step with the user's choice (made on any device)."""
    ui.add_head_html(f"<script>{cookie_js(choice)}</script>")


def cookie_js(choice: str) -> str:
    """Browser code that keeps the choice for requests without a page (login, API)."""
    if choice in LANGUAGES:
        value, age = choice, 31536000
    else:
        value, age = "", 0
    return f'document.cookie = "{COOKIE}={value}; path=/; max-age={age}; samesite=lax"'


# an event handler that clears the list its own button was in has no slot left to ask: it also
# carries the page's language itself (tasks it starts inherit it)
_handle_event = Client.handle_event


def _event_in_language(client: Client, msg: dict) -> None:
    token = _request.set(getattr(client, "pf_lang", None))
    try:
        _handle_event(client, msg)
    finally:
        _request.reset(token)


Client.handle_event = _event_in_language  # type: ignore[method-assign]


# run.io_bound hands its threads the language, wherever the app calls it
_io_bound = run.io_bound


def in_language[R](lang: str, callback: Callable[..., R], *args: object, **kwargs: object) -> R:
    """Run ``callback`` with this language (in a thread that knows neither page nor request)."""
    token = _request.set(lang)
    try:
        return callback(*args, **kwargs)
    finally:
        _request.reset(token)


async def io_bound[R](callback: Callable[..., R], *args: object, **kwargs: object) -> R:
    return await _io_bound(in_language, current(), callback, *args, **kwargs)


run.io_bound = io_bound
