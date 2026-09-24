import logging
import shutil
from pathlib import Path

from nicegui.testing import User

from app.admin_status import system_status
from app.auth import users
from app.config import get_settings
from app.db import get_db
from app.jobs import install_log_buffer, jobs, log_buffer
from tests.test_api import FIXTURES, library, logged_in, scan  # noqa: F401  (fixture)
from tests.test_ui import login


async def test_status_shows_problems_jobs_and_log(user: User, library: Path) -> None:  # noqa: F811
    shutil.copy(FIXTURES / "broken.gpx", library / "kaputt.gpx")
    (library / "Touren" / "Runde.sync-conflict-20240101-000000-ABC.gpx").write_text("x")
    await logged_in(user)
    await scan()
    admin = users.list_users(get_db())[0]

    s = system_status(get_db(), get_settings())
    [me] = [u for u in s.users if u.id == admin.id]
    assert (me.errors, me.conflicts) == (1, 1) and me.files >= 3
    assert me.last_scan and me.last_scan.ok and "neu" in (me.last_scan.message or "")
    assert {p.status for p in s.problems} == {"error", "conflict"} and s.problem_count == 2
    assert s.db_size > 0 and s.items > 0

    install_log_buffer()
    logging.getLogger("app.test").warning("Etwas ist schief %s", "gegangen")
    assert log_buffer.lines[0].message == "Etwas ist schief gegangen"
    assert system_status(get_db(), get_settings()).log[0].level == "WARNING"


async def test_system_page(user: User, library: Path) -> None:  # noqa: F811
    await logged_in(user)
    await scan()
    await user.open("/admin/system")
    await user.should_see("Benutzer und Dienste")
    await user.should_see("Bibliothek einlesen")  # the scan job
    user.find("backup-now").click()
    await user.should_see("Gesichert: index-", retries=30)
    assert jobs.last("backup") and jobs.last("backup").ok
    await user.should_see("Datenbank sichern")
    user.find("rescan-admin").click()
    await user.should_see("Einlesen gestartet.")


async def test_system_page_is_admin_only(user: User) -> None:
    users.create_user(get_db(), "bob", "bob-password-1")
    await login(user, "bob", "bob-password-1")
    await user.should_see("Bibliothek", retries=30)
    await user.open("/admin/system")
    await user.should_not_see("Benutzer und Dienste")
