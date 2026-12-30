"""OpenID Connect login (e.g. Authelia as identity provider): authorization code flow with
PKCE (S256), state and nonce.

The ID token comes straight from the provider's token endpoint over TLS, so its issuer is
validated by TLS instead of the signature (OpenID Connect Core 3.1.3.7, item 6); all claims
(iss, aud, azp, exp, nonce) are checked. Groups come from the ID token or, if missing there,
from the userinfo endpoint.
"""

import base64
import hashlib
import json
import secrets
import time
from urllib.parse import urlencode

import httpx
from nicegui import app

from app.auth.sso import Identity, SSOError
from app.config import Settings
from app.i18n import tr

FLOW_KEY = "oidc_flow"
FLOW_TTL_S = 600
DISCOVERY_TTL_S = 3600
CLOCK_SKEW_S = 120

_transport: httpx.AsyncBaseTransport | None = None  # tests plug in a fake provider
_discovery: dict[str, tuple[float, dict]] = {}


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=15, transport=_transport)


def redirect_uri(settings: Settings) -> str:
    return f"{settings.public_url}/auth/oidc/callback"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


async def discovery(settings: Settings) -> dict:
    issuer = settings.oidc_issuer or ""
    cached = _discovery.get(issuer)
    if cached and time.time() - cached[0] < DISCOVERY_TTL_S:
        return cached[1]
    try:
        async with _client() as client:
            r = await client.get(f"{issuer}/.well-known/openid-configuration")
            r.raise_for_status()
            doc = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise SSOError(tr("Der Anmeldedienst ist nicht erreichbar ({0}).", type(e).__name__)) from e
    if doc.get("issuer", "").rstrip("/") != issuer:
        raise SSOError(tr("Der Anmeldedienst meldet einen anderen Issuer als konfiguriert."))
    for key in ("authorization_endpoint", "token_endpoint"):
        if not doc.get(key):
            raise SSOError(tr("Der Anmeldedienst nennt keinen {0}.", key))
    _discovery[issuer] = (time.time(), doc)
    return doc


async def start(settings: Settings, next_url: str) -> str:
    """URL of the provider's login page; the flow's secrets stay in this browser's session."""
    doc = await discovery(settings)
    verifier = secrets.token_urlsafe(64)
    flow = {
        "state": secrets.token_urlsafe(24), "nonce": secrets.token_urlsafe(24),
        "verifier": verifier, "next": next_url, "ts": time.time(),
    }  # fmt: skip
    app.storage.user[FLOW_KEY] = flow
    params = {
        "response_type": "code",
        "client_id": settings.oidc_client_id,
        "redirect_uri": redirect_uri(settings),
        "scope": settings.oidc_scopes,
        "state": flow["state"],
        "nonce": flow["nonce"],
        "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
    }
    return f"{doc['authorization_endpoint']}?{urlencode(params)}"


def _claims(id_token: str) -> dict:
    parts = id_token.split(".")
    if len(parts) != 3:
        raise SSOError(tr("Ungültiges ID-Token."))
    try:
        claims = json.loads(_b64url_decode(parts[1]))
    except (ValueError, UnicodeDecodeError) as e:
        raise SSOError(tr("Ungültiges ID-Token.")) from e
    if not isinstance(claims, dict):
        raise SSOError(tr("Ungültiges ID-Token."))
    return claims


def _check(claims: dict, settings: Settings, nonce: str) -> None:
    if str(claims.get("iss", "")).rstrip("/") != settings.oidc_issuer:
        raise SSOError(tr("ID-Token von einem anderen Issuer."))
    aud = claims.get("aud")
    audiences = aud if isinstance(aud, list) else [aud]
    if settings.oidc_client_id not in audiences:
        raise SSOError(tr("ID-Token ist nicht für Pathifier ausgestellt."))
    if len(audiences) > 1 and claims.get("azp") != settings.oidc_client_id:
        raise SSOError(tr("ID-Token ist nicht für Pathifier ausgestellt."))
    now = time.time()
    if not isinstance(claims.get("exp"), int | float) or claims["exp"] < now - CLOCK_SKEW_S:
        raise SSOError(tr("Die Anmeldung ist abgelaufen – bitte erneut versuchen."))
    if claims.get("nonce") != nonce:
        raise SSOError(tr("Die Anmeldung passt nicht zu dieser Sitzung (nonce)."))
    if not claims.get("sub"):
        raise SSOError(tr("ID-Token ohne Benutzerkennung (sub)."))


async def finish(settings: Settings, code: str | None, state: str | None) -> tuple[Identity, str]:
    """Exchange the code, check the ID token -> (identity, where to go next)."""
    flow = app.storage.user.pop(FLOW_KEY, None)
    if (
        not isinstance(flow, dict)
        or not state
        or not secrets.compare_digest(str(flow.get("state", "")), state)
    ):
        raise SSOError(tr("Die Anmeldung passt nicht zu dieser Sitzung – bitte erneut starten."))
    if time.time() - flow.get("ts", 0) > FLOW_TTL_S:
        raise SSOError(tr("Die Anmeldung hat zu lange gedauert – bitte erneut starten."))
    if not code:
        raise SSOError(tr("Der Anmeldedienst hat die Anmeldung abgelehnt."))
    doc = await discovery(settings)
    data = {
        "grant_type": "authorization_code", "code": code,
        "redirect_uri": redirect_uri(settings), "code_verifier": flow["verifier"],
    }  # fmt: skip
    auth = None
    if settings.oidc_token_auth == "client_secret_basic":
        auth = httpx.BasicAuth(settings.oidc_client_id or "", settings.oidc_client_secret or "")
    else:
        data |= {"client_id": settings.oidc_client_id, "client_secret": settings.oidc_client_secret}
    try:
        async with _client() as client:
            r = await client.post(doc["token_endpoint"], data=data, auth=auth)
            if r.status_code >= 400:
                raise SSOError(
                    tr("Der Anmeldedienst hat den Code nicht angenommen ({0}).", r.status_code)
                )
            tokens = r.json()
            claims = _claims(str(tokens.get("id_token", "")))
            _check(claims, settings, flow["nonce"])
            if (
                "groups" not in claims
                and tokens.get("access_token")
                and doc.get("userinfo_endpoint")
            ):
                u = await client.get(
                    doc["userinfo_endpoint"],
                    headers={"Authorization": f"Bearer {tokens['access_token']}"},
                )
                if u.status_code == 200:
                    info = u.json()
                    if info.get("sub") == claims["sub"]:  # never mix two identities
                        claims = {**info, **claims}
    except (httpx.HTTPError, ValueError) as e:
        raise SSOError(tr("Der Anmeldedienst ist nicht erreichbar ({0}).", type(e).__name__)) from e
    username = claims.get("preferred_username") or ""
    if not username:
        raise SSOError(tr("Der Anmeldedienst liefert keinen Benutzernamen (preferred_username)."))
    groups = claims.get("groups") or []
    ident = Identity(
        username=str(username), source="oidc",
        groups=tuple(str(g) for g in groups) if isinstance(groups, list) else (),
        subject=f"{settings.oidc_issuer}|{claims['sub']}",
        email=claims.get("email"), name=claims.get("name"),
    )  # fmt: skip
    return ident, str(flow.get("next") or "/")
