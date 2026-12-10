"""Кнопка "Подождать еще" и фоновое ожидание списка файлов (без сети)."""
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

import src.main as main
import src.qbittorrent_client as qb
from src.metadata_waiter import MetadataWaiter, WaitRequest

HASH = "1f6b39581bd5c4b89cc8bdc1543ee255382431b2"
MAGNET = f"magnet:?xt=urn:btih:{HASH}"
TEXT = f"""[1] #1 [rutracker], 2020-01-01:
Судьба человека (Сергей Бондарчук) [1959, СССР, драма, DVD9]
{MAGNET}
"""
USER_ID = 42


# --- MetadataWaiter ----------------------------------------------------------
class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def make_waiter():
    clock = FakeClock()
    submitted = []
    on_ready, on_timeout = MagicMock(), MagicMock()
    waiter = MetadataWaiter(submit=lambda fn, *args: submitted.append((fn, args)),
                            on_ready=on_ready, on_timeout=on_timeout, clock=clock)
    return waiter, clock, submitted, on_ready, on_timeout


def request(waiter, info_hash=HASH, minutes=60):
    return WaitRequest(info_hash=info_hash, magnet=MAGNET, message_text=TEXT, chat_id=1,
                       message_id=2, deadline=waiter.deadline_after(minutes), owned=True)


def test_waiter_keeps_waiting_until_files_appear():
    waiter, clock, submitted, on_ready, _ = make_waiter()
    req = request(waiter)
    waiter.add(req)
    with patch.object(qb, "try_get_files", return_value=None):
        for minute in range(1, 60):
            clock.now = minute * 60
            waiter.tick()
    assert submitted == [] and waiter.is_waiting(HASH)

    files = [{"name": "a.mkv", "size": 1}]
    with patch.object(qb, "try_get_files", return_value=files):
        clock.now += 60
        waiter.tick()
    assert submitted == [(on_ready, (req, files))]
    assert not waiter.is_waiting(HASH)


def test_waiter_timeout_after_deadline():
    waiter, clock, submitted, _, on_timeout = make_waiter()
    req = request(waiter, minutes=60)
    waiter.add(req)
    with patch.object(qb, "try_get_files", return_value=None):
        clock.now = 60 * 60
        waiter.tick()
    assert submitted == [(on_timeout, (req,))]
    assert not waiter.is_waiting(HASH)


def test_waiter_handles_many_torrents_independently():
    waiter, clock, submitted, on_ready, on_timeout = make_waiter()
    ready_req = request(waiter, "a" * 40)
    late_req = request(waiter, "b" * 40, minutes=1)
    still_req = request(waiter, "c" * 40)
    for r in (ready_req, late_req, still_req):
        waiter.add(r)
    clock.now = 60
    with patch.object(qb, "try_get_files", side_effect=lambda h: [{"name": "x"}] if h == "a" * 40 else None):
        waiter.tick()
    assert (on_ready, (ready_req, [{"name": "x"}])) in submitted
    assert (on_timeout, (late_req,)) in submitted
    assert waiter.is_waiting("c" * 40) and len(waiter) == 1


def test_waiter_survives_qb_errors():
    waiter, clock, submitted, _, _ = make_waiter()
    waiter.add(request(waiter))
    with patch.object(qb, "try_get_files", side_effect=ConnectionError("нет связи")):
        waiter.tick()
    assert submitted == [] and waiter.is_waiting(HASH)


def test_waiter_rejects_duplicate():
    waiter, *_ = make_waiter()
    assert waiter.add(request(waiter))
    assert not waiter.add(request(waiter))


# --- qbittorrent_client ------------------------------------------------------
def test_start_wait_adds_torrent_with_tag():
    client = MagicMock()
    client.torrents_info.return_value = []
    with patch.object(qb, "client", client):
        assert qb.start_metadata_wait(MAGNET) == (HASH, True)
    client.torrents_add.assert_called_once_with(urls=MAGNET, tags=[qb.WAIT_TAG])


def test_start_wait_does_not_own_users_torrent():
    client = MagicMock()
    client.torrents_info.return_value = [{"hash": HASH, "tags": "movies"}]
    with patch.object(qb, "client", client):
        assert qb.start_metadata_wait(MAGNET) == (HASH, False)
    client.torrents_add.assert_not_called()


def test_finish_wait_moves_renames_and_untags():
    client = MagicMock()
    with patch.object(qb, "client", client):
        result = qb.finish_metadata_wait(HASH, rename="Film (2000)", path="/m/Film (2000)", tags_add=["kp1"])
    assert result == "Торрент добавлен!"
    client.torrents_set_location.assert_called_once_with(location="/m/Film (2000)", torrent_hashes=HASH)
    client.torrents_rename.assert_called_once_with(torrent_hash=HASH, new_torrent_name="Film (2000)")
    client.torrents_add_tags.assert_called_once_with(tags=["kp1"], torrent_hashes=HASH)
    client.torrents_remove_tags.assert_called_once_with(tags=[qb.WAIT_TAG], torrent_hashes=HASH)
    client.torrents_delete.assert_not_called()


@pytest.mark.parametrize("tags, deleted", [(qb.WAIT_TAG, True), ("movies", False)])
def test_cancel_wait_deletes_only_own_torrent(tags, deleted):
    client = MagicMock()
    client.torrents_info.return_value = [{"hash": HASH, "tags": tags}]
    with patch.object(qb, "client", client):
        qb.cancel_metadata_wait(HASH)
    assert client.torrents_delete.called == deleted


def test_cleanup_stale_waits():
    client = MagicMock()
    client.torrents_info.return_value = [{"hash": "a"}, {"hash": "b"}]
    with patch.object(qb, "client", client):
        assert qb.cleanup_stale_waits() == 2
    client.torrents_info.assert_called_once_with(tag=qb.WAIT_TAG)
    client.torrents_delete.assert_called_once_with(delete_files=True, torrent_hashes=["a", "b"])


# --- main: кнопка и продолжение алгоритма ------------------------------------
class SyncExecutor:
    def submit(self, fn, *args):
        fn(*args)


@pytest.fixture
def bot_env():
    bot = MagicMock()
    waiter = MetadataWaiter(submit=main.submit_wait_result, on_ready=main.on_wait_ready,
                            on_timeout=main.on_wait_timeout, clock=FakeClock())
    with patch.object(main, "bot", bot), patch.object(main, "executor", SyncExecutor()), \
            patch.object(main, "waiter", waiter), patch.object(main, "WHITELIST", [USER_ID]), \
            patch.object(main, "METADATA_WAIT_MINUTES", 60), patch.dict(main.wait_offers, clear=True):
        yield bot, waiter


def sent_texts(bot):
    return [c.args[1] for c in bot.send_message.call_args_list]


def button_of(bot):
    markup = bot.send_message.call_args_list[-1].kwargs["reply_markup"]
    return markup.keyboard[0][0]


def press(bot, callback_data):
    call = MagicMock()
    call.data = callback_data
    call.from_user.id = USER_ID
    main.on_wait_button(call)
    return call


def test_timeout_shows_wait_button(bot_env):
    """Сообщение -> минута без списка файлов -> сообщение с кнопкой"""
    bot, waiter = bot_env
    target = main.ReplyTarget(1, 2)
    with patch.object(qb, "start_metadata_wait", return_value=(HASH, True)), \
            patch.object(qb, "try_get_files", return_value=None), \
            patch.object(qb, "cancel_metadata_wait") as cancel:
        main.process_message(target, TEXT)
        assert waiter.is_waiting(HASH)
        for second in range(0, 61, 2):
            waiter._clock.now = second
            waiter.tick()
    cancel.assert_called_once_with(HASH)

    assert sent_texts(bot)[-1] == ("Не удалось получить список файлов торрента: "
                                   "Не удалось получить информацию о файлах")
    button = button_of(bot)
    assert button.text == "Подождать еще 60 минут"
    assert button.callback_data.startswith("wait:") and len(button.callback_data.encode()) <= 64


def test_button_starts_wait(bot_env):
    bot, waiter = bot_env
    main.offer_wait(main.ReplyTarget(1, 2), TEXT, qb.MetadataTimeout("x"))
    with patch.object(qb, "start_metadata_wait", return_value=(HASH, True)) as start:
        press(bot, button_of(bot).callback_data)
    start.assert_called_once_with(MAGNET)
    assert waiter.is_waiting(HASH)
    bot.edit_message_reply_markup.assert_called_once()
    assert sent_texts(bot)[-1].startswith("Ждем список файлов до 60 минут")
    assert main.wait_offers == {}


def test_button_pressed_twice_or_after_restart(bot_env):
    bot, _ = bot_env
    press(bot, "wait:unknown")
    assert bot.answer_callback_query.call_args.kwargs.get("show_alert") is True


def test_button_from_foreign_user_ignored(bot_env):
    bot, waiter = bot_env
    main.offer_wait(main.ReplyTarget(1, 2), TEXT, qb.MetadataTimeout("x"))
    call = MagicMock()
    call.data = button_of(bot).callback_data
    call.from_user.id = 999
    with patch.object(qb, "start_metadata_wait") as start:
        main.on_wait_button(call)
    start.assert_not_called()
    assert len(main.wait_offers) == 1


def test_ready_continues_with_same_torrent(bot_env):
    bot, _ = bot_env
    req = WaitRequest(HASH, MAGNET, TEXT, 1, 2, deadline=0, owned=True)
    data = {"data": {"name": "Sudba", "files": [{"name": "film.mkv", "path": "film.mkv", "size": 1}]}}
    with patch.object(qb, "build_torrent_info", return_value=data), \
            patch.object(main.tmdb, "get_id_tmdb", return_value=25927), \
            patch.object(main.config, "search_database", "tmdb"), \
            patch.object(qb, "finish_metadata_wait", return_value="Торрент добавлен!") as finish, \
            patch.object(qb, "add_torrent_from_magnet") as add:
        main.on_wait_ready(req, [{"name": "film.mkv"}])

    add.assert_not_called()
    expected_name = "Судьба человека (1959) [tmdbid-25927]"
    finish.assert_called_once_with(HASH, rename=expected_name,
                                   path=f"{main.config.movies_path}/{expected_name}", tags_add=[])
    assert sent_texts(bot)[-1] == f"Торрент добавлен! Папка: {main.config.movies_path}/{expected_name}"


def test_timeout_after_wait_removes_torrent_and_offers_again(bot_env):
    bot, _ = bot_env
    req = WaitRequest(HASH, MAGNET, TEXT, 1, 2, deadline=0, owned=True)
    with patch.object(qb, "cancel_metadata_wait") as cancel:
        main.on_wait_timeout(req)
    cancel.assert_called_once_with(HASH)
    assert button_of(bot).text == "Подождать еще 60 минут"
    assert len(main.wait_offers) == 1


def test_full_cycle_two_waits_then_success(bot_env):
    """Кнопка -> 60 минут без файлов -> снова кнопка -> файлы получены"""
    bot, waiter = bot_env
    main.offer_wait(main.ReplyTarget(1, 2), TEXT, qb.MetadataTimeout("Не удалось получить информацию о файлах"))
    clock = waiter._clock

    with patch.object(qb, "start_metadata_wait", return_value=(HASH, True)), \
            patch.object(qb, "cancel_metadata_wait") as cancel:
        press(bot, button_of(bot).callback_data)
        with patch.object(qb, "try_get_files", return_value=None):
            clock.now = 60 * 60
            waiter.tick()
        cancel.assert_called_once()
        assert button_of(bot).text == "Подождать еще 60 минут"

        press(bot, button_of(bot).callback_data)

    data = {"data": {"name": "Sudba", "files": [{"name": "film.mkv", "path": "film.mkv", "size": 1}]}}
    with patch.object(qb, "try_get_files", return_value=[{"name": "film.mkv"}]), \
            patch.object(qb, "build_torrent_info", return_value=data), \
            patch.object(main.tmdb, "get_id_tmdb", return_value=0), \
            patch.object(qb, "finish_metadata_wait", return_value="Торрент добавлен!") as finish:
        clock.now += 60
        waiter.tick()
    finish.assert_called_once()
    assert not waiter.is_waiting(HASH)


# --- неблокирующая обработка -------------------------------------------------
def test_messages_are_processed_in_parallel():
    """Пока одно сообщение долго обрабатывается, следующее начинает обрабатываться сразу"""
    started = []
    release = threading.Event()

    def slow_process(target, text):
        started.append(text)
        release.wait(5)

    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(max_workers=4)
    with patch.object(main, "bot", MagicMock()), patch.object(main, "executor", pool), \
            patch.object(main, "WHITELIST", [USER_ID]), patch.object(main, "process_message", slow_process):
        for i in range(3):
            message = MagicMock()
            message.from_user.id = USER_ID
            message.text = f"msg{i}"
            main.echo_all(message)   # возвращается сразу, не дожидаясь обработки

        deadline = time.time() + 2
        while len(started) < 3 and time.time() < deadline:
            time.sleep(0.01)
        release.set()
    pool.shutdown(wait=True)
    assert sorted(started) == ["msg0", "msg1", "msg2"]


@pytest.mark.parametrize("n, text", [(1, "1 минуту"), (2, "2 минуты"), (5, "5 минут"), (11, "11 минут"),
                                     (21, "21 минуту"), (22, "22 минуты"), (60, "60 минут")])
def test_minutes_text(n, text):
    assert main.minutes_text(n) == text



def test_caption_of_media_post_is_processed():
    """Пересланный пост с картинкой: текст лежит в caption"""
    with patch.object(main, "bot", MagicMock()), patch.object(main, "executor", SyncExecutor()), \
            patch.object(main, "WHITELIST", [USER_ID]), patch.object(main, "process_message") as process:
        message = MagicMock()
        message.from_user.id = USER_ID
        message.text = None
        message.caption = TEXT
        main.echo_all(message)
    assert process.call_args.args[1] == TEXT



# --- первая минута: торрент не пересоздается --------------------------------
def test_fast_path_reuses_torrent_without_re_adding(bot_env):
    """Список файлов пришел в первую минуту: тот же торрент перемещается, повторного добавления нет"""
    bot, waiter = bot_env
    data = {"data": {"name": "Sudba", "files": [{"name": "film.mkv", "path": "film.mkv", "size": 1}]}}
    with patch.object(qb, "start_metadata_wait", return_value=(HASH, True)) as start, \
            patch.object(qb, "try_get_files", side_effect=[None, None, [{"name": "film.mkv"}]]), \
            patch.object(qb, "build_torrent_info", return_value=data), \
            patch.object(main.tmdb, "get_id_tmdb", return_value=0), \
            patch.object(qb, "finish_metadata_wait", return_value="Торрент добавлен!") as finish, \
            patch.object(qb, "add_torrent_from_magnet") as add:
        main.process_message(main.ReplyTarget(1, 2), TEXT)
        for second in (0, 2, 4):
            waiter._clock.now = second
            waiter.tick()

    start.assert_called_once_with(MAGNET)
    finish.assert_called_once()
    add.assert_not_called()
    assert "Список файлов получен!" not in sent_texts(bot)  # в первую минуту без лишнего сообщения


def test_fast_check_interval_is_short(bot_env):
    bot, waiter = bot_env
    with patch.object(qb, "start_metadata_wait", return_value=(HASH, True)), \
            patch.object(qb, "try_get_files", return_value=None) as check:
        main.process_message(main.ReplyTarget(1, 2), TEXT)
        for second in range(0, 11):
            waiter._clock.now = second
            waiter.tick()
    assert check.call_count == 6  # 0, 2, 4, 6, 8, 10


def test_same_magnet_twice_while_waiting(bot_env):
    bot, waiter = bot_env
    with patch.object(qb, "start_metadata_wait", return_value=(HASH, True)) as start:
        main.process_message(main.ReplyTarget(1, 2), TEXT)
        main.process_message(main.ReplyTarget(1, 3), TEXT)
    start.assert_called_once()
    assert sent_texts(bot)[-1] == "Этот торрент уже ожидает список файлов."


def test_message_processing_does_not_wait_for_metadata(bot_env):
    """process_message возвращается сразу после добавления торрента, не дожидаясь файлов"""
    bot, waiter = bot_env
    with patch.object(qb, "start_metadata_wait", return_value=(HASH, True)), \
            patch.object(qb, "try_get_files") as check:
        started = time.monotonic()
        main.process_message(main.ReplyTarget(1, 2), TEXT)
        elapsed = time.monotonic() - started
    check.assert_not_called()
    assert elapsed < 0.5
