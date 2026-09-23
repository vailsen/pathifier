"""Settings from environment variables (``PATHIFIER_*``). Defaults live here only."""

import hashlib
import hmac
import os
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

MIN_SECRET_KEY_LENGTH = 32


class ConfigError(RuntimeError):
    """Raised when the environment does not describe a valid configuration."""


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    secret_key: str
    host: str = "0.0.0.0"
    port: int = 8080
    admin_user: str | None = None
    admin_password: str | None = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "index.sqlite"

    @property
    def users_dir(self) -> Path:
        return self.data_dir / "users"

    def derive_secret(self, purpose: str) -> str:
        """Derive an independent secret for one purpose, so the root key is never used twice."""
        return hmac.new(self.secret_key.encode(), purpose.encode(), hashlib.sha256).hexdigest()


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    secret_key = env.get("PATHIFIER_SECRET_KEY", "")
    if len(secret_key) < MIN_SECRET_KEY_LENGTH:
        raise ConfigError(
            f"PATHIFIER_SECRET_KEY muss gesetzt und mindestens {MIN_SECRET_KEY_LENGTH} Zeichen "
            'lang sein, z. B.: python -c "import secrets; print(secrets.token_urlsafe(48))"'
        )
    port_raw = env.get("PATHIFIER_PORT", "8080")
    try:
        port = int(port_raw)
    except ValueError as e:
        raise ConfigError(f"PATHIFIER_PORT ist keine Zahl: {port_raw!r}") from e
    return Settings(
        data_dir=Path(env.get("PATHIFIER_DATA_DIR", "./data")).resolve(),
        secret_key=secret_key,
        host=env.get("PATHIFIER_HOST", "0.0.0.0"),
        port=port,
        admin_user=env.get("PATHIFIER_ADMIN_USER") or None,
        admin_password=env.get("PATHIFIER_ADMIN_PASSWORD") or None,
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()
