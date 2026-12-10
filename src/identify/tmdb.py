"""Поиск ID в TMDB"""
import logging
from typing import List, Optional

import requests

from ..parsing import TorrentRequest, has_cyrillic, normalize_title
from .base import FoundTitle, unique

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


def find_confirmed(results: List[dict], request: TorrentRequest) -> Optional[dict]:
    """Результат, название которого совпало с одним из названий из сообщения.
    Если совпало несколько - предпочитаем точный год, иначе None (неоднозначно)."""
    titles = {normalize_title(t) for t in request.titles + [request.title, request.alternative_title] if t}
    keys = _title_keys(request)
    matched = [r for r in results if any(normalize_title(r.get(k)) in titles for k in keys)]

    by_id = {r['id']: r for r in matched}
    if len(by_id) == 1:
        return matched[0]
    if len(by_id) > 1:
        exact = {r['id']: r for r in matched if _result_year(r, request) == request.year}
        if len(exact) == 1:
            return next(iter(exact.values()))
    return None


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
        found = self.find(request)
        return found.id if found else 0

    def _found(self, result: dict, request: TorrentRequest) -> FoundTitle:
        return FoundTitle(id=result['id'], year=_result_year(result, request))

    def find(self, request: TorrentRequest) -> Optional[FoundTitle]:
        '''Поиск в TMDB, перебирая все названия из сообщения.

        1. Поиск с годом из сообщения: принимается только результат с совпавшим названием.
        2. Если не нашли - поиск без года, с допуском по году (год выхода в РФ бывает другим).
        3. Если ничего не подтвердилось - единственный результат первого успешного поиска с годом.
        '''
        if not self.is_configured():
            logger.error("Не задан TMDB_API - поиск в TMDB невозможен")
            return None
        if request.year is None:
            return None

        queries = search_query_order(request)
        fallback = None
        try:
            for title in queries:
                try:
                    results = self.search(request, title, year=request.year)
                except TmdbNotFound as e:
                    logger.info(str(e))
                    continue
                found = find_confirmed(results, request)
                if found:
                    return self._found(found, request)
                if fallback is None and len(results) == 1:
                    fallback = results[0]

            for title in queries:
                try:
                    results = self.search(request, title, year=None)
                except TmdbNotFound as e:
                    logger.info(str(e))
                    continue
                found = find_confirmed([r for r in results if year_fits(r, request)], request)
                if found:
                    return self._found(found, request)
        except requests.exceptions.HTTPError as e:
            if e.response is not None and e.response.status_code == 401:
                logger.error("TMDB отклонил токен (401) - проверь TMDB_API")
            else:
                logger.exception("Ошибка запроса к TMDB")
            return None
        except requests.exceptions.RequestException:
            logger.exception("Ошибка запроса к TMDB")
            return None

        if fallback is not None:
            logger.info("Название в TMDB не совпало, взят единственный результат поиска: %s", fallback['id'])
            return self._found(fallback, request)
        return None
