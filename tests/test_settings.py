import json

import pytest

from src.settings import SettingsError, load_settings, parse_allowed_users

BASE_ENV = {"TG_BOT_TOKEN": "1:a", "QB_USER": "u", "QB_PASSWORD": "p", "TMDB_API": "t", "ALLOWED_USERS": "1"}
BASE_CONFIG = {"addr": "192.168.1.2", "port": 8080, "default_path": "/d", "movies_path": "/m",
               "serials_path": "/s", "search_database": "tmdb"}


@pytest.fixture
def config_file(tmp_path):
    def write(data=None):
        path = tmp_path / "config.json"
        path.write_text(json.dumps(BASE_CONFIG if data is None else data), encoding="utf-8")
        return str(path)
    return write


@pytest.mark.parametrize("value, expected", [
    ("111,222", [111, 222]), ("111, 222", [111, 222]), ("111 222", [111, 222]),
    ("[111, 222]", [111, 222]), ("111", [111]), ("", None), ("   ", None), (None, None),
])
def test_parse_allowed_users(value, expected):
    assert parse_allowed_users(value) == expected


def test_parse_allowed_users_invalid():
    with pytest.raises(SettingsError):
        parse_allowed_users("111,abc")


def test_config_json_values(config_file):
    s = load_settings(BASE_ENV, config_file())
    assert (s.qb_host, s.qb_port, s.movies_path, s.search_database) == ("192.168.1.2", 8080, "/m", "tmdb")
    assert s.allowed_users == (1,)
    assert (s.metadata_wait_minutes, s.max_workers) == (60, 8)   # значения по умолчанию


def test_env_overrides_config(config_file):
    env = dict(BASE_ENV, QB_HOST="10.0.0.5", QB_PORT="9090", MOVIES_PATH="/films", METADATA_WAIT_MINUTES="30")
    s = load_settings(env, config_file())
    assert (s.qb_host, s.qb_port, s.movies_path, s.metadata_wait_minutes) == ("10.0.0.5", 9090, "/films", 30)


def test_empty_env_is_ignored(config_file):
    """Portainer/compose подставляют пустую строку для незаданной переменной"""
    env = dict(BASE_ENV, QB_HOST="", MOVIES_PATH="  ")
    s = load_settings(env, config_file())
    assert (s.qb_host, s.movies_path) == ("192.168.1.2", "/m")


def test_works_without_config_json(tmp_path):
    env = dict(BASE_ENV, QB_HOST="qb", QB_PORT="8080", DEFAULT_PATH="/d", MOVIES_PATH="/m",
               SERIALS_PATH="/s", SEARCH_DATABASE="kp")
    s = load_settings(env, str(tmp_path / "missing.json"))
    assert s.search_database == "kp"


def test_missing_required(config_file):
    with pytest.raises(SettingsError, match="TG_BOT_TOKEN"):
        load_settings({}, config_file())


def test_invalid_search_database(config_file):
    with pytest.raises(SettingsError, match="SEARCH_DATABASE"):
        load_settings(dict(BASE_ENV, SEARCH_DATABASE="tmbd"), config_file())


def test_invalid_int(config_file):
    with pytest.raises(SettingsError, match="QB_PORT"):
        load_settings(dict(BASE_ENV, QB_PORT="abc"), config_file())


def test_allowed_users_fallback_to_config(config_file):
    env = {k: v for k, v in BASE_ENV.items() if k != "ALLOWED_USERS"}
    s = load_settings(env, config_file(dict(BASE_CONFIG, allowed_users=[3])))
    assert s.allowed_users == (3,)
    assert any("config.json" in w for w in s.warnings)


def test_allowed_users_not_set_anywhere(config_file):
    env = dict(BASE_ENV, ALLOWED_USERS="")
    s = load_settings(env, config_file())
    assert s.allowed_users == ()
    assert any("запрещен всем" in w for w in s.warnings)


def test_missing_qb_credentials_warns(config_file):
    s = load_settings(dict(BASE_ENV, QB_USER=""), config_file())
    assert any("QB_USER" in w for w in s.warnings)


def test_repository_config_json_is_valid():
    """config.json из репозитория читается без ошибок"""
    s = load_settings(dict(BASE_ENV))
    assert s.search_database in ("tmdb", "kp")
