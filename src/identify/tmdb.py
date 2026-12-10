"""Поиск ID в TMDB"""
import logging
from typing import List, Optional

import requests

from ..parsing import TorrentRequest, has_cyrillic, normalize_title
from .base import unique

logger = logging.getLogger(__name__)

SEARCH_MOVIE_URL = "https://api.themoviedb.org/3/search/movie"
SEARCH_TV_URL = "https://api.themoviedb.org/3/search/tv"


class TmdbNotFound(Exception):
    """Фильм или сериал не найден в TMDB"""


def search_query_order(request: TorrentRequest) -> List[str]:
    """Порядок названий для поиска: сначала альтернативное (обычно английское),
    потом остальные латинские, потом русские"""
    return unique([request.alternative_title]
                  + [t for t in request.titles if not has_cyrillic(t)]
                  + [t for t in request.titles if has_cyrillic(t)]
                  + [request.title])


def _title_keys(request: TorrentRequest):
    # у фильмов поля title/original_title, у сериалов name/original_name
    return ('name', 'original_name') if request.is_series else ('title', 'original_title')


def _result_year(result: dict, request: TorrentRequest) -> Optional[int]:
    date = result.get('first_air_date') if request.is_series else result.get('release_date')
    try:
        return int(date[:4])
    except (TypeError, ValueError):
        return None


def year_fits(result: dict, request: TorrentRequest) -> bool:
    """Для поиска без года: фильм - год отличается не больше чем на 1,
    сериал - вышел не позже года из сообщения (у 2+ сезона год сезона позже начала сериала)"""
    result_year = _result_year(result, request)
    if result_year is None:
        return False
    if request.is_series:
        return result_year <= request.year + 1
    return abs(result_year - request.year) <= 1


def find_confirmed_id(results: List[dict], request: TorrentRequest) -> int:
    """id результата, название которого совпало с одним из названий из сообщения.
    Если совпало несколько - предпочитаем точный год, иначе 0 (неоднозначно)."""
    titles = {normalize_title(t) for t in request.titles + [request.title, request.alternative_title] if t}
    keys = _title_keys(request)
    matched = [r for r in results if any(normalize_title(r.get(k)) in titles for k in keys)]

    ids = {r['id'] for r in matched}
    if len(ids) == 1:
        return matched[0]['id']
    if len(ids) > 1:
        exact = {r['id'] for r in matched if _result_year(r, request) == request.year}
        if len(exact) == 1:
            return exact.pop()
    return 0


class TmdbProvider:
    name = "TMDB"
    token_env = "TMDB_API"

    def __init__(self, token: Optional[str], session: Optional[requests.Session] = None):
        self._token = token
        # один HTTP-сеанс на все запросы: соединение не открывается заново на каждый запрос
        self._session = session or requests.Session()

    def is_configured(self) -> bool:
        return bool(self._token)

    def suffix(self, film_id: int) -> str:
        return f'[tmdbid-{film_id}]'

    def search(self, request: TorrentRequest, title: str, year: Optional[int] = None) -> List[dict]:
        '''Поиск по одному названию. year=None - без фильтра по году'''
        if not title:
            raise TmdbNotFound("В сообщении нет названия")

        url = SEARCH_TV_URL if request.is_series else SEARCH_MOVIE_URL
        # language=ru-RU: title/name приходит на русском, original_title - на языке оригинала,
        # так русские названия из сообщения можно сравнить и с зарубежными, и с русскими фильмами
        params = {"query": title, "language": "ru-RU"}
        if year is not None:
            # year у сериалов ищет и по датам выхода эпизодов, что подходит для 2+ сезонов
            params["year"] = year
        headers = {"accept": "application/json", "Authorization": f"Bearer {self._token}"}

        logger.info("TMDB запрос: %s %s", url, params)
        # requests сам экранирует параметры (символы &, #, ? в названии)
        response = self._session.get(url, headers=headers, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()

        if data.get('total_results', 0) == 0:
            raise TmdbNotFound(f"Ничего не найдено: {title} ({year or 'любой год'})")
        return data['results']

    def find_id(self, request: TorrentRequest) -> int:
        '''ID в TMDB, перебирая все названия из сообщения.

        1. Поиск с годом из сообщения: принимается только результат с совпавшим названием.
        2. Если не нашли - поиск без года, с допуском по году (год выхода в РФ бывает другим).
        3. Если ничего не подтвердилось - единственный результат первого успешного поиска с годом.
        '''
        if not self.is_configured():
            logger.error("Не задан TMDB_API - поиск в TMDB невозможен")
            return 0
        if request.year is None:
            return 0

        queries = search_query_order(request)
        fallback_id = 0
        try:
            for title in queries:
                try:
                    results = self.search(request, title, year=request.year)
                except TmdbNotFound as e:
                    logger.info(str(e))
                    continue
                found = find_confirmed_id(results, request)
                if found:
                    return found
                if not fallback_id and len(results) == 1:
                    fallback_id = results[0]['id']

            for title in queries:
                try:
                    results = self.search(request, title, year=None)
                except TmdbNotFound as e:
                    logger.info(str(e))
                    continue
                found = find_confirmed_id([r for r in results if year_fits(r, request)], request)
                if found:
                    return found
        except requests.exceptions.HTTPError as e:
            if e.response is not None and e.response.status_code == 401:
                logger.error("TMDB отклонил токен (401) - проверь TMDB_API")
            else:
                logger.exception("Ошибка запроса к TMDB")
            return 0
        except requests.exceptions.RequestException:
            logger.exception("Ошибка запроса к TMDB")
            return 0

        if fallback_id:
            logger.info("Название в TMDB не совпало, взят единственный результат поиска: %s", fallback_id)
        return fallback_id
