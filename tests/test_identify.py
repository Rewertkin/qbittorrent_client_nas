"""Поиск ID в TMDB и Кинопоиске без сети: HTTP-сеанс подменен"""
from unittest.mock import MagicMock

import pytest

import requests

from src.identify import FoundTitle, KinopoiskProvider, TmdbProvider, create_provider
from src.parsing import TorrentRequest
from tests.conftest import make_settings, tmdb_response


def tmdb(results=None, side_effect=None, token="t"):
    session = MagicMock()
    if side_effect:
        session.get.side_effect = side_effect
    else:
        session.get.return_value = tmdb_response(results or [])
    return TmdbProvider(token, session=session), session.get


WAY_BACK = TorrentRequest(title="Дорога, дорога домой", alternative_title="The Way Way Back", year=2013,
                          titles=["Дорога, дорога домой", "На заднем сиденье", "The Way Way Back"])
SUDBA = TorrentRequest(title="Судьба человека", year=1959, titles=["Судьба человека"])


def test_create_provider():
    assert isinstance(create_provider(make_settings(search_database="tmdb")), TmdbProvider)
    assert isinstance(create_provider(make_settings(search_database="kp")), KinopoiskProvider)


def test_suffixes():
    assert TmdbProvider("t").suffix(5) == "[tmdbid-5]"
    assert KinopoiskProvider("t").suffix(5) == "kp5"


# --- TMDB --------------------------------------------------------------------
def test_series_original_name(message_serials_gto):
    provider, get = tmdb([{"id": 1, "name": "Other", "original_name": "Other"},
                          {"id": 2, "name": "GTO", "original_name": "GTO: Great Teacher Onizuka"}])
    assert provider.find_id(message_serials_gto) == 2
    assert "search/tv" in get.call_args.args[0]
    assert get.call_args.kwargs["params"]["query"] == "GTO: Great Teacher Onizuka"


def test_query_passed_as_params():
    provider, get = tmdb([{"id": 5}])
    assert provider.find_id(TorrentRequest(title="Тест", alternative_title="Tom & Jerry", year=1990)) == 5
    first = get.call_args_list[0]
    assert "?" not in first.args[0]
    assert first.kwargs["params"]["query"] == "Tom & Jerry"


def test_tries_next_title_when_not_found():
    def fake_get(url, headers, params, timeout):
        if params["query"] == "На заднем сиденье":
            return tmdb_response([{"id": 7, "title": "На заднем сиденье", "original_title": "The Way Way Back"}])
        return tmdb_response([])
    provider, get = tmdb(side_effect=fake_get)
    md = TorrentRequest(title="Дорога, дорога домой", year=2013, titles=["Дорога, дорога домой", "На заднем сиденье"])
    assert provider.find_id(md) == 7
    assert get.call_count == 2


def test_queries_english_title_first():
    provider, get = tmdb([{"id": 9}])
    assert provider.find_id(WAY_BACK) == 9
    assert get.call_args_list[0].kwargs["params"]["query"] == "The Way Way Back"


def test_gives_up_after_all_titles():
    provider, get = tmdb([])
    assert provider.find_id(WAY_BACK) == 0
    assert get.call_count == 6  # 3 названия с годом и 3 без года


def test_russian_film_single_result():
    provider, get = tmdb([{"id": 25927, "title": "Судьба человека", "original_title": "Судьба человека"}])
    assert provider.find_id(SUDBA) == 25927
    assert get.call_args.kwargs["params"] == {"query": "Судьба человека", "year": 1959, "language": "ru-RU"}


def test_several_results_match_original_title():
    provider, _ = tmdb([{"id": 1, "title": "Судьба человека: фильм о фильме", "original_title": "x"},
                        {"id": 25927, "title": "Судьба человека", "original_title": "Судьба человека"}])
    assert provider.find_id(SUDBA) == 25927


def test_matches_yo_and_e():
    provider, _ = tmdb([{"id": 1, "title": "Елки", "original_title": "Елки"},
                        {"id": 2, "title": "Елки 2", "original_title": "Елки 2"}])
    assert provider.find_id(TorrentRequest(title="Ёлки", year=2010, titles=["Ёлки"])) == 1


def test_russian_title_match_for_foreign_film():
    provider, _ = tmdb([{"id": 1, "title": "Путь домой", "original_title": "The Way Home"},
                        {"id": 2, "title": "Дорога, дорога домой", "original_title": "The Way Way Back"}])
    md = TorrentRequest(title="Дорога, дорога домой", alternative_title="Way Back", year=2013,
                        titles=["Дорога, дорога домой", "Way Back"])
    assert provider.find_id(md) == 2


def test_single_result_with_other_title_not_trusted_if_better_match_exists():
    def fake_get(url, headers, params, timeout):
        if params["query"] == "На заднем сиденье" and "year" in params:
            return tmdb_response([{"id": 666, "title": "Совсем другой фильм", "original_title": "Other"}])
        if params["query"] == "Дорога, дорога домой" and "year" in params:
            return tmdb_response([{"id": 7, "title": "Дорога, дорога домой", "original_title": "The Way Way Back"}])
        return tmdb_response([])
    provider, _ = tmdb(side_effect=fake_get)
    assert provider.find_id(WAY_BACK) == 7


def test_year_off_by_one():
    def fake_get(url, headers, params, timeout):
        if "year" in params:
            return tmdb_response([])
        return tmdb_response([{"id": 1, "title": "Фильм", "original_title": "Film", "release_date": "2010-01-01"},
                              {"id": 2, "title": "Фильм", "original_title": "Film", "release_date": "2013-09-05"}])
    provider, _ = tmdb(side_effect=fake_get)
    assert provider.find_id(TorrentRequest(title="Фильм", alternative_title="Film", year=2014)) == 2


def test_punctuation_ignored():
    provider, _ = tmdb([{"id": 1, "title": "Другое", "original_title": "Other"},
                        {"id": 2, "title": "Путь", "original_title": "The Way, Way Back"}])
    assert provider.find_id(TorrentRequest(title="Дорога", alternative_title="The Way Way Back", year=2013)) == 2


def test_without_token_does_not_query():
    provider, get = tmdb([{"id": 1}], token=None)
    assert provider.find_id(WAY_BACK) == 0
    get.assert_not_called()


def test_401_stops_search():
    resp = MagicMock()
    resp.status_code = 401
    bad = MagicMock()
    bad.raise_for_status.side_effect = requests.exceptions.HTTPError(response=resp)
    provider, get = tmdb()
    get.return_value = bad
    assert provider.find_id(WAY_BACK) == 0
    assert get.call_count == 1


def test_no_year_no_query():
    provider, get = tmdb([{"id": 1}])
    assert provider.find_id(TorrentRequest(title="Фильм")) == 0
    get.assert_not_called()


# --- Кинопоиск ---------------------------------------------------------------
def kp_provider(docs):
    session = MagicMock()
    resp = MagicMock()
    resp.json.return_value = {"total": len(docs), "docs": docs}
    session.get.return_value = resp
    return KinopoiskProvider("t", session=session), session.get


def test_kinopoisk_no_year_returns_zero():
    provider, get = kp_provider([])
    assert provider.find_id(TorrentRequest(title="Фильм")) == 0
    get.assert_not_called()


def test_kinopoisk_matches_title():
    provider, _ = kp_provider([
        {"id": 1, "year": 2013, "isSeries": False, "name": "Другой фильм", "alternativeName": "Other"},
        {"id": 2, "year": 2013, "isSeries": False, "name": "Дорога, дорога домой", "alternativeName": "The Way, Way Back"},
    ])
    assert provider.find_id(WAY_BACK) == 2


def test_kinopoisk_filters_series_flag(message_serials_gto):
    provider, _ = kp_provider([{"id": 1, "year": 1999, "isSeries": False, "name": "x"},
                               {"id": 2, "year": 1999, "isSeries": True, "name": "y"}])
    assert provider.find_id(message_serials_gto) == 2



# --- год начала показа для папки сериала -------------------------------------
def test_tmdb_series_start_year(message_serials_gto):
    provider, _ = tmdb([{"id": 2, "name": "GTO", "original_name": "GTO: Great Teacher Onizuka",
                         "first_air_date": "1999-06-30"}])
    assert provider.find(message_serials_gto) == FoundTitle(2, 1999, "GTO", "tv")


def test_tmdb_movie_year():
    provider, _ = tmdb([{"id": 7, "title": "Судьба человека", "release_date": "1959-04-12"}])
    assert provider.find(SUDBA) == FoundTitle(7, 1959, "Судьба человека", "movie")


def test_kinopoisk_series_start_year():
    office = TorrentRequest(title="Офис", alternative_title="The Office", year=2006, season="3", season_number=3)
    provider, _ = kp_provider([{"id": 9, "year": 2006, "isSeries": True, "name": "Офис",
                                "releaseYears": [{"start": 2005, "end": 2013}]}])
    assert provider.find(office) == FoundTitle(9, 2005, "Офис", "tv")



# --- ручной ID ---------------------------------------------------------------
from src.identify import TitleReference  # noqa: E402


@pytest.mark.parametrize("text, expected", [
    ("1583756", TitleReference(1583756)),
    (" 1583756 ", TitleReference(1583756)),
    ("https://www.themoviedb.org/movie/1583756", TitleReference(1583756, "movie")),
    ("https://www.themoviedb.org/movie/1583756-nobody", TitleReference(1583756, "movie")),
    ("https://www.themoviedb.org/movie/1583756-nobody?language=ru-RU", TitleReference(1583756, "movie")),
    ("themoviedb.org/tv/82596-emily-in-paris", TitleReference(82596, "tv")),
    ("https://www.themoviedb.org/ru-RU/movie/1304434", TitleReference(1304434, "movie")),
    ("ну этот фильм", None),
    ("https://www.imdb.com/title/tt36733027/", None),
    ("", None),
])
def test_tmdb_parse_reference(text, expected):
    assert TmdbProvider("t").parse_reference(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("1234567", TitleReference(1234567)),
    ("https://www.kinopoisk.ru/film/1234567/", TitleReference(1234567, "movie")),
    ("https://www.kinopoisk.ru/series/464963/", TitleReference(464963, "tv")),
])
def test_kinopoisk_parse_reference(text, expected):
    assert KinopoiskProvider("t").parse_reference(text) == expected


def details_response(status, data=None):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = data or {}
    return resp


def test_tmdb_lookup_movie_by_link():
    provider, get = tmdb()
    get.return_value = details_response(200, {"id": 1304434, "title": "Маленькие демоны путешествуют на Запад",
                                              "release_date": "2025-08-02"})
    found = provider.lookup(TitleReference(1304434, "movie"), is_series=False)
    assert found == FoundTitle(1304434, 2025, "Маленькие демоны путешествуют на Запад", "movie")
    assert get.call_args.args[0] == "https://api.themoviedb.org/3/movie/1304434"
    assert provider.url(found) == "https://www.themoviedb.org/movie/1304434"


def test_tmdb_lookup_bare_id_tries_other_kind():
    """Только цифры: если в торренте серии, сначала сериал, при 404 - фильм"""
    provider, get = tmdb()
    get.side_effect = [details_response(404),
                       details_response(200, {"id": 5, "title": "Фильм", "release_date": "2020-01-01"})]
    found = provider.lookup(TitleReference(5), is_series=True)
    assert [c.args[0] for c in get.call_args_list] == ["https://api.themoviedb.org/3/tv/5",
                                                       "https://api.themoviedb.org/3/movie/5"]
    assert found.kind == "movie"


def test_tmdb_lookup_series_start_year():
    provider, get = tmdb()
    get.return_value = details_response(200, {"id": 82596, "name": "Эмили в Париже", "first_air_date": "2020-10-02"})
    found = provider.lookup(TitleReference(82596, "tv"), is_series=False)
    assert found == FoundTitle(82596, 2020, "Эмили в Париже", "tv")
    assert provider.url(found) == "https://www.themoviedb.org/tv/82596"


def test_tmdb_lookup_unknown_id():
    provider, get = tmdb()
    get.return_value = details_response(404)
    assert provider.lookup(TitleReference(999999999), is_series=False) is None


def test_found_has_title_for_link():
    provider, _ = tmdb([{"id": 1583756, "title": "Nobody", "original_title": "Nobody", "release_date": "2025-07-08"}])
    found = provider.find(TorrentRequest(title="Х", alternative_title="Nobody", year=2025))
    assert provider.url(found) == "https://www.themoviedb.org/movie/1583756"
    assert found.title == "Nobody"
