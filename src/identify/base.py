"""Общий интерфейс поставщиков ID фильмов и сериалов"""
from dataclasses import dataclass
from typing import Optional, Protocol

from ..parsing import TorrentRequest


KIND_MOVIE = 'movie'
KIND_TV = 'tv'


@dataclass(frozen=True)
class FoundTitle:
    id: int
    year: Optional[int] = None    # год выхода фильма / начала показа сериала по данным поставщика
    title: Optional[str] = None   # название у поставщика (для сообщения пользователю)
    kind: Optional[str] = None    # KIND_MOVIE или KIND_TV


@dataclass(frozen=True)
class TitleReference:
    """ID, который пользователь прислал вручную: число или ссылка"""
    id: int
    kind: Optional[str] = None    # из ссылки (/movie/ или /tv/); None - не указан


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

    def url(self, found: FoundTitle) -> str:
        """Ссылка на страницу фильма/сериала"""

    def parse_reference(self, text: str) -> Optional[TitleReference]:
        """ID из текста пользователя: число или ссылка на страницу. None - не распознано"""

    def lookup(self, reference: TitleReference, is_series: bool) -> Optional[FoundTitle]:
        """Фильм/сериал по ID; None - такого ID нет"""


def unique(items):
    """Без повторов и пустых значений, порядок сохраняется"""
    result = []
    for item in items:
        if item and item not in result:
            result.append(item)
    return result
