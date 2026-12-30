import logging
import os
import sqlite3

from app.auth.users import (
    UserError,
    check_password_policy,
    count_users,
    create_user,
    normalize_username,
)
from app.config import ConfigError, Settings
from app.db import Database
from app.i18n import tr

log = logging.getLogger(__name__)


def check_first_start(db: Database, settings: Settings) -> None:
    """Catch the usual mistakes of a first installation before the server starts, as a
    ``ConfigError`` with one readable line instead of a traceback."""
    folder = settings.data_dir
    try:
        folder.mkdir(parents=True, exist_ok=True)
        writable = os.access(folder, os.W_OK | os.X_OK)
    except OSError:
        writable = False
    if not writable:
        raise ConfigError(
            tr(
                "Kein Schreibzugriff auf {0}. Der Ordner muss dem Benutzer mit UID {1} gehören, "
                "z. B.: sudo chown {1}:{2} data",
                folder,
                os.getuid(),
                os.getgid(),
            )
        )
    if not settings.admin_user or not settings.admin_password:
        return
    try:
        first = not db.path.exists() or count_users(db) == 0
    except sqlite3.OperationalError:  # no user table yet
        first = True
    if first:
        try:
            normalize_username(settings.admin_user)
            check_password_policy(settings.admin_password)
        except UserError as e:
            raise ConfigError(f"PATHIFIER_ADMIN_USER / PATHIFIER_ADMIN_PASSWORD: {e}") from e


def env_admin_name(settings: Settings) -> str | None:
    """The normalized ``PATHIFIER_ADMIN_USER``, or None (unset or not a valid name)."""
    if not settings.admin_user:
        return None
    try:
        return normalize_username(settings.admin_user)
    except UserError:
        return None


def bootstrap_admin(db: Database, settings: Settings) -> bool:
    """Create the admin from env on first start (empty user table). Returns True if created.

    With users present, ``PATHIFIER_ADMIN_USER`` still promotes an existing account of that
    name to admin (its password is never touched); other admins are never demoted."""
    if count_users(db) > 0:
        promote_env_admin(db, settings)
        return False
    if not settings.admin_user or not settings.admin_password:
        log.warning(
            "Noch kein Benutzer vorhanden. PATHIFIER_ADMIN_USER und PATHIFIER_ADMIN_PASSWORD "
            "setzen und neu starten, um den Admin anzulegen."
        )
        return False
    user = create_user(db, settings.admin_user, settings.admin_password, is_admin=True)
    log.info("Admin „%s“ angelegt. ADMIN-Variablen können entfernt werden.", user.username)
    return True


def promote_env_admin(db: Database, settings: Settings) -> bool:
    """Make the account named by ``PATHIFIER_ADMIN_USER`` an admin. True if it changed."""
    name = env_admin_name(settings)
    if name is None:
        return False
    with db.transaction() as conn:
        row = conn.execute("SELECT id, is_admin FROM users WHERE username = ?", (name,)).fetchone()
        if row is None:
            log.warning("PATHIFIER_ADMIN_USER „%s“: kein Konto mit diesem Namen", name)
            return False
        if row["is_admin"]:
            return False
        conn.execute("UPDATE users SET is_admin = 1 WHERE id = ?", (row["id"],))
    log.info("„%s“ ist jetzt Admin (PATHIFIER_ADMIN_USER)", name)
    return True
