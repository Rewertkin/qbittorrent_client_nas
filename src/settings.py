"""Настройки бота: переменные окружения, config.json и значения по умолчанию.

Приоритет: переменная окружения (непустая) > config.json > значение по умолчанию.
Пустая переменная окружения считается незаданной: Portainer и docker compose
подставляют пустую строку для переменной, которой нет в настройках стека.

Настройки не мешают запуску: отсутствующие или неверные значения заменяются
безопасными, а описание проблемы попадает в warnings - бот пишет их в лог
и присылает в Telegram при старте.
"""
import json
import os
import re
from dataclasses import dataclass, field
from typing import List, Mapping, Optional, Tuple

DEFAULT_CONFIG_PATH = os.path.join(os.path.dirname(__file__), '..', 'config.json')
SEARCH_DATABASES = ('tmdb', 'kp')
DEFAULT_SEARCH_DATABASE = 'tmdb'


@dataclass(frozen=True)
class Settings:
    tg_bot_token: Optional[str] = None
    allowed_users: Tuple[int, ...] = ()
    qb_host: Optional[str] = None
    qb_port: Optional[int] = None
    qb_user: Optional[str] = None
    qb_password: Optional[str] = None
    default_path: Optional[str] = None     # None - папка qBittorrent по умолчанию
    movies_path: Optional[str] = None      # None - default_path
    serials_path: Optional[str] = None     # None - default_path
    search_database: str = DEFAULT_SEARCH_DATABASE
    tmdb_api: Optional[str] = None
    kinopoisk_api: Optional[str] = None
    metadata_wait_minutes: int = 60
    max_workers: int = 8
    log_file: Optional[str] = 'app.log'
    # проблемы с настройками: пишутся в лог и присылаются в Telegram при старте
    warnings: Tuple[str, ...] = field(default=(), compare=False)


def parse_allowed_users(value: Optional[str]) -> Tuple[List[int], List[str]]:
    """Разобрать ALLOWED_USERS: "111,222", "111 222", "[111, 222]".
    Возвращает (id, нераспознанные части)."""
    if value is None:
        return [], []
    users, invalid = [], []
    for part in re.split(r'[\s,;\[\]]+', value):
        if not part:
            continue
        try:
            users.append(int(part))
        except ValueError:
            invalid.append(part)
    return users, invalid


def _env(environ: Mapping[str, str], name: str) -> Optional[str]:
    value = environ.get(name)
    if value is None or not str(value).strip():
        return None
    return str(value).strip()


def _read_config(path: Optional[str], warnings: List[str]) -> dict:
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        warnings.append(f"config.json не прочитан ({e}) - используются только переменные окружения")
        return {}
    if not isinstance(data, dict):
        warnings.append("config.json должен содержать объект {...} - файл не используется")
        return {}
    return data


class _Loader:
    def __init__(self, environ: Mapping[str, str], config: dict, warnings: List[str]):
        self.environ, self.config, self.warnings = environ, config, warnings

    def text(self, env_name: str, config_key: Optional[str] = None) -> Optional[str]:
        value = _env(self.environ, env_name)
        if value is None and config_key:
            raw = self.config.get(config_key)
            value = str(raw).strip() if raw is not None and str(raw).strip() else None
        return value

    def number(self, env_name: str, config_key: Optional[str], default: Optional[int],
               minimum: int = 1) -> Optional[int]:
        raw = self.text(env_name, config_key)
        if raw is None:
            return default
        try:
            value = int(raw)
            if value < minimum:
                raise ValueError
            return value
        except ValueError:
            shown = f"{default}" if default is not None else "не задано"
            self.warnings.append(f"{env_name} = {raw!r} - нужно целое число не меньше {minimum}, "
                                 f"используется {shown}")
            return default


def load_settings(environ: Optional[Mapping[str, str]] = None,
                  config_path: Optional[str] = DEFAULT_CONFIG_PATH) -> Settings:
    if environ is None:
        from dotenv import load_dotenv, find_dotenv
        load_dotenv(find_dotenv(usecwd=True))
        environ = os.environ

    warnings: List[str] = []
    config = _read_config(config_path, warnings)
    get = _Loader(environ, config, warnings)

    tg_bot_token = get.text('TG_BOT_TOKEN')

    # --- доступ ---------------------------------------------------------------
    raw_users = _env(environ, 'ALLOWED_USERS')
    users, invalid = parse_allowed_users(raw_users)
    if invalid:
        warnings.append(f"ALLOWED_USERS: пропущены нечисловые значения {', '.join(invalid)}")
    if raw_users is None and 'allowed_users' in config:
        users, invalid = parse_allowed_users(' '.join(str(u) for u in config.get('allowed_users') or []))
        warnings.append("allowed_users берется из config.json - перенесите его в ALLOWED_USERS")
    if not users:
        warnings.append("Не задан ALLOWED_USERS - доступ к боту запрещен всем")

    # --- qBittorrent ------------------------------------------------------------
    qb_host = get.text('QB_HOST', 'addr')
    qb_port = get.number('QB_PORT', 'port', None)
    qb_user, qb_password = get.text('QB_USER'), get.text('QB_PASSWORD')
    if not qb_host:
        warnings.append("Не задан адрес qBittorrent (QB_HOST или addr в config.json) - торренты добавить нельзя")
    if not qb_user or not qb_password:
        warnings.append("Не заданы QB_USER/QB_PASSWORD - вход в qBittorrent не удастся")

    # --- папки ------------------------------------------------------------------
    default_path = get.text('DEFAULT_PATH', 'default_path')
    movies_path = get.text('MOVIES_PATH', 'movies_path')
    serials_path = get.text('SERIALS_PATH', 'serials_path')
    if not default_path:
        warnings.append("Не задан DEFAULT_PATH - торренты без найденного ID пойдут в папку qBittorrent по умолчанию")
    for name, value in (('MOVIES_PATH', movies_path), ('SERIALS_PATH', serials_path)):
        if not value:
            warnings.append(f"Не задан {name} - используется DEFAULT_PATH")

    # --- поиск ID ---------------------------------------------------------------
    search_database = (get.text('SEARCH_DATABASE', 'search_database') or DEFAULT_SEARCH_DATABASE).lower()
    if search_database not in SEARCH_DATABASES:
        warnings.append(f"SEARCH_DATABASE = {search_database!r} - допустимо 'tmdb' или 'kp', "
                        f"используется '{DEFAULT_SEARCH_DATABASE}'")
        search_database = DEFAULT_SEARCH_DATABASE

    return Settings(
        tg_bot_token=tg_bot_token,
        allowed_users=tuple(users),
        qb_host=qb_host,
        qb_port=qb_port,
        qb_user=qb_user,
        qb_password=qb_password,
        default_path=default_path,
        movies_path=movies_path,
        serials_path=serials_path,
        search_database=search_database,
        tmdb_api=get.text('TMDB_API'),
        kinopoisk_api=get.text('KINOPOISK_API'),
        metadata_wait_minutes=get.number('METADATA_WAIT_MINUTES', 'metadata_wait_minutes', 60),
        max_workers=get.number('MAX_WORKERS', 'max_workers', 8),
        log_file=get.text('LOG_FILE', 'log_file') or 'app.log',
        warnings=tuple(warnings),
    )
