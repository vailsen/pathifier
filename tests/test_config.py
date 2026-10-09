from pathlib import Path

import pytest

from app.config import ConfigError, load_settings

KEY = "k" * 32


def test_defaults() -> None:
    s = load_settings({"PATHIFIER_SECRET_KEY": KEY})
    assert s.port == 8080
    assert s.host == "0.0.0.0"
    assert s.data_dir == Path("./data").resolve()
    assert s.db_path == s.data_dir / "index.sqlite"
    assert s.admin_user is None


def test_env_overrides(tmp_path: Path) -> None:
    s = load_settings(
        {
            "PATHIFIER_SECRET_KEY": KEY,
            "PATHIFIER_DATA_DIR": str(tmp_path),
            "PATHIFIER_PORT": "9000",
            "PATHIFIER_ADMIN_USER": "root",
            "PATHIFIER_ADMIN_PASSWORD": "pw",
        }
    )
    assert s.data_dir == tmp_path
    assert s.port == 9000
    assert (s.admin_user, s.admin_password) == ("root", "pw")


@pytest.mark.parametrize("key", ["", "short"])
def test_secret_key_required(key: str) -> None:
    with pytest.raises(ConfigError, match="PATHIFIER_SECRET_KEY"):
        load_settings({"PATHIFIER_SECRET_KEY": key})


def test_invalid_port() -> None:
    with pytest.raises(ConfigError, match="PATHIFIER_PORT"):
        load_settings({"PATHIFIER_SECRET_KEY": KEY, "PATHIFIER_PORT": "abc"})


def test_derived_secrets_differ_by_purpose() -> None:
    s = load_settings({"PATHIFIER_SECRET_KEY": KEY})
    assert s.derive_secret("a") != s.derive_secret("b")
    assert s.derive_secret("a") == s.derive_secret("a")
    assert KEY not in s.derive_secret("a")


def test_timezone(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import config
    from app.ui import format as fmt

    assert load_settings({"PATHIFIER_SECRET_KEY": KEY}).timezone == "Europe/Berlin"
    tz = {"PATHIFIER_SECRET_KEY": KEY, "TZ": "America/New_York"}
    assert load_settings(tz).timezone == "America/New_York"  # the container's TZ
    tz["PATHIFIER_TIMEZONE"] = "Europe/Vienna"
    assert load_settings(tz).timezone == "Europe/Vienna"  # ours wins
    with pytest.raises(ConfigError, match="Zeitzone"):
        load_settings({"PATHIFIER_SECRET_KEY": KEY, "PATHIFIER_TIMEZONE": "Mars/Base"})

    # shown in the configured zone, not the container's UTC (summer: UTC+2 in Berlin)
    monkeypatch.delenv("TZ", raising=False)
    monkeypatch.setenv("PATHIFIER_TIMEZONE", "Europe/Berlin")
    config.local_tz.cache_clear()
    try:
        assert fmt.date_time(1719792000) == "01.07.2024, 02:00"  # 2024-07-01 00:00 UTC
        assert fmt.date(1719784800) == "01.07.2024"  # 22:00 UTC the day before
        assert fmt.stamp("2024-01-15T10:00:00Z") == "15.01.2024, 11:00"
    finally:
        config.local_tz.cache_clear()
