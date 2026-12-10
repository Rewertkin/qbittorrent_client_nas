import json

import pytest

from src.settings import load_settings, parse_allowed_users

BASE_ENV = {"TG_BOT_TOKEN": "1:a", "QB_USER": "u", "QB_PASSWORD": "p", "TMDB_API": "t", "ALLOWED_USERS": "1"}
BASE_CONFIG = {"addr": "192.168.1.2", "port": 8080, "default_path": "/d", "movies_path": "/m",
               "serials_path": "/s", "search_database": "tmdb"}


@pytest.fixture
def config_file(tmp_path):
    def write(data=None, raw=None):
        path = tmp_path / "config.json"
        path.write_text(raw if raw is not None else json.dumps(BASE_CONFIG if data is None else data),
                        encoding="utf-8")
        return str(path)
    return write


@pytest.mark.parametrize("value, expected", [
    ("111,222", ([111, 222], [])), ("111 222", ([111, 222], [])), ("[111, 222]", ([111, 222], [])),
    ("111,abc", ([111], ["abc"])), ("", ([], [])), (None, ([], [])),
])
def test_parse_allowed_users(value, expected):
    assert parse_allowed_users(value) == expected


def test_full_config_has_no_warnings(config_file):
    s = load_settings(BASE_ENV, config_file())
    assert (s.qb_host, s.qb_port, s.movies_path, s.search_database) == ("192.168.1.2", 8080, "/m", "tmdb")
    assert s.allowed_users == (1,)
    assert (s.metadata_wait_minutes, s.max_workers) == (60, 8)
    assert s.warnings == ()


def test_env_overrides_config(config_file):
    env = dict(BASE_ENV, QB_HOST="10.0.0.5", QB_PORT="9090", MOVIES_PATH="/films", METADATA_WAIT_MINUTES="30")
    s = load_settings(env, config_file())
    assert (s.qb_host, s.qb_port, s.movies_path, s.metadata_wait_minutes) == ("10.0.0.5", 9090, "/films", 30)


def test_empty_env_is_ignored(config_file):
    """Portainer/compose подставляют пустую строку для незаданной переменной"""
    s = load_settings(dict(BASE_ENV, QB_HOST="", MOVIES_PATH="  "), config_file())
    assert (s.qb_host, s.movies_path) == ("192.168.1.2", "/m")


# --- настройки не мешают запуску ---------------------------------------------
def test_nothing_set_does_not_raise(tmp_path):
    s = load_settings({}, str(tmp_path / "missing.json"))
    assert s.tg_bot_token is None and s.search_database == "tmdb"
    text = "\n".join(s.warnings)
    for expected in ("ALLOWED_USERS", "QB_HOST", "QB_USER", "DEFAULT_PATH", "MOVIES_PATH", "SERIALS_PATH"):
        assert expected in text


def test_broken_config_json_is_ignored(config_file):
    s = load_settings(dict(BASE_ENV, QB_HOST="qb"), config_file(raw="{ не json"))
    assert s.qb_host == "qb"
    assert any("config.json не прочитан" in w for w in s.warnings)


def test_invalid_search_database_falls_back_to_tmdb(config_file):
    s = load_settings(dict(BASE_ENV, SEARCH_DATABASE="tmbd"), config_file())
    assert s.search_database == "tmdb"
    assert any("'tmbd'" in w for w in s.warnings)


@pytest.mark.parametrize("name, value, field, default", [
    ("METADATA_WAIT_MINUTES", "abc", "metadata_wait_minutes", 60),
    ("MAX_WORKERS", "0", "max_workers", 8),
    ("QB_PORT", "порт", "qb_port", None),
])
def test_invalid_numbers_fall_back(config_file, name, value, field, default):
    cfg = dict(BASE_CONFIG)
    cfg.pop("port")
    s = load_settings(dict(BASE_ENV, **{name: value}), config_file(cfg))
    assert getattr(s, field) == default
    assert any(name in w for w in s.warnings)


def test_invalid_allowed_users_keeps_valid_ids(config_file):
    s = load_settings(dict(BASE_ENV, ALLOWED_USERS="1, abc, 2"), config_file())
    assert s.allowed_users == (1, 2)
    assert any("abc" in w for w in s.warnings)


def test_allowed_users_fallback_to_config(config_file):
    env = {k: v for k, v in BASE_ENV.items() if k != "ALLOWED_USERS"}
    s = load_settings(env, config_file(dict(BASE_CONFIG, allowed_users=[3])))
    assert s.allowed_users == (3,)
    assert any("config.json" in w for w in s.warnings)


def test_missing_qb_credentials_warns(config_file):
    s = load_settings(dict(BASE_ENV, QB_USER=""), config_file())
    assert any("QB_USER" in w for w in s.warnings)


def test_repository_config_json_is_valid():
    """config.json из репозитория читается без предупреждений о нем"""
    s = load_settings(dict(BASE_ENV))
    assert not any("config.json" in w for w in s.warnings)
