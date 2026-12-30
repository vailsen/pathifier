"""Encryption of third-party tokens (Garmin, Immich) at rest."""

import base64
import hashlib
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings
from app.db import Database
from app.i18n import tr


class SecretError(RuntimeError):
    """Stored secret cannot be decrypted (e.g. PATHIFIER_SECRET_KEY changed)."""


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    key = hashlib.sha256(get_settings().derive_secret("fernet-tokens").encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def store(db: Database, user_id: int, service: str, secret: str) -> None:
    token = _fernet().encrypt(secret.encode()).decode()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO credentials (user_id, service, ciphertext) VALUES (?, ?, ?) "
            "ON CONFLICT (user_id, service) DO UPDATE SET ciphertext = excluded.ciphertext, "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
            (user_id, service, token),
        )


def load(db: Database, user_id: int, service: str) -> str | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT ciphertext FROM credentials WHERE user_id = ? AND service = ?",
            (user_id, service),
        ).fetchone()
    if row is None:
        return None
    try:
        return _fernet().decrypt(row[0].encode()).decode()
    except InvalidToken as e:
        raise SecretError(
            tr(
                "Gespeicherte Zugangsdaten sind nicht lesbar (wurde PATHIFIER_SECRET_KEY "
                "geändert?)."
            )
        ) from e


def delete(db: Database, user_id: int, service: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "DELETE FROM credentials WHERE user_id = ? AND service = ?", (user_id, service)
        )
