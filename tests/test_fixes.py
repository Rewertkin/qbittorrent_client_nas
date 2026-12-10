"""Тесты без сети: qBittorrent и внешние API замоканы."""
from unittest.mock import MagicMock, patch

import pytest

import src.qbittorrent_client as qb
import src.tmdb_api as tmdb
import src.kinopoisk_api as kp
from src.message_tools import Message_data
from src.metadata_tools import Metadata, MetadataError, get_name_torrent

HEX_HASH = "1f6b39581bd5c4b89cc8bdc1543ee255382431b2"


# --- info hash ---------------------------------------------------------------
def test_get_info_hash_hex():
    assert qb.get_info_hash(f"magnet:?xt=urn:btih:{HEX_HASH.upper()}&dn=x") == HEX_HASH


def test_get_info_hash_base32():
    import base64
    b32 = base64.b32encode(bytes.fromhex(HEX_HASH)).decode()
    assert qb.get_info_hash(f"magnet:?xt=urn:btih:{b32}") == HEX_HASH


def test_get_info_hash_invalid():
    with pytest.raises(qb.GetInfoFromMagnet):
        qb.get_info_hash("magnet:?xt=urn:AAAA")


# --- получение метаданных через qBittorrent ----------------------------------
def make_client(existing):
    client = MagicMock()
    client.torrents_info.return_value = [{"name": "Film"}] if existing else []
    client.torrents_files.return_value = [{"name": "Film/film.mkv", "size": 1}]
    if not existing:
        # после добавления торрент появляется в клиенте
        client.torrents_info.side_effect = [[], [{"name": "Film"}]]
    return client


def test_qb_metadata_does_not_delete_existing_torrent():
    client = make_client(existing=True)
    with patch.object(qb, "client", client):
        data = qb.get_info_from_magnet_by_qb(f"magnet:?xt=urn:btih:{HEX_HASH}")
    assert data["data"]["name"] == "Film"
    client.torrents_add.assert_not_called()
    client.torrents_delete.assert_not_called()


def test_qb_metadata_deletes_own_temp_torrent():
    client = make_client(existing=False)
    with patch.object(qb, "client", client):
        qb.get_info_from_magnet_by_qb(f"magnet:?xt=urn:btih:{HEX_HASH}")
    client.torrents_add.assert_called_once()
    client.torrents_delete.assert_called_once_with(delete_files=True, torrent_hashes=HEX_HASH)


def test_qb_metadata_timeout_raises_clear_error():
    client = make_client(existing=False)
    client.torrents_files.return_value = []
    with patch.object(qb, "client", client), patch.object(qb, "METADATA_RETRY_DELAY", 0):
        with pytest.raises(qb.GetInfoFromMagnet):
            qb.get_info_from_magnet_by_qb(f"magnet:?xt=urn:btih:{HEX_HASH}")
    client.torrents_delete.assert_called_once()


def test_add_torrent_reports_fails():
    client = MagicMock()
    client.torrents_add.return_value = "Fails."
    with patch.object(qb, "client", client):
        assert "не добавил" in qb.add_torrent_from_magnet("magnet:?xt=urn:btih:x")


# --- Metadata ----------------------------------------------------------------
def fake_meta(name, files):
    return {"data": {"name": name, "files": files}}


def test_metadata_returns_independent_instances():
    with patch("src.metadata_tools.get_metadata_api",
               side_effect=[fake_meta("A", [{"name": "a.mkv", "path": "a.mkv"}]),
                            fake_meta("B", [{"name": "b.txt", "path": "B/b.txt"}])]):
        a = Metadata.prepare_from_magnet("m1")
        b = Metadata.prepare_from_magnet("m2")
    assert isinstance(a, Metadata)
    assert (a.name, a.inDir, a.isMovies) == ("A", False, True)
    assert (b.name, b.inDir, b.isMovies) == ("B", True, False)


def test_metadata_none_raises():
    with patch("src.metadata_tools.get_metadata_api", return_value=None):
        with pytest.raises(MetadataError):
            Metadata.prepare_from_magnet("m")


def test_get_name_torrent_without_name():
    assert get_name_torrent(Message_data(), Metadata(name=None)) == "Без названия"


# --- TMDB --------------------------------------------------------------------
def tmdb_response(results):
    resp = MagicMock()
    resp.json.return_value = {"total_results": len(results), "results": results}
    return resp


def test_tmdb_series_original_name(message_serials_gto):
    results = [
        {"id": 1, "name": "Other", "original_name": "Other"},
        {"id": 2, "name": "GTO", "original_name": "GTO: Great Teacher Onizuka"},
    ]
    with patch("src.tmdb_api.session.get", return_value=tmdb_response(results)) as get:
        assert tmdb.get_id_tmdb(message_serials_gto) == 2
    assert get.call_args.kwargs["params"]["query"] == "GTO: Great Teacher Onizuka"


def test_tmdb_query_passed_as_params():
    md = Message_data(title="Тест", alternative_title="Tom & Jerry", year=1990)
    with patch("src.tmdb_api.session.get", return_value=tmdb_response([{"id": 5}])) as get:
        assert tmdb.get_id_tmdb(md) == 5
    first_call = get.call_args_list[0]
    assert "?" not in first_call.args[0]
    assert first_call.kwargs["params"]["query"] == "Tom & Jerry"


# --- Кинопоиск ---------------------------------------------------------------
def test_kinopoisk_no_year_returns_zero():
    with patch("src.kinopoisk_api.session.get") as get:
        assert kp.get_id_kinopoisk(Message_data(title="Фильм")) == 0
    get.assert_not_called()


def test_qb_metadata_waits_when_torrent_not_registered_yet():
    # сразу после torrents_add qBittorrent может ответить 404 на запрос файлов
    import qbittorrentapi
    client = make_client(existing=False)
    client.torrents_files.side_effect = [
        qbittorrentapi.NotFound404Error("Torrent hash not found"),
        qbittorrentapi.NotFound404Error("Torrent hash not found"),
        [],
        [{"name": "Film/film.mkv", "size": 1}],
    ]
    with patch.object(qb, "client", client), patch.object(qb, "METADATA_RETRY_DELAY", 0):
        data = qb.get_info_from_magnet_by_qb(f"magnet:?xt=urn:btih:{HEX_HASH}")
    assert data["data"]["files"][0]["path"] == "Film/film.mkv"
    assert client.torrents_files.call_count == 4
# --- несколько русских названий ----------------------------------------------
WAY_BACK = Message_data(title="Дорога, дорога домой", alternative_title="The Way Way Back", year=2013,
                        titles=["Дорога, дорога домой", "На заднем сиденье", "The Way Way Back"])


def test_tmdb_tries_next_title_when_not_found():
    def fake_get(url, headers, params, timeout):
        if params["query"] == "На заднем сиденье":
            return tmdb_response([{"id": 7, "title": "На заднем сиденье", "original_title": "The Way Way Back"}])
        return tmdb_response([])
    md = Message_data(title="Дорога, дорога домой", alternative_title=None, year=2013,
                      titles=["Дорога, дорога домой", "На заднем сиденье"])
    with patch("src.tmdb_api.session.get", side_effect=fake_get) as get:
        assert tmdb.get_id_tmdb(md) == 7
    assert get.call_count == 2  # совпадение подтверждено во втором запросе, дальше не ищем


def test_tmdb_queries_english_title_first():
    with patch("src.tmdb_api.session.get", return_value=tmdb_response([{"id": 9}])) as get:
        assert tmdb.get_id_tmdb(WAY_BACK) == 9
    assert get.call_args_list[0].kwargs["params"]["query"] == "The Way Way Back"


def test_tmdb_gives_up_after_all_titles():
    with patch("src.tmdb_api.session.get", return_value=tmdb_response([])) as get:
        assert tmdb.get_id_tmdb(WAY_BACK) == 0
    assert get.call_count == 6  # 3 названия с годом и 3 без года


def test_kinopoisk_matches_second_russian_title():
    def fake_get(url, headers, params, timeout):
        resp = MagicMock()
        docs = [
            {"id": 1, "year": 2013, "isSeries": False, "name": "Другой фильм", "alternativeName": "Other"},
            {"id": 2, "year": 2013, "isSeries": False, "name": "Дорога, дорога домой", "alternativeName": "The Way, Way Back"},
        ]
        resp.json.return_value = {"total": len(docs), "docs": docs}
        return resp
    with patch("src.kinopoisk_api.session.get", side_effect=fake_get):
        assert kp.get_id_kinopoisk(WAY_BACK) == 2


# --- русские фильмы (оригинальное название на русском) ----------------------
SUDBA = Message_data(title="Судьба человека", year=1959, titles=["Судьба человека"])


def test_tmdb_russian_film_single_result():
    with patch("src.tmdb_api.session.get",
               return_value=tmdb_response([{"id": 25927, "title": "Судьба человека",
                                            "original_title": "Судьба человека"}])) as get:
        assert tmdb.get_id_tmdb(SUDBA) == 25927
    params = get.call_args.kwargs["params"]
    assert params == {"query": "Судьба человека", "year": 1959, "language": "ru-RU"}


def test_tmdb_russian_film_several_results_match_original_title():
    results = [
        {"id": 1, "title": "Судьба человека: фильм о фильме", "original_title": "Судьба человека: фильм о фильме"},
        {"id": 25927, "title": "Судьба человека", "original_title": "Судьба человека"},
    ]
    with patch("src.tmdb_api.session.get", return_value=tmdb_response(results)):
        assert tmdb.get_id_tmdb(SUDBA) == 25927


def test_tmdb_matches_yo_and_e():
    md = Message_data(title="Ёлки", year=2010, titles=["Ёлки"])
    results = [{"id": 1, "title": "Елки", "original_title": "Елки"},
               {"id": 2, "title": "Елки 2", "original_title": "Елки 2"}]
    with patch("src.tmdb_api.session.get", return_value=tmdb_response(results)):
        assert tmdb.get_id_tmdb(md) == 1


def test_tmdb_russian_title_match_for_foreign_film():
    # с language=ru-RU title приходит по-русски, original_title - английский
    results = [{"id": 1, "title": "Путь домой", "original_title": "The Way Home"},
               {"id": 2, "title": "Дорога, дорога домой", "original_title": "The Way Way Back"}]
    md = Message_data(title="Дорога, дорога домой", alternative_title="Way Back", year=2013,
                      titles=["Дорога, дорога домой", "Way Back"])
    with patch("src.tmdb_api.session.get", return_value=tmdb_response(results)):
        assert tmdb.get_id_tmdb(md) == 2



# --- TMDB: подтверждение названия и допуск по году ---------------------------
def test_tmdb_single_result_with_other_title_is_not_trusted_if_better_match_exists():
    """Единственный результат с чужим названием не принимается, если другое название дает совпадение"""
    def fake_get(url, headers, params, timeout):
        if params["query"] == "The Way Way Back":
            return tmdb_response([])
        if params["query"] == "На заднем сиденье" and "year" in params:
            return tmdb_response([{"id": 666, "title": "Совсем другой фильм", "original_title": "Other",
                                   "release_date": "2013-05-01"}])
        if params["query"] == "Дорога, дорога домой" and "year" in params:
            return tmdb_response([{"id": 7, "title": "Дорога, дорога домой", "original_title": "The Way Way Back",
                                   "release_date": "2013-06-14"}])
        return tmdb_response([])
    with patch("src.tmdb_api.session.get", side_effect=fake_get):
        assert tmdb.get_id_tmdb(WAY_BACK) == 7


def test_tmdb_year_off_by_one():
    md = Message_data(title="Фильм", alternative_title="Film", year=2014, titles=["Фильм", "Film"])
    def fake_get(url, headers, params, timeout):
        if "year" in params:
            return tmdb_response([])
        return tmdb_response([
            {"id": 1, "title": "Фильм", "original_title": "Film", "release_date": "2010-01-01"},
            {"id": 2, "title": "Фильм", "original_title": "Film", "release_date": "2013-09-05"},
        ])
    with patch("src.tmdb_api.session.get", side_effect=fake_get):
        assert tmdb.get_id_tmdb(md) == 2


def test_tmdb_punctuation_ignored():
    md = Message_data(title="Дорога", alternative_title="The Way Way Back", year=2013,
                      titles=["Дорога", "The Way Way Back"])
    results = [{"id": 1, "title": "Другое", "original_title": "Other"},
               {"id": 2, "title": "Путь", "original_title": "The Way, Way Back"}]
    with patch("src.tmdb_api.session.get", return_value=tmdb_response(results)):
        assert tmdb.get_id_tmdb(md) == 2


def test_tmdb_without_token_does_not_query():
    with patch.object(tmdb.env_keys, "TMDB_API", None), patch("src.tmdb_api.session.get") as get:
        assert tmdb.get_id_tmdb(WAY_BACK) == 0
    get.assert_not_called()


def test_tmdb_401_stops_search():
    import requests
    resp = MagicMock()
    resp.status_code = 401
    error = requests.exceptions.HTTPError(response=resp)
    bad = MagicMock()
    bad.raise_for_status.side_effect = error
    with patch("src.tmdb_api.session.get", return_value=bad) as get:
        assert tmdb.get_id_tmdb(WAY_BACK) == 0
    assert get.call_count == 1
