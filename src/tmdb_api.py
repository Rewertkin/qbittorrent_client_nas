'''Модуль для работы с TMDB API'''
import logging
from typing import List, Optional

import requests

from .config_data import env_keys
from .message_tools import Message_data, has_cyrillic, normalize_title

logger = logging.getLogger(__name__)

SEARCH_MOVIE_URL = "https://api.themoviedb.org/3/search/movie"
SEARCH_TV_URL = "https://api.themoviedb.org/3/search/tv"

# один HTTP-сеанс на все запросы: соединение с TMDB не открывается заново на каждый запрос
session = requests.Session()


class TmdbNotFound(Exception):
    """Фильм или сериал не найден в TMDB"""
    pass


def is_configured() -> bool:
    """Задан ли токен TMDB"""
    return bool(env_keys.TMDB_API)


def search_query_order(message_data: Message_data):
    """Порядок названий для поиска: сначала альтернативное (обычно английское),
    потом остальные латинские, потом русские. Без повторов."""
    ordered = [message_data.alternative_title]
    ordered += [t for t in message_data.titles if not has_cyrillic(t)]
    ordered += [t for t in message_data.titles if has_cyrillic(t)]
    ordered.append(message_data.title)
    result = []
    for t in ordered:
        if t and t not in result:
            result.append(t)
    return result


def search_movies_tmdb(message_data: Message_data, title: str, year: Optional[int] = None) -> List[dict]:
    '''Поиск в TMDB по одному названию. year=None - без фильтра по году'''
    if not title:
        raise TmdbNotFound("В сообщении нет названия")

    url = SEARCH_MOVIE_URL if message_data.season is None else SEARCH_TV_URL
    # language=ru-RU: поле title/name приходит на русском, original_title - на языке оригинала,
    # так русские названия из сообщения можно сравнить и с зарубежными, и с русскими фильмами
    params = {"query": title, "language": "ru-RU"}
    if year is not None:
        # year у сериалов ищет и по датам выхода эпизодов, что подходит для 2+ сезонов
        params["year"] = year

    headers = {
        "accept": "application/json",
        "Authorization": f"Bearer {env_keys.TMDB_API}",
    }

    logger.info("TMDB запрос: %s %s", url, params)

    # requests сам экранирует параметры (символы &, #, ? в названии)
    response = session.get(url, headers=headers, params=params, timeout=10)
    response.raise_for_status()
    data = response.json()

    if data.get('total_results', 0) == 0:
        raise TmdbNotFound(f"Ничего не найдено: {title} ({year or 'любой год'})")

    return data['results']


def _title_keys(message_data: Message_data):
    # у фильмов поля title/original_title, у сериалов name/original_name
    return ('title', 'original_title') if message_data.season is None else ('name', 'original_name')


def _result_year(result: dict, message_data: Message_data) -> Optional[int]:
    date = result.get('release_date') if message_data.season is None else result.get('first_air_date')
    try:
        return int(date[:4])
    except (TypeError, ValueError):
        return None


def year_fits(result: dict, message_data: Message_data) -> bool:
    """Для поиска без года: фильм - год отличается не больше чем на 1,
    сериал - вышел не позже года из сообщения (у 2+ сезона год сезона позже начала сериала)"""
    result_year = _result_year(result, message_data)
    if result_year is None:
        return False
    if message_data.season is None:
        return abs(result_year - message_data.year) <= 1
    return result_year <= message_data.year + 1


def find_confirmed_id(results: List[dict], message_data: Message_data) -> int:
    """id результата, название которого совпало с одним из названий из сообщения.
    Если совпало несколько - предпочитаем точный год, иначе 0 (неоднозначно)."""
    titles = {normalize_title(t) for t in message_data.titles + [message_data.title, message_data.alternative_title] if t}
    keys = _title_keys(message_data)
    matched = [r for r in results if any(normalize_title(r.get(k)) in titles for k in keys)]

    ids = {r['id'] for r in matched}
    if len(ids) == 1:
        return matched[0]['id']
    if len(ids) > 1:
        exact = {r['id'] for r in matched if _result_year(r, message_data) == message_data.year}
        if len(exact) == 1:
            return exact.pop()
    return 0


def get_id_tmdb(message_data: Message_data):
    '''Получить id tmdb, перебирая все названия из сообщения.

    1. Поиск с годом из сообщения: принимается только результат с совпавшим названием.
    2. Если не нашли - поиск без года, с допуском по году (год выхода в РФ бывает другим).
    3. Если ничего не подтвердилось - единственный результат первого успешного поиска с годом.
    '''
    if not is_configured():
        logger.error("Не задан TMDB_API - поиск в TMDB невозможен")
        return 0
    if message_data.year is None:
        return 0

    queries = search_query_order(message_data)
    fallback_id = 0

    try:
        for title in queries:
            try:
                results = search_movies_tmdb(message_data, title, year=message_data.year)
            except TmdbNotFound as e:
                logger.info(str(e))
                continue
            found = find_confirmed_id(results, message_data)
            if found:
                return found
            if not fallback_id and len(results) == 1:
                fallback_id = results[0]['id']

        for title in queries:
            try:
                results = search_movies_tmdb(message_data, title, year=None)
            except TmdbNotFound as e:
                logger.info(str(e))
                continue
            found = find_confirmed_id([r for r in results if year_fits(r, message_data)], message_data)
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
