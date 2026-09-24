from functools import lru_cache

from app.config import get_settings
from app.db.connection import Database


@lru_cache(maxsize=1)
def get_db() -> Database:
    return Database(get_settings().db_path)


__all__ = ["Database", "get_db"]
