import pytest

from src.parsing import TorrentRequest
from src.planner import plan_download, torrent_name, sanitize_name
from src.torrent.metadata import TorrentFile, TorrentMetadata

PATHS = dict(default_path="/d", movies_path="/m", serials_path="/s")
FILM = TorrentRequest(magnet="m", title="Судьба человека", year=1959)
SERIES = TorrentRequest(magnet="m", title="Офис", alternative_title="The Office", year=2006, season="3")
FLAT = TorrentMetadata("film.mkv", [TorrentFile("film.mkv")])
IN_FOLDER = TorrentMetadata("Sudba.1959", [TorrentFile("Sudba.1959/film.mkv"), TorrentFile("Sudba.1959/sub.srt")])


def test_flat_film_with_id_gets_own_folder():
    plan = plan_download(FILM, FLAT, "[tmdbid-1]", **PATHS)
    assert plan.name == "Судьба человека (1959) [tmdbid-1]"
    assert plan.path == "/m/Судьба человека (1959) [tmdbid-1]"
    assert plan.tags == []


def test_film_in_folder_is_tagged_for_post_processing():
    plan = plan_download(FILM, IN_FOLDER, "[tmdbid-1]", **PATHS)
    assert plan.path == "/m"
    assert plan.tags == ["[tmdbid-1]"]


def test_series_goes_to_serials():
    assert plan_download(SERIES, IN_FOLDER, "kp5", **PATHS).path == "/s"


def test_without_id_goes_to_default_path():
    plan = plan_download(FILM, FLAT, None, **PATHS)
    assert plan.path == "/d/Судьба человека (1959)"
    assert plan_download(FILM, IN_FOLDER, None, **PATHS) .tags == []


def test_name_without_title_uses_torrent_name():
    assert torrent_name(TorrentRequest(), TorrentMetadata(name="Some.Torrent")) == "Some.Torrent"
    assert torrent_name(TorrentRequest(), TorrentMetadata(name="")) == "Без названия"


@pytest.mark.parametrize("files, root, video", [
    (["a/film.mkv", "a/x.srt"], True, True),
    (["film.mkv"], False, True),
    (["a/x.txt", "y.txt"], False, False),
    ([], False, False),
])
def test_metadata_flags(files, root, video):
    m = TorrentMetadata("n", [TorrentFile(p) for p in files])
    assert (m.has_root_folder, m.has_video) == (root, video)


def test_sanitize_name():
    assert sanitize_name(' A: B/C?. ') == "A_ B_C_"


# --- незаданные папки ---------------------------------------------------------
def test_missing_movies_path_uses_default_path():
    plan = plan_download(FILM, FLAT, "[tmdbid-1]", default_path="/d", movies_path=None, serials_path=None)
    assert plan.path == "/d/Судьба человека (1959) [tmdbid-1]"


def test_no_paths_at_all_uses_qbittorrent_default():
    plan = plan_download(FILM, FLAT, "[tmdbid-1]", default_path=None, movies_path=None, serials_path=None)
    assert plan.path is None
    assert plan_download(FILM, IN_FOLDER, "[tmdbid-1]", None, None, None).path is None
