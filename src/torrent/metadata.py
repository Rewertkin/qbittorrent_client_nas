"""Метаданные торрента: имя и список файлов"""
import os
import re
from dataclasses import dataclass, field
from typing import List, Optional

EPISODE_REGEX = re.compile(r'\bS(\d{1,2})E\d{1,3}', re.IGNORECASE)

VIDEO_EXTENSIONS = {
    ".avi", ".mkv", ".mp4", ".mov", ".wmv", ".flv", ".webm", ".mpg", ".mpeg", ".ts", ".m2ts",
}


@dataclass(frozen=True)
class TorrentFile:
    path: str   # путь внутри торрента
    size: int = 0

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


@dataclass(frozen=True)
class TorrentMetadata:
    name: str
    files: List[TorrentFile] = field(default_factory=list)

    @property
    def has_root_folder(self) -> bool:
        """Все файлы лежат в папке верхнего уровня. Если хоть один файл вне папки - нет."""
        return bool(self.files) and all('/' in f.path for f in self.files)

    @property
    def root_folder(self) -> Optional[str]:
        """Имя папки верхнего уровня торрента, если все файлы лежат в ней"""
        return self.files[0].path.split('/', 1)[0] if self.has_root_folder else None

    @property
    def has_video(self) -> bool:
        """Есть видеофайлы - значит это фильм или сериал, для него ищется ID"""
        return any(os.path.splitext(f.name)[1].lower() in VIDEO_EXTENSIONS for f in self.files)

    @property
    def season_number(self) -> Optional[int]:
        """Номер сезона по именам файлов (S04E01, s04e02...), если все серии из одного сезона"""
        seasons = {int(m.group(1)) for f in self.files for m in [EPISODE_REGEX.search(f.name)] if m}
        return seasons.pop() if len(seasons) == 1 else None

    @property
    def looks_like_series(self) -> bool:
        return any(EPISODE_REGEX.search(f.name) for f in self.files)

    @classmethod
    def from_qb(cls, name: str, qb_files: list) -> 'TorrentMetadata':
        """Из ответа qBittorrent: torrents_files отдает путь в поле 'name'"""
        return cls(name=name or '', files=[TorrentFile(path=f['name'], size=f.get('size', 0)) for f in qb_files])
