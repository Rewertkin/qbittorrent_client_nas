"""Поиск ID в Кинопоиске (api.kinopoisk.dev)"""
import logging
from typing import List, Optional

import requests

from ..parsing import TorrentRequest, has_cyrillic, normalize_title
from .base import unique

logger = logging.getLogger(__name__)

SEARCH_URL = "https://api.kinopoisk.dev/v1.4/movie/search"


def pick_kinopoisk_id(docs: List[dict], request: TorrentRequest) -> int:
    """Выбрать id из результатов поиска Кинопоиска"""
    # уменьшим шорт лист по году и признаку многосерийности
    candidates = [d for d in docs if d.get('year') == int(request.year) and d.get('isSeries') == request.is_series]
    if len(candidates) == 1:
        return candidates[0]['id']

    titles = {normalize_title(t) for t in request.titles + [request.title, request.alternative_title] if t}
    # сначала по альтернативному (оригинальному) названию, потом по локализованному
    for key in ('alternativeName', 'enName', 'name'):
        matched = [d for d in candidates if normalize_title(d.get(key)) in titles]
        if len(matched) == 1:
            return matched[0]['id']
    return 0


class KinopoiskProvider:
    name = "Кинопоиск"
    token_env = "KINOPOISK_API"

    def __init__(self, token: Optional[str], session: Optional[requests.Session] = None):
        self._token = token
        self._session = session or requests.Session()

    def is_configured(self) -> bool:
        return bool(self._token)

    def suffix(self, film_id: int) -> str:
        return f'kp{film_id}'

    def search(self, title: str) -> List[dict]:
        params = {"page": 1, "limit": 10, "query": title}
        headers = {"accept": "application/json", "X-API-KEY": self._token}
        logger.info("Кинопоиск запрос: %s %s", SEARCH_URL, params)
        response = self._session.get(SEARCH_URL, headers=headers, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        return data.get('docs', []) if data.get('total', 0) else []

    def find_id(self, request: TorrentRequest) -> int:
        '''ID Кинопоиска, перебирая названия: сначала русские, потом остальные'''
        if not self.is_configured():
            logger.error("Не задан KINOPOISK_API - поиск в Кинопоиске невозможен")
            return 0
        if request.year is None:
            return 0

        queries = unique([request.title] + [t for t in request.titles if has_cyrillic(t)]
                         + [request.alternative_title] + request.titles)
        for title in queries:
            try:
                docs = self.search(title)
            except requests.exceptions.RequestException:
                logger.exception("Ошибка запроса к Кинопоиску")
                return 0
            if docs:
                found = pick_kinopoisk_id(docs, request)
                if found:
                    return found
        return 0
