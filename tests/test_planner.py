"""Куда скачивается торрент - по примерам из обсуждения варианта 1"""
import pytest

from src.identify import FoundTitle
from src.parsing import TorrentRequest
from src.planner import plan_download, torrent_name, sanitize_name
from src.torrent.metadata import TorrentFile, TorrentMetadata

PATHS = dict(default_path="/mnt/media/Downloads", movies_path="/mnt/media/Movies",
             serials_path="/mnt/media/Serials")


def meta(*paths, name="rutracker-topic-1"):
    return TorrentMetadata(name, [TorrentFile(p) for p in paths])


def plan(request, metadata, found=None, suffix=None, **paths):
    return plan_download(request, metadata, found, suffix, **(paths or PATHS))


SANTA = TorrentRequest(magnet="m", title="Дорогой Санта", alternative_title="Dear Santa", year=2024)
RUBLEV = TorrentRequest(magnet="m", title="Андрей Рублев", year=1966)
OFFICE_S3 = TorrentRequest(magnet="m", title="Офис", alternative_title="The Office", year=2006,
                           season="3", season_number=3)
OFFICE_ALL = TorrentRequest(magnet="m", title="Офис", alternative_title="The Office", year=2005, season="1")
FMA = TorrentRequest(magnet="m", title="Стальной алхимик: Братство",
                     alternative_title="Fullmetal Alchemist: Brotherhood", year=2009, season="1")
PYCHARM = TorrentRequest(magnet="m", title="JetBrains PyCharm 2026.1 RC4", year=2026)


# --- фильмы ------------------------------------------------------------------
def test_1_single_file_film():
    p = plan(SANTA, meta("Dear.Santa.2024.WEB-DL.1080p.mkv"), FoundTitle(11111, 2024), "[tmdbid-11111]")
    assert p.path == "/mnt/media/Movies/Дорогой Санта (2024) [tmdbid-11111]"
    assert p.rename_root_to is None
    assert p.location == "/mnt/media/Movies/Дорогой Санта (2024) [tmdbid-11111]"


def test_2_film_in_release_folder_is_renamed():
    m = meta("Andrei.Rublev.1966.BDRip.1080p/Andrei.Rublev.1966.BDRip.1080p.mkv",
             "Andrei.Rublev.1966.BDRip.1080p/Subs/eng.srt")
    p = plan(RUBLEV, m, FoundTitle(22222, 1966), "[tmdbid-22222]")
    assert p.path == "/mnt/media/Movies"
    assert (p.root_folder, p.rename_root_to) == ("Andrei.Rublev.1966.BDRip.1080p", "Андрей Рублев (1966) [tmdbid-22222]")
    assert p.location == "/mnt/media/Movies/Андрей Рублев (1966) [tmdbid-22222]"
    assert p.name == "Андрей Рублев (1966) [tmdbid-22222]"


def test_movie_year_from_message_not_from_provider():
    p = plan(SANTA, meta("santa.mkv"), FoundTitle(1, 2023), "[tmdbid-1]")
    assert p.path.endswith("Дорогой Санта (2024) [tmdbid-1]")


# --- без ID и не видео: как без бота ----------------------------------------
@pytest.mark.parametrize("request_, metadata, found, location", [
    (RUBLEV, meta("Andrei.Rublev.1966.BDRip/film.mkv"), None, "/mnt/media/Downloads/Andrei.Rublev.1966.BDRip"),
    (RUBLEV, meta("Andrei.Rublev.1966.BDRip.mkv"), None, "/mnt/media/Downloads"),
    (PYCHARM, meta("pycharm_2026RC4/pycharm.msi"), None, "/mnt/media/Downloads/pycharm_2026RC4"),
    (PYCHARM, meta("pycharm_2026RC4/pycharm.msi"), FoundTitle(5, 2026), "/mnt/media/Downloads/pycharm_2026RC4"),
    (TorrentRequest(magnet="m"), meta("Clean_Code.pdf"), None, "/mnt/media/Downloads"),
])
def test_without_id_or_video_keeps_torrent_structure(request_, metadata, found, location):
    p = plan(request_, metadata, found, "[tmdbid-5]" if found else None)
    assert p.path == "/mnt/media/Downloads"
    assert p.rename_root_to is None
    assert p.location == location


# --- сериалы -----------------------------------------------------------------
def test_5_single_season_goes_to_season_folder_with_show_start_year():
    m = meta("The.Office.S03.1080p.WEB-DL/The.Office.S03E01.mkv", "The.Office.S03.1080p.WEB-DL/The.Office.S03E02.mkv")
    p = plan(OFFICE_S3, m, FoundTitle(33333, 2005), "[tmdbid-33333]")
    assert p.path == "/mnt/media/Serials/Офис (2005) [tmdbid-33333]"
    assert p.rename_root_to == "Season 03"
    assert p.location == "/mnt/media/Serials/Офис (2005) [tmdbid-33333]/Season 03"
    assert p.name == "Офис (2005) [tmdbid-33333] Season 03"


def test_6_next_season_lands_in_same_show_folder():
    s4 = TorrentRequest(magnet="m", title="Офис", year=2007, season="4", season_number=4)
    p = plan(s4, meta("Office.S04/e1.mkv"), FoundTitle(33333, 2005), "[tmdbid-33333]")
    assert p.location == "/mnt/media/Serials/Офис (2005) [tmdbid-33333]/Season 04"


def test_single_season_without_root_folder():
    p = plan(OFFICE_S3, meta("The.Office.S03E01.mkv", "The.Office.S03E02.mkv"), FoundTitle(33333, 2005),
             "[tmdbid-33333]")
    assert p.path == "/mnt/media/Serials/Офис (2005) [tmdbid-33333]/Season 03"
    assert p.rename_root_to is None


def test_7_several_seasons_go_directly_to_show_folder():
    m = meta("The.Office.S01-S09/Season 1/e.mkv", "The.Office.S01-S09/Season 2/e.mkv")
    p = plan(OFFICE_ALL, m, FoundTitle(33333, 2005), "[tmdbid-33333]")
    assert p.path == "/mnt/media/Serials"
    assert p.rename_root_to == "Офис (2005) [tmdbid-33333]"
    assert p.location == "/mnt/media/Serials/Офис (2005) [tmdbid-33333]"


def test_8_unknown_season_anime_colon_replaced():
    m = meta("[Group] FMA Brotherhood/ep01.mkv", "[Group] FMA Brotherhood/Specials/sp1.mkv")
    p = plan(FMA, m, FoundTitle(44444, 2009), "[tmdbid-44444]")
    assert p.location == "/mnt/media/Serials/Стальной алхимик - Братство (2009) [tmdbid-44444]"


def test_series_year_falls_back_to_message():
    p = plan(OFFICE_S3, meta("e.mkv"), FoundTitle(33333, None), "[tmdbid-33333]")
    assert p.path == "/mnt/media/Serials/Офис (2006) [tmdbid-33333]/Season 03"


def test_kinopoisk_suffix():
    p = plan(RUBLEV, meta("film.mkv"), FoundTitle(43395, 1966), "kp43395")
    assert p.path == "/mnt/media/Movies/Андрей Рублев (1966) kp43395"


# --- незаданные папки --------------------------------------------------------
def test_missing_movies_path_uses_default_path():
    p = plan(SANTA, meta("santa.mkv"), FoundTitle(1, 2024), "[tmdbid-1]",
             default_path="/d", movies_path=None, serials_path=None)
    assert p.path == "/d/Дорогой Санта (2024) [tmdbid-1]"


def test_no_paths_at_all():
    p = plan(RUBLEV, meta("Rublev/film.mkv"), FoundTitle(1, 1966), "[tmdbid-1]",
             default_path=None, movies_path=None, serials_path=None)
    assert p.path is None
    assert p.rename_root_to == "Андрей Рублев (1966) [tmdbid-1]"
    assert p.location == "папка qBittorrent по умолчанию/Андрей Рублев (1966) [tmdbid-1]"


# --- имена -------------------------------------------------------------------
def test_name_without_title_uses_torrent_name():
    assert torrent_name(TorrentRequest(), TorrentMetadata(name="Some.Torrent")) == "Some.Torrent"
    assert torrent_name(TorrentRequest(), TorrentMetadata(name="")) == "Без названия"


@pytest.mark.parametrize("raw, clean", [
    ("Стальной алхимик: Братство", "Стальной алхимик - Братство"),
    ("Звёздные войны:Эпизод 4", "Звёздные войны - Эпизод 4"),
    (' A/B?. ', "A_B_"),
])
def test_sanitize_name(raw, clean):
    assert sanitize_name(raw) == clean


@pytest.mark.parametrize("files, root, video, root_name", [
    (["a/film.mkv", "a/x.srt"], True, True, "a"),
    (["film.mkv"], False, True, None),
    (["a/x.txt", "y.txt"], False, False, None),
    ([], False, False, None),
])
def test_metadata_flags(files, root, video, root_name):
    m = TorrentMetadata("n", [TorrentFile(p) for p in files])
    assert (m.has_root_folder, m.has_video, m.root_folder) == (root, video, root_name)
