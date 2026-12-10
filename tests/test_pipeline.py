"""Цепочка обработки без Telegram и сети: qBittorrent и поставщик ID подменены"""
import time
from unittest.mock import MagicMock

import pytest

from src.identify import FoundTitle
from src.pipeline import ALREADY_WAITING_TEXT, Pipeline, ReplyTarget, minutes_text
from src.torrent.metadata import TorrentMetadata, TorrentFile
from src.torrent.qbittorrent import describe_error
from tests.conftest import FakeClock, FakeNotifier, HASH, MAGNET, make_settings, sync_submit

TEXT = f"""[1] #1 [rutracker], 2020-01-01:
Судьба человека (Сергей Бондарчук) [1959, СССР, драма, DVD9]
{MAGNET}
"""
TARGET = ReplyTarget(1, 2)
FILES = [{"name": "film.mkv", "size": 1}]
TIMEOUT_TEXT = "Не удалось получить список файлов торрента: Не удалось получить информацию о файлах"


@pytest.fixture
def env():
    qb = MagicMock()
    qb.describe_error.side_effect = describe_error
    qb.start_wait.return_value = (HASH, True)
    qb.try_get_files.return_value = None
    qb.get_metadata.return_value = TorrentMetadata("Sudba", [TorrentFile("film.mkv")])
    qb.finish_wait.return_value = "Торрент добавлен!"
    qb.add.return_value = "Торрент добавлен!"
    provider = MagicMock()
    provider.find.return_value = FoundTitle(25927, 1959)
    provider.suffix.side_effect = lambda i: f"[tmdbid-{i}]"
    notifier = FakeNotifier()
    clock = FakeClock()
    pipeline = Pipeline(make_settings(), qb, provider, notifier, submit=sync_submit, clock=clock)
    return pipeline, qb, provider, notifier, clock


def run(pipeline, clock, seconds):
    for second in seconds:
        clock.now = second
        pipeline.waiter.tick()


def test_message_starts_wait_and_returns_immediately(env):
    pipeline, qb, _, notifier, _ = env
    started = time.monotonic()
    pipeline.handle_message(TARGET, TEXT)
    assert time.monotonic() - started < 0.5
    qb.start_wait.assert_called_once_with(MAGNET)
    qb.try_get_files.assert_not_called()
    assert pipeline.waiter.is_waiting(HASH)
    assert notifier.texts == ["Анализируем сообщение...",
                              "Получаем список файлов через qBittorrent, это может занять до минуты..."]


def test_no_magnet(env):
    pipeline, qb, _, notifier, _ = env
    pipeline.handle_message(TARGET, "просто текст")
    assert notifier.texts[-1] == "Магнет ссылка не найдена!"
    qb.start_wait.assert_not_called()


def test_fast_path_reuses_torrent(env):
    """Список файлов пришел в первую минуту: тот же торрент перемещается, повторного добавления нет"""
    pipeline, qb, _, notifier, clock = env
    qb.try_get_files.side_effect = [None, None, FILES]
    pipeline.handle_message(TARGET, TEXT)
    run(pipeline, clock, (0, 2, 4))

    name = "Судьба человека (1959) [tmdbid-25927]"
    qb.finish_wait.assert_called_once_with(HASH, rename=name, path=f"/mnt/media/Movies/{name}",
                                           root_folder=None, rename_root_to=None)
    qb.add.assert_not_called()
    assert notifier.texts[-1] == f"Торрент добавлен! Папка: /mnt/media/Movies/{name}"
    assert "Список файлов получен!" not in notifier.texts


def test_fast_check_every_two_seconds(env):
    pipeline, qb, _, _, clock = env
    pipeline.handle_message(TARGET, TEXT)
    run(pipeline, clock, range(0, 11))
    assert qb.try_get_files.call_count == 6


def test_fast_timeout_offers_wait_button(env):
    pipeline, qb, _, notifier, clock = env
    pipeline.handle_message(TARGET, TEXT)
    run(pipeline, clock, range(0, 61, 2))
    qb.cancel_wait.assert_called_once_with(HASH)
    assert notifier.offers == [(TARGET, TEXT, TIMEOUT_TEXT)]
    assert not pipeline.waiter.is_waiting(HASH)


def test_same_magnet_twice_while_waiting(env):
    pipeline, qb, _, notifier, _ = env
    pipeline.handle_message(TARGET, TEXT)
    pipeline.handle_message(ReplyTarget(1, 3), TEXT)
    qb.start_wait.assert_called_once()
    assert notifier.texts[-1] == ALREADY_WAITING_TEXT


def test_wait_button_full_cycle(env):
    """минута -> кнопка -> 60 минут без файлов -> кнопка -> файлы получены"""
    pipeline, qb, _, notifier, clock = env
    pipeline.handle_message(TARGET, TEXT)
    run(pipeline, clock, range(0, 61, 2))

    pipeline.handle_wait_button(TARGET, TEXT)
    assert notifier.texts[-1].startswith("Ждем список файлов до 60 минут")
    start = clock.now
    run(pipeline, clock, [start + m * 60 for m in range(1, 61)])
    assert qb.cancel_wait.call_count == 2
    assert len(notifier.offers) == 2

    pipeline.handle_wait_button(TARGET, TEXT)
    qb.try_get_files.return_value = FILES
    run(pipeline, clock, [clock.now + 60])
    assert "Список файлов получен!" in notifier.texts
    qb.finish_wait.assert_called_once()
    assert not pipeline.waiter.is_waiting(HASH)


def test_long_wait_checks_once_a_minute(env):
    pipeline, qb, _, _, clock = env
    pipeline.handle_wait_button(TARGET, TEXT)
    run(pipeline, clock, range(0, 181))
    assert qb.try_get_files.call_count == 4  # 0, 60, 120, 180


def test_users_torrent_is_not_moved(env):
    """Торрент уже был в qBittorrent (добавлен не ботом): не перемещаем и не удаляем"""
    pipeline, qb, _, _, clock = env
    qb.start_wait.return_value = (HASH, False)
    qb.try_get_files.return_value = FILES
    pipeline.handle_message(TARGET, TEXT)
    run(pipeline, clock, [0])
    qb.finish_wait.assert_not_called()
    qb.add.assert_called_once()


def test_no_id_search_for_non_video(env):
    pipeline, qb, provider, notifier, clock = env
    qb.get_metadata.return_value = TorrentMetadata("Book", [TorrentFile("book.pdf")])
    qb.try_get_files.return_value = FILES
    pipeline.handle_message(TARGET, TEXT)
    run(pipeline, clock, [0])
    provider.find.assert_not_called()
    assert notifier.texts[-1] == "Торрент добавлен! Папка: /mnt/media/Downloads"


def test_start_wait_error_reported(env):
    pipeline, qb, _, notifier, _ = env
    qb.start_wait.side_effect = ConnectionError("нет связи")
    pipeline.handle_message(TARGET, TEXT)
    assert notifier.texts[-1] == "Не удалось получить список файлов торрента: нет связи"
    assert not pipeline.waiter.is_waiting(HASH)


@pytest.mark.parametrize("n, text", [(1, "1 минуту"), (2, "2 минуты"), (5, "5 минут"), (11, "11 минут"),
                                     (21, "21 минуту"), (22, "22 минуты"), (60, "60 минут")])
def test_minutes_text(n, text):
    assert minutes_text(n) == text



def test_result_and_id_are_logged(env, caplog):
    import logging
    caplog.set_level(logging.INFO)
    pipeline, qb, provider, _, clock = env
    provider.name = "TMDB"
    qb.try_get_files.return_value = FILES
    pipeline.handle_message(TARGET, TEXT)
    run(pipeline, clock, [0])
    assert "TMDB: найден ID 25927" in caplog.text
    assert "Итог: Торрент добавлен!" in caplog.text and "/mnt/media/Movies/" in caplog.text



def test_film_in_folder_renamed_without_tags(env):
    """Фильм в папке релиза: корневая папка переименовывается, теги для скрипта не ставятся"""
    pipeline, qb, _, notifier, clock = env
    qb.get_metadata.return_value = TorrentMetadata("x", [TorrentFile("Sudba.1959.DVD9/film.mkv")])
    qb.try_get_files.return_value = FILES
    pipeline.handle_message(TARGET, TEXT)
    run(pipeline, clock, [0])
    name = "Судьба человека (1959) [tmdbid-25927]"
    qb.finish_wait.assert_called_once_with(HASH, rename=name, path="/mnt/media/Movies",
                                           root_folder="Sudba.1959.DVD9", rename_root_to=name)
    assert notifier.texts[-1] == f"Торрент добавлен! Папка: /mnt/media/Movies/{name}"


def test_no_id_keeps_structure(env):
    pipeline, qb, provider, notifier, clock = env
    provider.find.return_value = None
    qb.get_metadata.return_value = TorrentMetadata("x", [TorrentFile("Sudba.1959.DVD9/film.mkv")])
    qb.try_get_files.return_value = FILES
    pipeline.handle_message(TARGET, TEXT)
    run(pipeline, clock, [0])
    assert qb.finish_wait.call_args.kwargs["rename_root_to"] is None
    assert notifier.texts[-1] == "Торрент добавлен! Папка: /mnt/media/Downloads/Sudba.1959.DVD9"
