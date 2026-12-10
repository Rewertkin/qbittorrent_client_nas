"""Куда и под каким именем скачивать торрент. Только правила, без обращений к сети.

Структура под Jellyfin: каждый фильм в своей папке "Название (год) <ID>".
- Если в торренте нет папки верхнего уровня, бот сам создает такую папку.
- Если папка есть, ее нельзя переименовать до скачивания: торрент помечается тегом
  с ID, и папку переименовывает скрипт пост-обработки qBittorrent.
"""
import re
from dataclasses import dataclass, field
from typing import List, Optional

from .parsing import TorrentRequest
from .torrent.metadata import TorrentMetadata

FORBIDDEN_CHARACTERS_REGEX = re.compile(r'[<>:"/\\|?*\x00-\x1F]')


def sanitize_name(name: str) -> str:
    """Убрать из имени папки запрещенные символы, точки и пробелы по краям
    (они плохо работают в Windows и по SMB)"""
    return FORBIDDEN_CHARACTERS_REGEX.sub('_', name).strip(". ")


@dataclass(frozen=True)
class DownloadPlan:
    name: str                    # имя торрента в клиенте
    path: Optional[str]          # папка для скачивания; None - папка qBittorrent по умолчанию
    tags: List[str] = field(default_factory=list)


def torrent_name(request: TorrentRequest, metadata: TorrentMetadata, id_suffix: Optional[str] = None) -> str:
    """'Название (год) <ID>', если название и год известны, иначе имя торрента"""
    name = metadata.name or 'Без названия'
    if request.title and request.year:
        name = f'{request.title} ({request.year})'
    if id_suffix:
        name = f'{name} {id_suffix}'
    return sanitize_name(name)


def plan_download(request: TorrentRequest, metadata: TorrentMetadata, id_suffix: Optional[str],
                  default_path: Optional[str], movies_path: Optional[str],
                  serials_path: Optional[str]) -> DownloadPlan:
    """Незаданные папки: фильмы и сериалы - в default_path, default_path - в папку qBittorrent по умолчанию"""
    name = torrent_name(request, metadata, id_suffix)

    # без ID - в папку по умолчанию, с ID - в фильмы или сериалы
    if id_suffix:
        base_path = (serials_path if request.is_series else movies_path) or default_path
    else:
        base_path = default_path

    if not metadata.has_root_folder:
        # папки верхнего уровня нет - создаем свою с нужным именем
        # (без базовой папки qBittorrent положит ее в свою папку по умолчанию)
        return DownloadPlan(name=name, path=f'{base_path}/{name}' if base_path else None)

    # папка есть - ее переименует скрипт пост-обработки по тегу с ID
    return DownloadPlan(name=name, path=base_path, tags=[id_suffix] if id_suffix else [])
