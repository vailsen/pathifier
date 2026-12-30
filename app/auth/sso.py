"""Single sign-on: turn an identity asserted by Authelia (forward-auth headers or OpenID
Connect) into a local ``User``, creating or linking the account as configured.

- Accounts are found by ``external_id`` (OIDC: issuer + sub), else by username. The username
  becomes the data directory name, so it never changes after the first login.
- An existing local account with the same username is linked: Authelia and Pathifier are run
  by the same admin, and the forward-auth header only carries the username anyway.
- ``PATHIFIER_AUTH_ADMIN_GROUP`` makes the admin flag follow group membership, except that the
  last active admin and the ``PATHIFIER_ADMIN_USER`` account are never demoted (the local
  bootstrap admin stays a way back in).
- Deactivated accounts stay locked out, whatever the identity provider says.
"""

import logging
import sqlite3
import time
from dataclasses import dataclass, field

from app.auth.bootstrap import env_admin_name
from app.auth.users import _COLUMNS, NO_PASSWORD, User, UserError, normalize_username
from app.config import Settings
from app.db import Database
from app.i18n import tr

log = logging.getLogger(__name__)


class SSOError(RuntimeError):
    """Login via the identity provider was refused; the message is shown to the user."""


@dataclass(frozen=True)
class Identity:
    username: str
    source: str  # header | oidc
    groups: tuple[str, ...] = field(default_factory=tuple)
    subject: str | None = None  # OIDC: "<issuer>|<sub>"
    email: str | None = None
    name: str | None = None


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _other_active_admins(conn: sqlite3.Connection, user_id: int) -> int:
    return conn.execute(
        "SELECT count(*) FROM users WHERE is_admin = 1 AND is_active = 1 AND id != ?", (user_id,)
    ).fetchone()[0]


def resolve(db: Database, settings: Settings, ident: Identity) -> User:
    try:
        username = normalize_username(ident.username)
    except UserError as e:
        raise SSOError(
            tr(
                "Der Benutzername „{0}“ vom Anmeldedienst passt nicht zu Pathifier (erlaubt: "
                "a–z, 0–9, Punkt, Binde- und Unterstrich).",
                ident.username,
            )
        ) from e
    with db.transaction() as conn:
        row = None
        if ident.subject:
            row = conn.execute(
                f"SELECT {_COLUMNS}, external_id FROM users WHERE external_id = ?", (ident.subject,)
            ).fetchone()
        if row is None:
            row = conn.execute(
                f"SELECT {_COLUMNS}, external_id FROM users WHERE username = ?", (username,)
            ).fetchone()
            if (
                row is not None
                and ident.subject
                and row["external_id"] not in (None, ident.subject)
            ):
                raise SSOError(tr("Das Konto „{0}“ gehört zu einer anderen Anmeldung.", username))
        wants_admin = (
            settings.auth_admin_group in ident.groups if settings.auth_admin_group else None
        )
        if row is None:
            if not settings.auth_autocreate:
                raise SSOError(
                    tr("Für „{0}“ gibt es kein Pathifier-Konto. Bitte den Admin fragen.", username)
                )
            row = conn.execute(
                f"INSERT INTO users (username, pw_hash, is_admin, external_id, auth_source) "
                f"VALUES (?, ?, ?, ?, ?) RETURNING {_COLUMNS}, external_id",
                (username, NO_PASSWORD, int(bool(wants_admin)), ident.subject, ident.source),
            ).fetchone()
            log.info("Konto „%s“ per %s angelegt", username, ident.source)
        if not row["is_active"]:
            raise SSOError(tr("Das Konto „{0}“ ist deaktiviert.", row["username"]))
        user_id = row["id"]
        if ident.subject and row["external_id"] is None:
            conn.execute("UPDATE users SET external_id = ? WHERE id = ?", (ident.subject, user_id))
        if wants_admin is not None and bool(row["is_admin"]) != wants_admin:
            if not wants_admin and row["username"] == env_admin_name(settings):
                log.info("„%s“ ist nicht in %s, bleibt aber Admin (PATHIFIER_ADMIN_USER)",
                         row["username"], settings.auth_admin_group)  # fmt: skip
            elif wants_admin or _other_active_admins(conn, user_id) > 0:
                conn.execute(
                    "UPDATE users SET is_admin = ? WHERE id = ?", (int(wants_admin), user_id)
                )
                change = tr("erteilt") if wants_admin else tr("entzogen")
                log.info("Admin-Recht für „%s“ %s (Gruppe %s)", row["username"], change,
                         settings.auth_admin_group)  # fmt: skip
            else:
                log.warning("„%s“ ist nicht in %s, bleibt aber Admin (letzter aktiver Admin)",
                            row["username"], settings.auth_admin_group)  # fmt: skip
        user_row = conn.execute(
            f"UPDATE users SET last_login_at = ? WHERE id = ? RETURNING {_COLUMNS}",
            (_now(), user_id),
        ).fetchone()
    return User.from_row(user_row)
