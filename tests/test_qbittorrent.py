import base64
import threading
import time
from unittest.mock import MagicMock

import pytest
import qbittorrentapi

from src.torrent.qbittorrent import (QBittorrent, TorrentError, WAIT_TAG, _LockedClient, describe_error,
                                     get_info_hash)
from tests.conftest import HASH, MAGNET


def make(client=None):
    client = client or MagicMock()
    return QBittorrent("qb", 8080, "user", "pass", client=client), client


# --- info hash ---------------------------------------------------------------
def test_get_info_hash_hex():
    assert get_info_hash(f"magnet:?xt=urn:btih:{HASH.upper()}&dn=x") == HASH


def test_get_info_hash_base32():
    b32 = base64.b32encode(bytes.fromhex(HASH)).decode()
    assert get_info_hash(f"magnet:?xt=urn:btih:{b32}") == HASH


def test_get_info_hash_invalid():
    with pytest.raises(TorrentError):
        get_info_hash("magnet:?xt=urn:AAAA")


# --- ошибки ------------------------------------------------------------------
def test_describe_login_failed():
    assert "QB_USER" in describe_error(qbittorrentapi.LoginFailed())


def test_describe_empty_exception_not_blank():
    class SilentError(Exception):
        pass
    assert describe_error(SilentError()) == "SilentError"


def test_check_connection_without_credentials():
    qb = QBittorrent("qb", 8080, None, None, client=MagicMock())
    with pytest.raises(qbittorrentapi.LoginFailed):
        qb.check_connection()


# --- добавление --------------------------------------------------------------
def test_add_reports_fails():
    qb, client = make()
    client.torrents_add.return_value = "Fails."
    assert "не добавил" in qb.add(MAGNET)


def test_add_ok():
    qb, client = make()
    client.torrents_add.return_value = "Ok."
    assert qb.add(MAGNET, rename="N", path="/m", tags=["t"]) == "Торрент добавлен!"
    client.torrents_add.assert_called_once_with(urls=MAGNET, rename="N", save_path="/m", tags=["t"])


# --- ожидание ----------------------------------------------------------------
def test_start_wait_adds_torrent_with_tag():
    qb, client = make()
    client.torrents_info.return_value = []
    assert qb.start_wait(MAGNET) == (HASH, True)
    client.torrents_add.assert_called_once_with(urls=MAGNET, tags=[WAIT_TAG])


def test_start_wait_does_not_own_users_torrent():
    qb, client = make()
    client.torrents_info.return_value = [{"hash": HASH, "tags": "movies"}]
    assert qb.start_wait(MAGNET) == (HASH, False)
    client.torrents_add.assert_not_called()


def test_try_get_files_404_means_not_ready():
    qb, client = make()
    client.torrents_files.side_effect = qbittorrentapi.NotFound404Error("Torrent hash not found")
    assert qb.try_get_files(HASH) is None


def test_try_get_files_empty_means_not_ready():
    qb, client = make()
    client.torrents_files.return_value = []
    assert qb.try_get_files(HASH) is None


def test_get_metadata_does_not_query_trackers():
    qb, client = make()
    client.torrents_info.return_value = [{"name": "Film"}]
    m = qb.get_metadata(HASH, [{"name": "Film/film.mkv", "size": 1}])
    assert (m.name, m.files[0].path, m.files[0].name, m.has_root_folder) == ("Film", "Film/film.mkv", "film.mkv", True)
    client.torrents_trackers.assert_not_called()


def test_finish_wait_moves_renames_and_untags():
    qb, client = make()
    assert qb.finish_wait(HASH, rename="Film (2000)", path="/m/Film (2000)", tags=["kp1"]) == "Торрент добавлен!"
    client.torrents_set_location.assert_called_once_with(location="/m/Film (2000)", torrent_hashes=HASH)
    client.torrents_rename.assert_called_once_with(torrent_hash=HASH, new_torrent_name="Film (2000)")
    client.torrents_add_tags.assert_called_once_with(tags=["kp1"], torrent_hashes=HASH)
    client.torrents_remove_tags.assert_called_once_with(tags=[WAIT_TAG], torrent_hashes=HASH)
    client.torrents_delete.assert_not_called()


@pytest.mark.parametrize("tags, deleted", [(WAIT_TAG, True), ("movies", False)])
def test_cancel_wait_deletes_only_own_torrent(tags, deleted):
    qb, client = make()
    client.torrents_info.return_value = [{"hash": HASH, "tags": tags}]
    qb.cancel_wait(HASH)
    assert client.torrents_delete.called == deleted


def test_cleanup_stale_waits():
    qb, client = make()
    client.torrents_info.return_value = [{"hash": "a"}, {"hash": "b"}]
    assert qb.cleanup_stale_waits() == 2
    client.torrents_info.assert_called_once_with(tag=WAIT_TAG)
    client.torrents_delete.assert_called_once_with(delete_files=True, torrent_hashes=["a", "b"])


def test_client_calls_are_serialized():
    """Вызовы клиента qBittorrent из разных потоков не выполняются одновременно"""
    active, peak = [0], [0]

    class Inner:
        def torrents_files(self, h):
            active[0] += 1
            peak[0] = max(peak[0], active[0])
            time.sleep(0.02)
            active[0] -= 1
            return []

    locked = _LockedClient(Inner())
    threads = [threading.Thread(target=locked.torrents_files, args=("h",)) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak[0] == 1



def test_without_host_gives_clear_error():
    qb = QBittorrent(None, None, "u", "p")
    with pytest.raises(TorrentError, match="QB_HOST"):
        qb.check_connection()
    with pytest.raises(TorrentError, match="QB_HOST"):
        qb.start_wait(MAGNET)
    assert "QB_HOST" in qb.add(MAGNET)



def test_finish_wait_renames_root_folder_before_moving():
    qb, client = make()
    order = []
    client.torrents_rename_folder.side_effect = lambda **k: order.append("rename_folder")
    client.torrents_set_location.side_effect = lambda **k: order.append("set_location")
    qb.finish_wait(HASH, rename="Film (2000) [tmdbid-1]", path="/m", root_folder="Film.2000.BDRip",
                   rename_root_to="Film (2000) [tmdbid-1]")
    client.torrents_rename_folder.assert_called_once_with(torrent_hash=HASH, old_path="Film.2000.BDRip",
                                                          new_path="Film (2000) [tmdbid-1]")
    assert order == ["rename_folder", "set_location"]
    client.torrents_add_tags.assert_not_called()


def test_finish_wait_without_root_rename():
    qb, client = make()
    qb.finish_wait(HASH, rename="x", path="/d", root_folder="pycharm_2026RC4", rename_root_to=None)
    client.torrents_rename_folder.assert_not_called()
