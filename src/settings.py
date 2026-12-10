"""Настройки бота: переменные окружения, config.json и значения по умолчанию.

Приоритет: переменная окружения (непустая) > config.json > значение по умолчанию.
Пустая переменная окружения считается незаданной: Portainer и docker compose
подставляют пустую строку для переменной, которой нет в настройках стека.
"""
import json
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Tuple

DEFAULT_CONFIG_PATH = os.path.join(os.path.dirname(__file__), '..', 'config.json')
SEARCH_DATABASES = ('tmdb', 'kp')


class SettingsError(ValueError):
    """Неверные или отсутствующие обязательные настройки"""


@dataclass(frozen=True)
class Settings:
    tg_bot_token: str
    allowed_users: Tuple[int, ...]
    qb_host: str
    qb_port: int
    qb_user: Optional[str]
    qb_password: Optional[str]
    default_path: str
    movies_path: str
    serials_path: str
    search_database: str
    tmdb_api: Optional[str] = None
    kinopoisk_api: Optional[str] = None
    metadata_wait_minutes: int = 60
    max_workers: int = 8
    log_file: Optional[str] = 'app.log'
    # предупреждения, найденные при загрузке: пишутся в лог после настройки логирования
    warnings: Tuple[str, ...] = field(default=(), compare=False)


# поле -> (переменная окружения, ключ в config.json)
_SOURCES: Dict[str, Tuple[str, Optional[str]]] = {
    'tg_bot_token': ('TG_BOT_TOKEN', None),
    'qb_host': ('QB_HOST', 'addr'),
    'qb_port': ('QB_PORT', 'port'),
    'qb_user': ('QB_USER', None),
    'qb_password': ('QB_PASSWORD', None),
    'default_path': ('DEFAULT_PATH', 'default_path'),
    'movies_path': ('MOVIES_PATH', 'movies_path'),
    'serials_path': ('SERIALS_PATH', 'serials_path'),
    'search_database': ('SEARCH_DATABASE', 'search_database'),
    'tmdb_api': ('TMDB_API', None),
    'kinopoisk_api': ('KINOPOISK_API', None),
    'metadata_wait_minutes': ('METADATA_WAIT_MINUTES', 'metadata_wait_minutes'),
    'max_workers': ('MAX_WORKERS', 'max_workers'),
    'log_file': ('LOG_FILE', 'log_file'),
}
_REQUIRED = ('tg_bot_token', 'qb_host', 'qb_port', 'default_path', 'movies_path', 'serials_path',
             'search_database')
_INTS = ('qb_port', 'metadata_wait_minutes', 'max_workers')


def parse_allowed_users(value: Optional[str]) -> Optional[List[int]]:
    """Разобрать ALLOWED_USERS в список id.
    Допустимые форматы: "111,222", "111 222", "[111, 222]". None, если значение пустое."""
    if value is None or not value.strip():
        return None
    parts = [p for p in re.split(r'[\s,;\[\]]+', value) if p]
    try:
        return [int(p) for p in parts]
    except ValueError as e:
        raise SettingsError(
            f"ALLOWED_USERS должен содержать только числовые id через запятую, получено: {value!r}") from e


def _read_config(path: str) -> dict:
    if not path or not os.path.exists(path):
        return {}
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


def _env(environ: Mapping[str, str], name: str) -> Optional[str]:
    value = environ.get(name)
    if value is None or not value.strip():
        return None
    return value.strip()


def load_settings(environ: Optional[Mapping[str, str]] = None,
                  config_path: Optional[str] = DEFAULT_CONFIG_PATH) -> Settings:
    if environ is None:
        from dotenv import load_dotenv, find_dotenv
        load_dotenv(find_dotenv(usecwd=True))
        environ = os.environ

    config = _read_config(config_path)
    warnings: List[str] = []
    values = {}

    for name, (env_name, config_key) in _SOURCES.items():
        value = _env(environ, env_name)
        if value is None and config_key is not None:
            value = config.get(config_key)
        if value is None:
            continue
        if name in _INTS:
            try:
                value = int(value)
            except (TypeError, ValueError) as e:
                raise SettingsError(f"{env_name} должен быть числом, получено: {value!r}") from e
        values[name] = value

    # необязательные поля без значения по умолчанию в Settings
    values.setdefault('qb_user', None)
    values.setdefault('qb_password', None)

    missing = [_SOURCES[name][0] for name in _REQUIRED if name not in values]
    if missing:
        raise SettingsError("Не заданы обязательные настройки: " + ", ".join(missing))

    if values['search_database'] not in SEARCH_DATABASES:
        raise SettingsError(f"SEARCH_DATABASE должен быть 'tmdb' или 'kp', получено: {values['search_database']!r}")

    allowed = parse_allowed_users(_env(environ, 'ALLOWED_USERS'))
    if allowed is None:
        if 'allowed_users' in config:
            allowed = [int(u) for u in config['allowed_users']]
            warnings.append("allowed_users берется из config.json - перенесите его в ALLOWED_USERS")
        else:
            allowed = []
            warnings.append("Не задан ALLOWED_USERS - доступ к боту запрещен всем")

    if not values.get('qb_user') or not values.get('qb_password'):
        warnings.append("Не заданы QB_USER/QB_PASSWORD - вход в qBittorrent не удастся")

    return Settings(allowed_users=tuple(allowed), warnings=tuple(warnings), **values)
