import pytest

from src.config_data import Config, Env_keys, parse_allowed_users, get_allowed_users


@pytest.mark.parametrize("value, expected", [
    ("111,222", [111, 222]),
    ("111, 222", [111, 222]),
    ("111 222", [111, 222]),
    ("[111, 222]", [111, 222]),
    ("111", [111]),
    ("", []),
    (None, None),
])
def test_parse_allowed_users(value, expected):
    assert parse_allowed_users(value) == expected


def test_parse_allowed_users_invalid():
    with pytest.raises(ValueError):
        parse_allowed_users("111,abc")


def env(allowed):
    return Env_keys(None, None, None, None, None, allowed)


def test_allowed_users_from_env_has_priority():
    assert get_allowed_users(env([1, 2]), Config({"allowed_users": [3]})) == [1, 2]


def test_allowed_users_fallback_to_config():
    assert get_allowed_users(env(None), Config({"allowed_users": [3]})) == [3]


def test_allowed_users_not_set_anywhere():
    assert get_allowed_users(env(None), Config({})) == []


# --- понятные ошибки qBittorrent ---------------------------------------------
from unittest.mock import patch
import qbittorrentapi
import src.qbittorrent_client as qb


def test_describe_login_failed():
    assert "QB_USER" in qb.describe_error(qbittorrentapi.LoginFailed())


def test_describe_empty_exception_not_blank():
    class SilentError(Exception):
        pass
    assert qb.describe_error(SilentError()) == "SilentError"


def test_check_connection_without_credentials():
    with patch.object(qb, "QBITTORRENT_USERNAME", None):
        with pytest.raises(qbittorrentapi.LoginFailed):
            qb.check_connection()


def test_startup_reports_missing_tmdb_token(caplog):
    import src.main as main
    with patch.object(main.tmdb.env_keys, "TMDB_API", None), \
            patch.object(main.config, "search_database", "tmdb"), \
            patch.object(qb, "check_connection", return_value="5.0"), \
            patch.object(qb, "cleanup_stale_waits", return_value=0):
        main.startup_checks()
    assert "не задан TMDB_API" in caplog.text
