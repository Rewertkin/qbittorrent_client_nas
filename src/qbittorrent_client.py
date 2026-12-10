import base64
import logging
import os
import re
import threading

import qbittorrentapi

from .config_data import env_keys, config

logger = logging.getLogger(__name__)


class GetInfoFromMagnet(Exception):
    """Исключение при получении данных о торренте по магнет ссылке"""
    pass


class MetadataTimeout(GetInfoFromMagnet):
    """qBittorrent не успел получить список файлов (мало сидов)"""
    pass


METADATA_TIMEOUT_TEXT = "Не удалось получить информацию о файлах"


# Тег торрентов, которые бот добавил и для которых ждет список файлов.
# Бот удаляет и меняет только торренты с этим тегом.
WAIT_TAG = "bot-waiting-metadata"


QBITTORRENT_HOST = config.addr
QBITTORRENT_PORT = config.port
QBITTORRENT_USERNAME = env_keys.QB_USER
QBITTORRENT_PASSWORD = env_keys.QB_PASSWORD

class _LockedClient:
    """Клиент qBittorrent, к которому методы вызываются по одному.
    Клиентом пользуются сразу несколько потоков (обработка сообщений и фоновое ожидание),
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


# Клиент не подключается к qBittorrent при создании, только при первом запросе
client = _LockedClient(qbittorrentapi.Client(
    host=QBITTORRENT_HOST,
    port=QBITTORRENT_PORT,
    username=QBITTORRENT_USERNAME,
    password=QBITTORRENT_PASSWORD,
))


def describe_error(e: Exception) -> str:
    """Понятное пользователю описание ошибки qBittorrent"""
    if isinstance(e, qbittorrentapi.LoginFailed):
        return "не удалось войти в qBittorrent, проверь QB_USER и QB_PASSWORD в .env"
    if isinstance(e, qbittorrentapi.Forbidden403Error):
        return ("qBittorrent отказал в доступе (403). Возможно, IP бота заблокирован "
                "после неудачных попыток входа - проверь логин/пароль и перезапусти qBittorrent")
    if isinstance(e, qbittorrentapi.APIConnectionError):
        return f"нет связи с qBittorrent ({QBITTORRENT_HOST}:{QBITTORRENT_PORT})"
    return str(e) or type(e).__name__


def check_connection() -> str:
    """Проверить вход в qBittorrent при старте бота. Возвращает версию qBittorrent.
    При ошибке выбрасывает исключение qbittorrentapi."""
    if not QBITTORRENT_USERNAME or not QBITTORRENT_PASSWORD:
        raise qbittorrentapi.LoginFailed("Не заданы QB_USER/QB_PASSWORD в .env")
    client.auth_log_in()
    return client.app.version


def get_info_hash(magnet_link: str) -> str:
    """Получить info hash из магнет ссылки в hex формате (нижний регистр).
    Поддерживаются hex (40 символов) и base32 (32 символа) варианты."""
    match = re.search(r'btih:([a-zA-Z0-9]+)', magnet_link or '')
    if not match:
        raise GetInfoFromMagnet("Не удалось найти хэш магнет ссылки")
    raw_hash = match.group(1)

    if len(raw_hash) == 40 and re.fullmatch(r'[a-fA-F0-9]{40}', raw_hash):
        return raw_hash.lower()
    if len(raw_hash) == 32:
        try:
            return base64.b32decode(raw_hash.upper()).hex()
        except ValueError as e:
            raise GetInfoFromMagnet("Некорректный base32 хэш в магнет ссылке") from e
    raise GetInfoFromMagnet("Некорректный хэш в магнет ссылке")


def add_torrent_from_magnet(magnet, rename=None, path=None, tags_add=None):
    if tags_add is None:
        tags_add = []
    try:
        result = client.torrents_add(urls=magnet, rename=rename, save_path=path, tags=tags_add)
    except qbittorrentapi.exceptions.APIError as e:
        logger.exception("Ошибка API при добавлении торрента")
        return f"Ошибка при добавлении торрента: {describe_error(e)}"
    except Exception as e:
        logger.exception("Ошибка при добавлении торрента")
        return f"Ошибка при добавлении торрента: {e}"

    # qBittorrent возвращает "Fails.", если торрент не добавлен (например, уже есть в клиенте)
    if isinstance(result, str) and result.strip().lower().startswith('fail'):
        return "qBittorrent не добавил торрент (возможно, он уже есть в клиенте)."

    return "Торрент добавлен!"


def build_torrent_info(info_hash, magnet_link, files):
    """Собрать данные торрента в формате, который ожидает metadata_tools (имя и файлы)"""
    main_info_list = client.torrents_info(torrent_hashes=info_hash)
    if not main_info_list:
        raise GetInfoFromMagnet("Не удалось получить информацию о торренте")
    main_info = main_info_list[0]

    # Список файлов с нужной структурой
    files_list = [{
        "name": os.path.basename(f['name']),  # только имя файла
        "path": f['name'],                    # полный путь внутри торрента
        "size": f['size'],                    # размер в байтах
    } for f in files]

    return {
        "data": {
            "files": files_list,
            "name": main_info.get('name'),
        }
    }


# --- получение списка файлов ------------------------------------------------
# Торрент добавляется один раз с тегом ожидания. Когда qBittorrent получил список файлов,
# этот же торрент перемещается в нужную папку - без удаления и повторного добавления,
# поэтому метаданные не скачиваются второй раз.

def _has_wait_tag(info_hash) -> bool:
    info = client.torrents_info(torrent_hashes=info_hash)
    if not info:
        return False
    tags = [t.strip() for t in (info[0].get('tags') or '').split(',')]
    return WAIT_TAG in tags


def start_metadata_wait(magnet_link):
    """Добавить торрент в qBittorrent и начать ждать список файлов.
    Возвращает (info_hash, owned): owned=False, если торрент уже был в клиенте
    (добавлен не ботом) - такой торрент бот не удаляет и не меняет."""
    info_hash = get_info_hash(magnet_link)
    if client.torrents_info(torrent_hashes=info_hash):
        return info_hash, _has_wait_tag(info_hash)
    client.torrents_add(urls=magnet_link, tags=[WAIT_TAG])
    return info_hash, True


def try_get_files(info_hash):
    """Список файлов, если qBittorrent уже получил метаданные, иначе None"""
    try:
        files = client.torrents_files(info_hash)
    except qbittorrentapi.NotFound404Error:
        # torrents_add возвращает "Ok." раньше, чем торрент появится в клиенте,
        # поэтому первые запросы могут получить 404 - это значит "еще не готово"
        return None
    return files or None


def finish_metadata_wait(info_hash, rename=None, path=None, tags_add=None):
    """Превратить торрент из ожидания в обычную загрузку: папка, имя, теги.
    Торрент не пересоздается, чтобы не получать метаданные заново."""
    try:
        if path:
            client.torrents_set_location(location=path, torrent_hashes=info_hash)
        if rename:
            client.torrents_rename(torrent_hash=info_hash, new_torrent_name=rename)
        if tags_add:
            client.torrents_add_tags(tags=tags_add, torrent_hashes=info_hash)
        client.torrents_remove_tags(tags=[WAIT_TAG], torrent_hashes=info_hash)
    except Exception as e:
        logger.exception("Не удалось настроить торрент %s после ожидания", info_hash)
        return f"Ошибка при добавлении торрента: {describe_error(e)}"
    return "Торрент добавлен!"


def cancel_metadata_wait(info_hash):
    """Удалить временный торрент, если это торрент бота (с тегом ожидания)"""
    try:
        if _has_wait_tag(info_hash):
            client.torrents_delete(delete_files=True, torrent_hashes=info_hash)
    except Exception:
        logger.exception("Не удалось удалить временный торрент %s", info_hash)


def cleanup_stale_waits():
    """При старте бота удалить временные торренты, оставшиеся от прошлого запуска:
    ожидания хранятся в памяти и после перезапуска их уже некому завершить"""
    stale = client.torrents_info(tag=WAIT_TAG)
    if stale:
        client.torrents_delete(delete_files=True, torrent_hashes=[t['hash'] for t in stale])
    return len(stale)
