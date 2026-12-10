import base64
import logging
import os
import re
import time

import qbittorrentapi

from .config_data import env_keys, config

logger = logging.getLogger(__name__)


class GetInfoFromMagnet(Exception):
    """Исключение при получении данных о торренте по магнет ссылке"""
    pass


class MetadataTimeout(GetInfoFromMagnet):
    """qBittorrent не успел получить список файлов (мало сидов)"""
    pass


# Тег временных торрентов, которые бот держит в qBittorrent, пока ждет список файлов.
# Бот удаляет и меняет только торренты с этим тегом.
WAIT_TAG = "bot-waiting-metadata"


QBITTORRENT_HOST = config.addr
QBITTORRENT_PORT = config.port
QBITTORRENT_USERNAME = env_keys.QB_USER
QBITTORRENT_PASSWORD = env_keys.QB_PASSWORD

# Клиент не подключается к qBittorrent при создании, только при первом запросе
client = qbittorrentapi.Client(
    host=QBITTORRENT_HOST,
    port=QBITTORRENT_PORT,
    username=QBITTORRENT_USERNAME,
    password=QBITTORRENT_PASSWORD,
)

METADATA_MAX_RETRIES = 30  # ждем до 60 секунд (30 * 2)
METADATA_RETRY_DELAY = 2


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


def _wait_files(info_hash):
    """Ждем, пока qBittorrent получит метаданные и список файлов"""
    for _ in range(METADATA_MAX_RETRIES):
        try:
            files = client.torrents_files(info_hash)
        except qbittorrentapi.NotFound404Error:
            # torrents_add возвращает "Ok." раньше, чем торрент появится в клиенте,
            # поэтому первые запросы могут получить 404 - просто ждем дальше
            files = None
        if files:
            return files
        time.sleep(METADATA_RETRY_DELAY)
    raise MetadataTimeout("Не удалось получить информацию о файлах")


def build_torrent_info(info_hash, magnet_link, files):
    """Собрать данные торрента в формате, который ожидает metadata_tools"""
    main_info_list = client.torrents_info(torrent_hashes=info_hash)
    if not main_info_list:
        raise GetInfoFromMagnet("Не удалось получить информацию о торренте")
    main_info = main_info_list[0]

    # Список трекеров (announce)
    trackers = client.torrents_trackers(info_hash)
    announce_list = [t['url'] for t in trackers if t['url'].startswith('http')]

    # Список файлов с нужной структурой
    files_list = [{
        "name": os.path.basename(f['name']),  # только имя файла
        "path": f['name'],                    # полный путь внутри торрента
        "size": f['size'],                    # размер в байтах
    } for f in files]

    return {
        "data": {
            "announce": announce_list,
            "files": files_list,
            "infoHash": info_hash,
            "magnetURI": magnet_link,
            "name": main_info.get('name'),
            "peers": main_info.get('num_incomplete', 0),
            "seeds": main_info.get('num_seeds', 0),
        }
    }


def get_info_from_magnet_by_qb(magnet_link):
    info_hash = get_info_hash(magnet_link)

    # Если торрент уже есть в клиенте, используем его и ни в коем случае не удаляем
    already_exists = bool(client.torrents_info(torrent_hashes=info_hash))
    added_by_us = False

    try:
        if not already_exists:
            client.torrents_add(urls=magnet_link)
            added_by_us = True

        files = _wait_files(info_hash)
        return build_torrent_info(info_hash, magnet_link, files)

    finally:
        # Удаляем только тот торрент, который сами добавили для получения метаданных
        if added_by_us:
            try:
                client.torrents_delete(delete_files=True, torrent_hashes=info_hash)
            except Exception:
                logger.exception("Не удалось удалить временный торрент %s", info_hash)


# --- долгое ожидание списка файлов (кнопка "Подождать еще") ------------------

def _has_wait_tag(info_hash) -> bool:
    info = client.torrents_info(torrent_hashes=info_hash)
    if not info:
        return False
    tags = [t.strip() for t in (info[0].get('tags') or '').split(',')]
    return WAIT_TAG in tags


def start_metadata_wait(magnet_link):
    """Вернуть торрент в qBittorrent для долгого ожидания списка файлов.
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
        return None
    return files or None


def finish_metadata_wait(info_hash, rename=None, path=None, tags_add=None):
    """Превратить временный торрент в обычную загрузку: папка, имя, теги.
    Торрент не пересоздается, чтобы не получать метаданные у редких сидов заново."""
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
