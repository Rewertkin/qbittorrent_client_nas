"""Работа с qBittorrent.

Торрент добавляется один раз с тегом ожидания. Когда qBittorrent получил
список файлов, этот же торрент перемещается в нужную папку - без удаления
и повторного добавления, поэтому метаданные не скачиваются второй раз.
Бот удаляет и меняет только торренты со своим тегом.
"""
import base64
import logging
import re
import threading
from typing import Iterable, List, Optional, Tuple

import qbittorrentapi

from .metadata import TorrentMetadata

logger = logging.getLogger(__name__)

WAIT_TAG = "bot-waiting-metadata"
METADATA_TIMEOUT_TEXT = "Не удалось получить информацию о файлах"


class TorrentError(Exception):
    """Ошибка получения данных о торренте"""


class MetadataTimeout(TorrentError):
    """qBittorrent не успел получить список файлов (мало сидов)"""


def get_info_hash(magnet_link: str) -> str:
    """info hash из магнет ссылки в hex формате (нижний регистр).
    Поддерживаются hex (40 символов) и base32 (32 символа) варианты."""
    match = re.search(r'btih:([a-zA-Z0-9]+)', magnet_link or '')
    if not match:
        raise TorrentError("Не удалось найти хэш магнет ссылки")
    raw_hash = match.group(1)

    if len(raw_hash) == 40 and re.fullmatch(r'[a-fA-F0-9]{40}', raw_hash):
        return raw_hash.lower()
    if len(raw_hash) == 32:
        try:
            return base64.b32decode(raw_hash.upper()).hex()
        except ValueError as e:
            raise TorrentError("Некорректный base32 хэш в магнет ссылке") from e
    raise TorrentError("Некорректный хэш в магнет ссылке")


def describe_error(e: Exception, host: str = '', port='') -> str:
    """Понятное пользователю описание ошибки"""
    if isinstance(e, qbittorrentapi.LoginFailed):
        return "не удалось войти в qBittorrent, проверь QB_USER и QB_PASSWORD"
    if isinstance(e, qbittorrentapi.Forbidden403Error):
        return ("qBittorrent отказал в доступе (403). Возможно, IP бота заблокирован "
                "после неудачных попыток входа - проверь логин/пароль и перезапусти qBittorrent")
    if isinstance(e, qbittorrentapi.APIConnectionError):
        return f"нет связи с qBittorrent ({host}:{port})" if host else "нет связи с qBittorrent"
    return str(e) or type(e).__name__


class _NotConfiguredClient:
    """Заглушка, если адрес qBittorrent не задан: любой вызов дает понятную ошибку"""

    def __getattr__(self, name):
        def fail(*args, **kwargs):
            raise TorrentError("не задан адрес qBittorrent (QB_HOST или addr в config.json)")
        return fail


class _LockedClient:
    """Методы клиента вызываются по одному: клиентом пользуются несколько потоков,
    а requests.Session и повторный вход в qBittorrent не рассчитаны на одновременные вызовы."""

    def __init__(self, inner):
        self._inner = inner
        self._lock = threading.RLock()

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        if not callable(attr):
            return attr

        def locked(*args, **kwargs):
            with self._lock:
                return attr(*args, **kwargs)
        return locked


class QBittorrent:
    def __init__(self, host: Optional[str], port: Optional[int], username: Optional[str],
                 password: Optional[str], client=None):
        self.host = host
        self.port = port
        self._has_credentials = bool(username and password)
        if client is None:
            # клиент не подключается к qBittorrent при создании, только при первом запросе
            client = qbittorrentapi.Client(host=host, port=port, username=username, password=password) \
                if host else _NotConfiguredClient()
        self._client = _LockedClient(client)

    def describe_error(self, e: Exception) -> str:
        return describe_error(e, self.host, self.port)

    def check_connection(self) -> str:
        """Проверить вход в qBittorrent. Возвращает версию qBittorrent."""
        if not self.host:
            raise TorrentError("не задан адрес qBittorrent (QB_HOST или addr в config.json)")
        if not self._has_credentials:
            raise qbittorrentapi.LoginFailed("Не заданы QB_USER/QB_PASSWORD")
        self._client.auth_log_in()
        return self._client.app_version()

    # --- добавление -----------------------------------------------------------
    def add(self, magnet: str, rename: Optional[str] = None, path: Optional[str] = None,
            tags: Iterable[str] = ()) -> str:
        """Добавить торрент на скачивание. Возвращает текст результата для пользователя."""
        try:
            result = self._client.torrents_add(urls=magnet, rename=rename, save_path=path, tags=list(tags))
        except Exception as e:
            logger.exception("Ошибка при добавлении торрента")
            return f"Ошибка при добавлении торрента: {self.describe_error(e)}"

        # qBittorrent возвращает "Fails.", если торрент не добавлен (например, уже есть в клиенте)
        if isinstance(result, str) and result.strip().lower().startswith('fail'):
            return "qBittorrent не добавил торрент (возможно, он уже есть в клиенте)."
        return "Торрент добавлен!"

    # --- ожидание списка файлов -----------------------------------------------
    def _has_wait_tag(self, info_hash: str) -> bool:
        info = self._client.torrents_info(torrent_hashes=info_hash)
        if not info:
            return False
        tags = [t.strip() for t in (info[0].get('tags') or '').split(',')]
        return WAIT_TAG in tags

    def start_wait(self, magnet: str) -> Tuple[str, bool]:
        """Добавить торрент и начать ждать список файлов.
        Возвращает (info_hash, owned): owned=False, если торрент уже был в клиенте
        (добавлен не ботом) - такой торрент бот не удаляет и не меняет."""
        info_hash = get_info_hash(magnet)
        if self._client.torrents_info(torrent_hashes=info_hash):
            return info_hash, self._has_wait_tag(info_hash)
        self._client.torrents_add(urls=magnet, tags=[WAIT_TAG])
        return info_hash, True

    def try_get_files(self, info_hash: str) -> Optional[list]:
        """Список файлов, если qBittorrent уже получил метаданные, иначе None"""
        try:
            files = self._client.torrents_files(info_hash)
        except qbittorrentapi.NotFound404Error:
            # torrents_add возвращает "Ok." раньше, чем торрент появится в клиенте,
            # поэтому первые запросы могут получить 404 - это значит "еще не готово"
            return None
        return files or None

    def get_metadata(self, info_hash: str, files: list) -> TorrentMetadata:
        info = self._client.torrents_info(torrent_hashes=info_hash)
        if not info:
            raise TorrentError("Не удалось получить информацию о торренте")
        return TorrentMetadata.from_qb(info[0].get('name'), files)

    def finish_wait(self, info_hash: str, rename: Optional[str] = None, path: Optional[str] = None,
                    tags: Iterable[str] = (), root_folder: Optional[str] = None,
                    rename_root_to: Optional[str] = None) -> str:
        """Превратить торрент из ожидания в обычную загрузку: папка, имя, теги.
        root_folder -> rename_root_to: переименовать корневую папку торрента (до переноса,
        чтобы файлы сразу легли под нужным именем)."""
        tags = list(tags)
        try:
            if root_folder and rename_root_to and root_folder != rename_root_to:
                self._client.torrents_rename_folder(torrent_hash=info_hash, old_path=root_folder,
                                                    new_path=rename_root_to)
            if path:
                self._client.torrents_set_location(location=path, torrent_hashes=info_hash)
            if rename:
                self._client.torrents_rename(torrent_hash=info_hash, new_torrent_name=rename)
            if tags:
                self._client.torrents_add_tags(tags=tags, torrent_hashes=info_hash)
            self._client.torrents_remove_tags(tags=[WAIT_TAG], torrent_hashes=info_hash)
        except Exception as e:
            logger.exception("Не удалось настроить торрент %s после ожидания", info_hash)
            return f"Ошибка при добавлении торрента: {self.describe_error(e)}"
        return "Торрент добавлен!"

    # --- исправление ID у загружающегося торрента ------------------------------
    def progress(self, info_hash: str) -> Optional[float]:
        """Доля скачанного от 0 до 1; None - торрента нет в клиенте"""
        info = self._client.torrents_info(torrent_hashes=info_hash)
        return float(info[0].get('progress', 0)) if info else None

    def current_metadata(self, info_hash: str) -> TorrentMetadata:
        """Имя и файлы торрента в их текущем виде (с учетом уже переименованной папки)"""
        files = self._client.torrents_files(info_hash)
        return self.get_metadata(info_hash, files)

    def cancel_wait(self, info_hash: str):
        """Удалить торрент из ожидания, если это торрент бота (с тегом ожидания)"""
        try:
            if self._has_wait_tag(info_hash):
                self._client.torrents_delete(delete_files=True, torrent_hashes=info_hash)
        except Exception:
            logger.exception("Не удалось удалить временный торрент %s", info_hash)

    def cleanup_stale_waits(self) -> int:
        """Удалить торренты ожидания, оставшиеся от прошлого запуска:
        ожидания хранятся в памяти, после перезапуска их уже некому завершить"""
        stale: List[dict] = self._client.torrents_info(tag=WAIT_TAG)
        if stale:
            self._client.torrents_delete(delete_files=True, torrent_hashes=[t['hash'] for t in stale])
        return len(stale)
