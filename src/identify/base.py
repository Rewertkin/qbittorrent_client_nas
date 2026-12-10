"""Общий интерфейс поставщиков ID фильмов и сериалов"""
from typing import Protocol

from ..parsing import TorrentRequest


class IdProvider(Protocol):
    name: str          # для логов: "TMDB", "Кинопоиск"
    token_env: str     # переменная окружения с токеном

    def is_configured(self) -> bool:
        """Задан ли токен"""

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
