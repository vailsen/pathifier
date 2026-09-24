import logging

from app.auth.users import count_users, create_user
from app.config import Settings
from app.db import Database

log = logging.getLogger(__name__)


def bootstrap_admin(db: Database, settings: Settings) -> bool:
    """Create the admin from env on first start (empty user table). Returns True if created."""
    if count_users(db) > 0:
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
