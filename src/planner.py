"""Куда и под каким именем скачивать торрент. Только правила, без обращений к сети.

Найден ID (фильм или сериал) - торрент сразу скачивается в папку для Jellyfin:
  Movies/Название (год) [tmdbid-N]/...
  Serials/Название (год начала) [tmdbid-N]/Season 03/...   (если в раздаче ровно один сезон)
  Serials/Название (год начала) [tmdbid-N]/...              (несколько сезонов или номер неизвестен)
Если у торрента есть корневая папка, бот переименовывает ее (qBittorrent renameFolder),
иначе создает нужную папку через путь сохранения. Скрипт пост-обработки не нужен.

ID не найден или в торренте нет видео - торрент кладется в DEFAULT_PATH со своей
структурой, как без бота.
"""
import re
from dataclasses import dataclass
from typing import Optional

from .identify import FoundTitle
from .parsing import TorrentRequest
from .torrent.metadata import TorrentMetadata

FORBIDDEN_CHARACTERS_REGEX = re.compile(r'[<>:"/\\|?*\x00-\x1F]')
COLON_REGEX = re.compile(r'\s*:\s*')


def sanitize_name(name: str) -> str:
    """Имя папки без запрещенных символов. Двоеточие заменяется на ' - ',
    точки и пробелы по краям убираются (они плохо работают в Windows и по SMB)."""
    name = COLON_REGEX.sub(' - ', name)
    return FORBIDDEN_CHARACTERS_REGEX.sub('_', name).strip(". ")


@dataclass(frozen=True)
class DownloadPlan:
    name: str                          # имя торрента в списке qBittorrent
    path: Optional[str]                # путь сохранения; None - не менять (папка qBittorrent по умолчанию)
    rename_root_to: Optional[str] = None  # новое имя корневой папки торрента
    root_folder: Optional[str] = None     # текущее имя корневой папки торрента

    @property
    def location(self) -> str:
        """Где окажутся файлы - для сообщения пользователю"""
        base = self.path or 'папка qBittorrent по умолчанию'
        folder = self.rename_root_to or self.root_folder
        return f'{base}/{folder}' if folder else base


def torrent_name(request: TorrentRequest, metadata: TorrentMetadata, id_suffix: Optional[str] = None,
                 year: Optional[int] = None) -> str:
    """'Название (год) <ID>', если название и год известны, иначе имя торрента"""
    name = metadata.name or 'Без названия'
    year = year or request.year
    if request.title and year:
        name = f'{request.title} ({year})'
    if id_suffix:
        name = f'{name} {id_suffix}'
    return sanitize_name(name)


def _join(*parts: Optional[str]) -> Optional[str]:
    parts = [p.rstrip('/') for p in parts if p]
    return '/'.join(parts) if parts else None


def plan_download(request: TorrentRequest, metadata: TorrentMetadata, found: Optional[FoundTitle],
                  id_suffix: Optional[str], default_path: Optional[str], movies_path: Optional[str],
                  serials_path: Optional[str]) -> DownloadPlan:
    """Незаданные папки: фильмы и сериалы - в default_path, default_path - папка qBittorrent по умолчанию"""
    if not (found and id_suffix and metadata.has_video):
        # ID нет или это не видео: как без бота - в DEFAULT_PATH со структурой торрента
        return DownloadPlan(name=torrent_name(request, metadata), path=default_path,
                            root_folder=metadata.root_folder)

    if request.is_series:
        # папка сериала - по году начала показа, чтобы все сезоны попали в одну папку
        show_name = torrent_name(request, metadata, id_suffix, year=found.year)
        season_dir = f'Season {request.season_number:02d}' if request.season_number else None
        target_parent = _join(serials_path or default_path, show_name if season_dir else None)
        target_name = season_dir or show_name
        display_name = f'{show_name} {season_dir}' if season_dir else show_name
    else:
        target_name = torrent_name(request, metadata, id_suffix)
        target_parent = _join(movies_path or default_path)
        display_name = target_name

    if metadata.has_root_folder:
        # корневая папка торрента переименовывается в нужное имя
        rename = target_name if target_name != metadata.root_folder else None
        return DownloadPlan(name=display_name, path=target_parent, rename_root_to=rename,
                            root_folder=metadata.root_folder)

    # корневой папки нет (один файл или несколько файлов в корне) - создаем папку путем сохранения
    return DownloadPlan(name=display_name, path=_join(target_parent, target_name))
