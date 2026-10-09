"""Code and styles are always revalidated (ETag/Last-Modified -> a cheap 304).

NiceGUI serves the map components without a Cache-Control header, so browsers cache them
heuristically - for hours after an update a phone or the installed app could run a new
component next to an old helper module (e.g. the filter in pathifier_data.js) or the other
way round. ``no-cache`` makes every load ask first.
"""

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_PREFIXES = ("/static/js/", "/static/css/")


def _is_code(path: str) -> bool:
    return path.startswith(_PREFIXES) or ("/_nicegui/" in path and "/components/" in path)


class RevalidateCodeMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _is_code(scope.get("path", "")):
            await self.app(scope, receive, send)
            return

        async def send_revalidating(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", [])
                           if k.lower() != b"cache-control"]  # fmt: skip
                headers.append((b"cache-control", b"no-cache"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_revalidating)
