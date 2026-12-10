"""Общий интерфейс поставщиков ID фильмов и сериалов"""
from dataclasses import dataclass
from typing import Optional, Protocol

from ..parsing import TorrentRequest


@dataclass(frozen=True)
class FoundTitle:
    id: int
    year: Optional[int] = None   # год выхода фильма / начала показа сериала по данным поставщика


class IdProvider(Protocol):
    name: str          # для логов: "TMDB", "Кинопоиск"
    token_env: str     # переменная окружения с токеном

    def is_configured(self) -> bool:
        """Задан ли токен"""

    def find(self, request: TorrentRequest) -> Optional[FoundTitle]:
        """Найденный фильм/сериал или None"""

    def find_id(self, request: TorrentRequest) -> int:
        """ID фильма/сериала или 0, если не найден"""

    def suffix(self, film_id: int) -> str:
        """Суффикс к имени папки, по которому Jellyfin определит фильм"""


def unique(items):
    """Без повторов и пустых значений, порядок сохраняется"""
    result = []
    for item in items:
        if item and item not in result:
            result.append(item)
    return result
