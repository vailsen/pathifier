"""Auth provider seam. Local accounts now; OIDC / forward-auth headers (Authelia) later.

Every provider resolves to a local ``User``; the session layer only ever sees that.
"""

from typing import Protocol

from app.auth.users import User, authenticate
from app.db import Database


class CredentialsProvider(Protocol):
    def authenticate(self, username: str, password: str) -> User | None: ...


class LocalAuthProvider:
    def __init__(self, db: Database) -> None:
        self.db = db

    def authenticate(self, username: str, password: str) -> User | None:
        return authenticate(self.db, username, password)
