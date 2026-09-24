"""Local user accounts. Usernames double as directory names under ``/data/users/``."""

import re
import sqlite3
from dataclasses import dataclass

from app.auth.passwords import burn_verification, hash_password, needs_rehash, verify_password
from app.db import Database

USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,31}$")
MIN_PASSWORD_LENGTH = 10

_COLUMNS = (
    "id, username, is_admin, is_active, session_version, created_at, auth_source, last_login_at"
)
NO_PASSWORD = "!"  # accounts created by single sign-on: local login impossible


class UserError(ValueError):
    """A user operation was rejected; the message is shown in the UI."""


@dataclass(frozen=True)
class User:
    id: int
    username: str
    is_admin: bool
    is_active: bool
    session_version: int
    created_at: str
    auth_source: str = "local"
    last_login_at: str | None = None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "User":
        return cls(
            id=row["id"],
            username=row["username"],
            is_admin=bool(row["is_admin"]),
            is_active=bool(row["is_active"]),
            session_version=row["session_version"],
            created_at=row["created_at"],
            auth_source=row["auth_source"],
            last_login_at=row["last_login_at"],
        )


def normalize_username(username: str) -> str:
    name = username.strip().lower()
    if not USERNAME_RE.match(name):
        raise UserError(
            "Benutzername: 2–32 Zeichen, nur a–z, 0–9, Punkt, Binde- und Unterstrich, "
            "Beginn mit Buchstabe oder Ziffer."
        )
    return name


def check_password_policy(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise UserError(f"Das Passwort muss mindestens {MIN_PASSWORD_LENGTH} Zeichen lang sein.")


def create_user(db: Database, username: str, password: str, *, is_admin: bool = False) -> User:
    name = normalize_username(username)
    check_password_policy(password)
    pw_hash = hash_password(password)
    try:
        with db.connect() as conn:
            row = conn.execute(
                f"INSERT INTO users (username, pw_hash, is_admin) VALUES (?, ?, ?) "
                f"RETURNING {_COLUMNS}",
                (name, pw_hash, int(is_admin)),
            ).fetchone()
    except sqlite3.IntegrityError as e:
        raise UserError(f"Der Benutzername „{name}“ ist bereits vergeben.") from e
    return User.from_row(row)


def has_password(db: Database, user_id: int) -> bool:
    """False for accounts that only log in via single sign-on."""
    with db.connect() as conn:
        row = conn.execute("SELECT pw_hash FROM users WHERE id = ?", (user_id,)).fetchone()
    return row is not None and row[0] != NO_PASSWORD


def get_user(db: Database, user_id: int) -> User | None:
    with db.connect() as conn:
        row = conn.execute(f"SELECT {_COLUMNS} FROM users WHERE id = ?", (user_id,)).fetchone()
    return User.from_row(row) if row else None


def list_users(db: Database) -> list[User]:
    with db.connect() as conn:
        rows = conn.execute(f"SELECT {_COLUMNS} FROM users ORDER BY username").fetchall()
    return [User.from_row(r) for r in rows]


def count_users(db: Database) -> int:
    with db.connect() as conn:
        return conn.execute("SELECT count(*) FROM users").fetchone()[0]


def authenticate(db: Database, username: str, password: str) -> User | None:
    """Return the active user for valid credentials, otherwise None."""
    with db.connect() as conn:
        row = conn.execute(
            f"SELECT {_COLUMNS}, pw_hash FROM users WHERE username = ?",
            (username.strip().lower(),),
        ).fetchone()
    if row is None:
        burn_verification(password)
        return None
    if not verify_password(row["pw_hash"], password) or not row["is_active"]:
        return None
    with db.connect() as conn:
        if needs_rehash(row["pw_hash"]):
            conn.execute(
                "UPDATE users SET pw_hash = ? WHERE id = ?", (hash_password(password), row["id"])
            )
        conn.execute(
            "UPDATE users SET last_login_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
            (row["id"],),
        )
    return User.from_row(row)


def verify_user_password(db: Database, user_id: int, password: str) -> bool:
    with db.connect() as conn:
        row = conn.execute("SELECT pw_hash FROM users WHERE id = ?", (user_id,)).fetchone()
    return row is not None and verify_password(row["pw_hash"], password)


def set_password(db: Database, user_id: int, password: str) -> User:
    """Set a new password and end all existing sessions of that user."""
    check_password_policy(password)
    pw_hash = hash_password(password)
    with db.connect() as conn:
        row = conn.execute(
            f"UPDATE users SET pw_hash = ?, session_version = session_version + 1 "
            f"WHERE id = ? RETURNING {_COLUMNS}",
            (pw_hash, user_id),
        ).fetchone()
    if row is None:
        raise UserError("Benutzer nicht gefunden.")
    return User.from_row(row)


def _ensure_other_active_admin(conn: sqlite3.Connection, user_id: int) -> None:
    """Guard for operations that take away the target's admin power."""
    target = conn.execute(
        "SELECT is_admin, is_active FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if target is None:
        raise UserError("Benutzer nicht gefunden.")
    if not (target["is_admin"] and target["is_active"]):
        return
    others = conn.execute(
        "SELECT count(*) FROM users WHERE is_admin = 1 AND is_active = 1 AND id != ?", (user_id,)
    ).fetchone()[0]
    if others == 0:
        raise UserError("Es muss mindestens ein aktiver Admin bestehen bleiben.")


def _update_flag(db: Database, user_id: int, column: str, value: bool) -> User:
    with db.transaction() as conn:
        if not value:
            _ensure_other_active_admin(conn, user_id)
        # removing a right or deactivating ends the user's sessions immediately
        bump = "" if value else ", session_version = session_version + 1"
        row = conn.execute(
            f"UPDATE users SET {column} = ?{bump} WHERE id = ? RETURNING {_COLUMNS}",
            (int(value), user_id),
        ).fetchone()
    if row is None:
        raise UserError("Benutzer nicht gefunden.")
    return User.from_row(row)


def set_admin(db: Database, user_id: int, is_admin: bool) -> User:
    return _update_flag(db, user_id, "is_admin", is_admin)


def set_active(db: Database, user_id: int, is_active: bool) -> User:
    return _update_flag(db, user_id, "is_active", is_active)


def delete_user(db: Database, user_id: int) -> None:
    with db.transaction() as conn:
        _ensure_other_active_admin(conn, user_id)
        if conn.execute("DELETE FROM users WHERE id = ?", (user_id,)).rowcount == 0:
            raise UserError("Benutzer nicht gefunden.")
