import base64
import hashlib
import json
import time
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from nicegui.testing import User

from app.auth import oidc, sso, users
from app.auth.sso import Identity, SSOError
from app.config import ConfigError, get_settings, load_settings
from app.db import Database, get_db
from tests.conftest import ADMIN_USER

ISSUER = "https://auth.example.org"
CLIENT = "pathifier"
SECRET = "client-secret-123"
PUBLIC = "https://pathifier.example.org"


def settings(**changes):
    return replace(get_settings(), **changes)


# ------------------------------------------------------------------ identity -> user


def test_config_validation() -> None:
    env = {"PATHIFIER_SECRET_KEY": "x" * 40}
    with pytest.raises(ConfigError, match="TRUSTED_PROXIES"):
        load_settings({**env, "PATHIFIER_AUTH_MODE": "header"})
    s = load_settings({**env, "PATHIFIER_AUTH_MODE": "header",
                       "PATHIFIER_TRUSTED_PROXIES": "172.18.0.0/16, 10.0.0.5"})  # fmt: skip
    assert len(s.trusted_proxies) == 2
    with pytest.raises(ConfigError, match="PATHIFIER_OIDC_CLIENT_SECRET"):
        oidc_env = {"PATHIFIER_AUTH_MODE": "oidc", "PATHIFIER_OIDC_ISSUER": ISSUER,
                    "PATHIFIER_OIDC_CLIENT_ID": CLIENT, "PATHIFIER_PUBLIC_URL": PUBLIC}  # fmt: skip
        load_settings({**env, **oidc_env})
    with pytest.raises(ConfigError):
        load_settings({**env, "PATHIFIER_TRUSTED_PROXIES": "not-an-ip"})


def test_resolve_creates_links_and_locks(db: Database) -> None:
    s = settings(auth_admin_group="admins")
    users.create_user(db, "root", "root-password-1", is_admin=True)  # not the last admin
    anna = sso.resolve(db, s, Identity("Anna", "header", groups=("family",)))
    assert anna.username == "anna" and not anna.is_admin and anna.auth_source == "header"
    assert not users.has_password(db, anna.id)  # SSO accounts cannot log in locally
    assert users.authenticate(db, "anna", "!") is None

    # group membership grants and removes admin rights
    assert sso.resolve(db, s, Identity("anna", "header", groups=("admins",))).is_admin
    assert not sso.resolve(db, s, Identity("anna", "header", groups=())).is_admin

    # an existing local account is linked by username (OIDC subject stored on first use)
    bob = users.create_user(db, "bob", "bob-password-1")
    linked = sso.resolve(db, s, Identity("bob", "oidc", subject=f"{ISSUER}|b-1"))
    assert linked.id == bob.id and users.has_password(db, bob.id)
    # ...and found by subject even if the username at the provider changes later
    assert sso.resolve(db, s, Identity("bobby", "oidc", subject=f"{ISSUER}|b-1")).id == bob.id
    with pytest.raises(SSOError, match="anderen Anmeldung"):
        sso.resolve(db, s, Identity("bob", "oidc", subject=f"{ISSUER}|someone-else"))

    users.set_active(db, bob.id, False)
    with pytest.raises(SSOError, match="deaktiviert"):
        sso.resolve(db, s, Identity("bob", "oidc", subject=f"{ISSUER}|b-1"))
    with pytest.raises(SSOError, match="passt nicht"):
        sso.resolve(db, s, Identity("anna@example.org", "header"))
    with pytest.raises(SSOError, match="kein Pathifier-Konto"):
        sso.resolve(db, settings(auth_autocreate=False), Identity("carl", "header"))


def test_last_admin_is_never_demoted(db: Database) -> None:
    s = settings(auth_admin_group="admins")
    admin = users.create_user(db, "root", "root-password-1", is_admin=True)
    assert sso.resolve(db, s, Identity("root", "header", groups=())).is_admin
    sso.resolve(db, s, Identity("dora", "header", groups=("admins",)))
    assert not sso.resolve(db, s, Identity("root", "header", groups=())).is_admin
    assert users.get_user(db, admin.id).is_admin is False


def test_env_admin_is_never_demoted_by_groups(db: Database) -> None:
    s = settings(auth_admin_group="admins", admin_user=ADMIN_USER)
    users.create_user(db, "root", "root-password-1", is_admin=True)  # not the last admin
    users.create_user(db, ADMIN_USER, "admin-password-1", is_admin=True)
    assert sso.resolve(db, s, Identity(ADMIN_USER, "header", groups=())).is_admin
    assert not sso.resolve(db, s, Identity("root", "header", groups=())).is_admin


# ------------------------------------------------------------------ forward-auth over HTTP


@pytest.fixture
def header_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Before ``user``: the app reads the settings when it starts."""
    monkeypatch.setenv("PATHIFIER_AUTH_MODE", "header")
    monkeypatch.setenv("PATHIFIER_TRUSTED_PROXIES", "127.0.0.1")  # the test client's address
    monkeypatch.setenv("PATHIFIER_AUTH_ADMIN_GROUP", "admins")
    get_settings.cache_clear()


async def test_forward_auth_header(header_mode: None, user: User) -> None:
    await user.open("/login")
    http = user.http_client
    assert (await http.get("/api/overview")).status_code == 401
    r = await http.get("/api/overview", headers={"Remote-User": "anna", "Remote-Groups": "admins"})
    assert r.status_code == 200
    anna = next(u for u in users.list_users(get_db()) if u.username == "anna")
    assert anna.is_admin and anna.last_login_at
    # pages too: no redirect to the login page
    page = await http.get("/", headers={"Remote-User": "anna"}, follow_redirects=False)
    assert page.status_code == 200
    # an invalid name is refused with an explanation
    page = await http.get("/login", headers={"Remote-User": "a b"}, follow_redirects=False)
    assert "passt nicht zu Pathifier" in page.text


async def test_forward_auth_ignores_untrusted_sources(
    monkeypatch: pytest.MonkeyPatch, user: User
) -> None:
    monkeypatch.setenv("PATHIFIER_AUTH_MODE", "header")
    monkeypatch.setenv("PATHIFIER_TRUSTED_PROXIES", "10.9.9.9")
    get_settings.cache_clear()
    await user.open("/login")
    r = await user.http_client.get("/api/overview", headers={"Remote-User": ADMIN_USER})
    assert r.status_code == 401  # a header from anyone but the proxy means nothing
    monkeypatch.setenv("PATHIFIER_AUTH_MODE", "local")
    monkeypatch.setenv("PATHIFIER_TRUSTED_PROXIES", "127.0.0.1")
    get_settings.cache_clear()
    r = await user.http_client.get("/api/overview", headers={"Remote-User": ADMIN_USER})
    assert r.status_code == 401  # and nothing at all in local mode


# ------------------------------------------------------------------ OpenID Connect


def _jwt(claims: dict) -> str:
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()  # noqa: E731
    return f"{enc({'alg': 'RS256', 'kid': 'k1'})}.{enc(claims)}.c2ln"


class FakeIdP:
    def __init__(self) -> None:
        self.codes: dict[str, dict] = {}
        self.claims = {"preferred_username": "vera", "email": "vera@example.org"}
        self.userinfo = {"groups": ["admins", "family"]}
        self.tamper: dict = {}

    def authorize(self, url: str) -> str:
        """What the provider does after the user logged in: redirect back with a code."""
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert q["client_id"] == CLIENT and q["code_challenge_method"] == "S256"
        assert q["redirect_uri"] == f"{PUBLIC}/auth/oidc/callback"
        code = f"code-{len(self.codes)}"
        self.codes[code] = q
        return f"/auth/oidc/callback?code={code}&state={q['state']}"

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            return httpx.Response(200, json={
                "issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/api/oidc/authorization",
                "token_endpoint": f"{ISSUER}/api/oidc/token",
                "userinfo_endpoint": f"{ISSUER}/api/oidc/userinfo",
            })  # fmt: skip
        if path == "/api/oidc/token":
            expected = "Basic " + base64.b64encode(f"{CLIENT}:{SECRET}".encode()).decode()
            if request.headers.get("authorization") != expected:
                return httpx.Response(401, json={"error": "invalid_client"})
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            q = self.codes.pop(form["code"], None)
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest())
                .rstrip(b"=")
                .decode()
            )
            if q is None or challenge != q["code_challenge"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            claims = {"iss": ISSUER, "aud": CLIENT, "sub": "u-42", "exp": time.time() + 300,
                      "nonce": q["nonce"], **self.claims, **self.tamper}  # fmt: skip
            return httpx.Response(200, json={"id_token": _jwt(claims), "access_token": "at-1"})
        if path == "/api/oidc/userinfo":
            assert request.headers["authorization"] == "Bearer at-1"
            return httpx.Response(200, json={"sub": "u-42", **self.userinfo})
        return httpx.Response(404)


@pytest.fixture
def idp(monkeypatch: pytest.MonkeyPatch) -> FakeIdP:
    fake = FakeIdP()
    for key, value in {
        "PATHIFIER_AUTH_MODE": "oidc", "PATHIFIER_OIDC_ISSUER": ISSUER,
        "PATHIFIER_OIDC_CLIENT_ID": CLIENT, "PATHIFIER_OIDC_CLIENT_SECRET": SECRET,
        "PATHIFIER_PUBLIC_URL": PUBLIC, "PATHIFIER_AUTH_ADMIN_GROUP": "admins",
    }.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    monkeypatch.setattr(oidc, "_transport", httpx.MockTransport(fake.handler))
    oidc._discovery.clear()
    return fake


async def _round_trip(user: User, idp: FakeIdP, next_url: str = "/stats") -> httpx.Response:
    http = user.http_client
    r = await http.get(f"/auth/oidc/login?next={next_url}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(
        f"{ISSUER}/api/oidc/authorization?"
    )
    return await http.get(idp.authorize(r.headers["location"]), follow_redirects=False)


async def test_oidc_login(idp: FakeIdP, user: User) -> None:
    await user.open("/login")
    await user.should_see("Mit Authelia anmelden")
    r = await _round_trip(user, idp)
    assert r.status_code == 303 and r.headers["location"] == "/stats"
    assert (await user.http_client.get("/api/overview")).status_code == 200
    vera = next(u for u in users.list_users(get_db()) if u.username == "vera")
    assert vera.is_admin and vera.auth_source == "oidc"  # groups came from userinfo
    with get_db().connect() as conn:
        ext = conn.execute("SELECT external_id FROM users WHERE id = ?", (vera.id,)).fetchone()[0]
    assert ext == f"{ISSUER}|u-42"


@pytest.mark.parametrize(
    ("tamper", "message"),
    [
        ({"aud": "someone-else"}, "nicht für Pathifier"),
        ({"iss": "https://evil.example.org"}, "anderen Issuer"),
        ({"exp": 1000}, "abgelaufen"),
        ({"nonce": "replayed"}, "nonce"),
    ],
)
async def test_oidc_rejects_bad_tokens(
    idp: FakeIdP, user: User, tamper: dict, message: str
) -> None:
    await user.open("/login")
    idp.tamper = tamper
    r = await _round_trip(user, idp)
    assert r.headers["location"].startswith("/login")
    assert (await user.http_client.get("/api/overview")).status_code == 401
    page = await user.http_client.get(r.headers["location"])
    assert message in page.text


async def test_oidc_rejects_foreign_state(idp: FakeIdP, user: User) -> None:
    await user.open("/login")
    http = user.http_client
    r = await http.get("/auth/oidc/login", follow_redirects=False)
    back = idp.authorize(r.headers["location"]).replace("state=", "state=x")
    r = await http.get(back, follow_redirects=False)
    assert r.headers["location"].startswith("/login")
    assert (await http.get("/api/overview")).status_code == 401
