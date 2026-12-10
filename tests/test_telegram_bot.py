"""Слой Telegram: доступ, кнопка, подписи постов, параллельная обработка"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest

from src.app import build, startup_checks, startup_message
from src.pipeline import ReplyTarget
from src.pipeline import DownloadResult
from src.telegram_bot import FIX_TIMEOUT_SECONDS, TelegramBot
from tests.conftest import USER_ID, make_settings


class SyncExecutor:
    def submit(self, fn, *args):
        fn(*args)


@pytest.fixture
def tg():
    bot = MagicMock()
    tg = TelegramBot(bot, [USER_ID], wait_minutes=60, executor=SyncExecutor())
    tg.attach(MagicMock())
    return tg, bot


def message(text=None, caption=None, user=USER_ID):
    m = MagicMock()
    m.from_user.id = user
    m.chat.id = 1
    m.message_id = 2
    m.text = text
    m.caption = caption
    return m


def press(tg, data, user=USER_ID):
    call = MagicMock()
    call.data = data
    call.from_user.id = user
    tg.on_wait_button(call)
    return call


def button_of(bot):
    return bot.send_message.call_args.kwargs["reply_markup"].keyboard[0][0]


def test_handlers_registered(tg):
    _, bot = tg
    assert bot.register_message_handler.call_args.kwargs["content_types"] == \
        ['text', 'photo', 'video', 'document', 'animation']
    assert bot.register_callback_query_handler.call_count == 2   # "Подождать еще" и "Не тот фильм"


def test_message_passed_to_pipeline(tg):
    tg_bot, _ = tg
    tg_bot.on_message(message("текст"))
    tg_bot.pipeline.handle_message.assert_called_once_with(ReplyTarget(1, 2), "текст")


def test_caption_of_media_post(tg):
    tg_bot, _ = tg
    tg_bot.on_message(message(caption="подпись"))
    assert tg_bot.pipeline.handle_message.call_args.args[1] == "подпись"


def test_foreign_user_rejected(tg):
    tg_bot, bot = tg
    tg_bot.on_message(message("текст", user=999))
    tg_bot.pipeline.handle_message.assert_not_called()
    assert bot.send_message.call_args.args[1] == "❌ Извините, у вас нет доступа к этому боту."


def test_offer_shows_button(tg):
    tg_bot, bot = tg
    tg_bot.offer_wait(ReplyTarget(1, 2), "текст", "Не удалось получить список файлов торрента: X")
    assert bot.send_message.call_args.args[1] == "Не удалось получить список файлов торрента: X"
    button = button_of(bot)
    assert button.text == "Подождать еще 60 минут"
    assert button.callback_data.startswith("wait:") and len(button.callback_data.encode()) <= 64


def test_button_starts_long_wait(tg):
    tg_bot, bot = tg
    tg_bot.offer_wait(ReplyTarget(1, 2), "текст", "ошибка")
    press(tg_bot, button_of(bot).callback_data)
    tg_bot.pipeline.handle_wait_button.assert_called_once_with(ReplyTarget(1, 2), "текст")
    bot.edit_message_reply_markup.assert_called_once()
    assert tg_bot.wait_offers == {}


def test_button_pressed_twice_or_after_restart(tg):
    tg_bot, bot = tg
    press(tg_bot, "wait:unknown")
    assert bot.answer_callback_query.call_args.kwargs.get("show_alert") is True
    tg_bot.pipeline.handle_wait_button.assert_not_called()


def test_button_from_foreign_user_ignored(tg):
    tg_bot, bot = tg
    tg_bot.offer_wait(ReplyTarget(1, 2), "текст", "ошибка")
    press(tg_bot, button_of(bot).callback_data, user=999)
    tg_bot.pipeline.handle_wait_button.assert_not_called()
    assert len(tg_bot.wait_offers) == 1


def test_error_in_step_is_reported(tg):
    tg_bot, bot = tg
    tg_bot.pipeline.handle_message.side_effect = RuntimeError("сломалось")
    tg_bot.pipeline.qb.describe_error.side_effect = str
    tg_bot.on_message(message("текст"))
    assert bot.send_message.call_args.args[1] == "Ошибка при обработке сообщения: сломалось"


def test_messages_processed_in_parallel():
    """Пока одно сообщение долго обрабатывается, следующие начинают обрабатываться сразу"""
    started, release = [], threading.Event()
    pipeline = MagicMock()

    def slow(target, text):
        started.append(text)
        release.wait(5)

    pipeline.handle_message.side_effect = slow
    pool = ThreadPoolExecutor(max_workers=4)
    tg_bot = TelegramBot(MagicMock(), [USER_ID], wait_minutes=60, executor=pool)
    tg_bot.attach(pipeline)
    for i in range(3):
        tg_bot.on_message(message(f"msg{i}"))   # возвращается сразу
    deadline = time.time() + 2
    while len(started) < 3 and time.time() < deadline:
        time.sleep(0.01)
    release.set()
    pool.shutdown(wait=True)
    assert sorted(started) == ["msg0", "msg1", "msg2"]


# --- сборка приложения и проверки при старте ---------------------------------
def test_build_wires_everything():
    tg_bot, pipeline = build(make_settings(), bot=MagicMock())
    assert tg_bot.pipeline is pipeline
    assert pipeline.notifier is tg_bot


def test_startup_reports_missing_tmdb_token(caplog):
    settings = make_settings(tmdb_api=None)
    _, pipeline = build(settings, bot=MagicMock())
    pipeline.qb = MagicMock()
    pipeline.qb.check_connection.return_value = "5.0"
    pipeline.qb.cleanup_stale_waits.return_value = 0
    problems = startup_checks(settings, pipeline)
    assert any("не задан TMDB_API" in p for p in problems)
    assert "не задан TMDB_API" in caplog.text


def test_startup_reports_qb_login_problem():
    settings = make_settings(qb_user=None)
    _, pipeline = build(settings, bot=MagicMock())
    problems = startup_checks(settings, pipeline)
    assert any("проверь QB_USER и QB_PASSWORD" in p for p in problems)


def test_startup_without_problems():
    settings = make_settings()
    _, pipeline = build(settings, bot=MagicMock())
    pipeline.qb = MagicMock()
    pipeline.qb.check_connection.return_value = "5.0"
    pipeline.qb.cleanup_stale_waits.return_value = 0
    assert startup_checks(settings, pipeline) == []


def test_problems_sent_to_all_allowed_users():
    bot = MagicMock()
    tg_bot, _ = build(make_settings(allowed_users=(1, 2)), bot=bot)
    tg_bot.notify_users(startup_message(["Не задан MOVIES_PATH - используется DEFAULT_PATH"]))
    assert [c.args[0] for c in bot.send_message.call_args_list] == [1, 2]
    text = bot.send_message.call_args.args[1]
    assert text.startswith("⚠️ Бот запущен, но есть проблемы с настройками:")
    assert "• Не задан MOVIES_PATH" in text


def test_main_starts_with_empty_settings(monkeypatch):
    """Ничего не задано, кроме токена: бот все равно запускается и присылает предупреждение"""
    import src.app as app
    from src.settings import load_settings
    bot = MagicMock()
    monkeypatch.setattr(app, "load_settings", lambda: load_settings({"TG_BOT_TOKEN": "1:a", "ALLOWED_USERS": "7"},
                                                                    config_path=None))
    monkeypatch.setattr(app, "setup_logging", lambda *a, **k: None)
    monkeypatch.setattr(app.telebot, "TeleBot", lambda *a, **k: bot)
    app.main()
    bot.infinity_polling.assert_called_once()
    sent = bot.send_message.call_args
    assert sent.args[0] == 7 and "QB_HOST" in sent.args[1]


def test_main_without_token_waits_instead_of_crashing(monkeypatch, caplog):
    import src.app as app
    from src.settings import load_settings
    waited = []
    monkeypatch.setattr(app, "load_settings", lambda: load_settings({}, config_path=None))
    monkeypatch.setattr(app, "setup_logging", lambda *a, **k: None)
    monkeypatch.setattr(app, "wait_forever", lambda: waited.append(True))
    app.main()
    assert waited == [True]
    assert "Не задан TG_BOT_TOKEN" in caplog.text


# --- одно сообщение-статус ---------------------------------------------------
import telebot  # noqa: E402

from tests.conftest import FakeClock  # noqa: E402


@pytest.fixture
def status_bot():
    bot = MagicMock()
    counter = iter(range(100, 200))
    bot.send_message.side_effect = lambda *a, **k: MagicMock(message_id=next(counter))
    clock = FakeClock()
    tg_bot = TelegramBot(bot, [USER_ID], wait_minutes=60, executor=SyncExecutor(), clock=clock)
    return tg_bot, bot, clock


T = ReplyTarget(1, 2)


def test_progress_edits_one_status_message(status_bot):
    tg_bot, bot, clock = status_bot
    tg_bot.send(T, "Анализируем сообщение...")
    clock.now = 1
    tg_bot.send(T, "Получаем список файлов...")
    clock.now = 10
    tg_bot.send(T, "Торрент добавлен! Папка: /m")
    assert bot.send_message.call_count == 1
    assert [c.args[0] for c in bot.edit_message_text.call_args_list] == \
        ["Получаем список файлов...", "Торрент добавлен! Папка: /m"]
    assert bot.edit_message_text.call_args.kwargs["message_id"] == 100


def test_late_event_sends_new_message_with_notification(status_bot):
    """После 45 секунд - новое сообщение: правка в Telegram не дает уведомления"""
    tg_bot, bot, clock = status_bot
    tg_bot.send(T, "Получаем список файлов...")
    clock.now = 61
    tg_bot.offer_wait(T, "текст", "Не удалось получить список файлов торрента: X")
    assert bot.send_message.call_count == 2
    assert bot.send_message.call_args.kwargs["reply_markup"] is not None
    clock.now = 70
    tg_bot.send(T, "Ждем список файлов до 60 минут...")   # правка свежего сообщения с кнопкой
    assert bot.edit_message_text.call_args.kwargs["message_id"] == 101


def test_different_messages_have_own_statuses(status_bot):
    tg_bot, bot, _ = status_bot
    tg_bot.send(ReplyTarget(1, 2), "a")
    tg_bot.send(ReplyTarget(1, 3), "b")
    assert bot.send_message.call_count == 2
    bot.edit_message_text.assert_not_called()


def test_not_modified_is_ignored(status_bot):
    tg_bot, bot, _ = status_bot
    tg_bot.send(T, "a")
    bot.edit_message_text.side_effect = telebot.apihelper.ApiTelegramException(
        "editMessageText", "", {"error_code": 400, "description": "Bad Request: message is not modified"})
    tg_bot.send(T, "a")
    assert bot.send_message.call_count == 1


def test_edit_failure_falls_back_to_new_message(status_bot):
    tg_bot, bot, _ = status_bot
    tg_bot.send(T, "a")
    bot.edit_message_text.side_effect = telebot.apihelper.ApiTelegramException(
        "editMessageText", "", {"error_code": 400, "description": "Bad Request: message to edit not found"})
    tg_bot.send(T, "b")
    assert bot.send_message.call_count == 2



def test_network_error_on_startup_message_does_not_stop_bot():
    import requests
    bot = MagicMock()
    bot.send_message.side_effect = requests.exceptions.ConnectionError("нет связи с api.telegram.org")
    tg_bot, _ = build(make_settings(allowed_users=(1, 2)), bot=bot)
    tg_bot._sleep = lambda delay: None
    tg_bot.notify_users("текст")          # не бросает исключение
    tg_bot.send(ReplyTarget(1, 2), "a")   # и обычные ответы тоже
    assert bot.send_message.call_count == 9   # по 3 попытки на каждое из 3 сообщений


def test_send_retries_after_ssl_error():
    """Как в логе 19:08: SSLEOFError при отправке - со второй попытки сообщение уходит"""
    import requests
    bot = MagicMock()
    bot.send_message.side_effect = [requests.exceptions.SSLError("UNEXPECTED_EOF_WHILE_READING"),
                                    MagicMock(message_id=5)]
    delays = []
    tg_bot = TelegramBot(bot, [USER_ID], wait_minutes=60, executor=SyncExecutor(), sleep=delays.append)
    tg_bot.send(ReplyTarget(1, 2), "Анализируем сообщение...")
    assert bot.send_message.call_count == 2
    assert delays == [1]


def test_api_errors_are_not_retried():
    bot = MagicMock()
    bot.send_message.side_effect = telebot.apihelper.ApiTelegramException(
        "sendMessage", "", {"error_code": 400, "description": "Bad Request: chat not found"})
    tg_bot = TelegramBot(bot, [USER_ID], wait_minutes=60, executor=SyncExecutor(), sleep=lambda d: None)
    tg_bot.send(ReplyTarget(1, 2), "a")
    assert bot.send_message.call_count == 1



def test_result_path_is_code_so_season_is_not_a_command(status_bot):
    """Без форматирования Telegram делает из "/Season" ссылку-команду"""
    tg_bot, bot, _ = status_bot
    tg_bot.send_result(T, DownloadResult("Торрент добавлен!",
                                         "/mnt/media/Serials/Эмили в Париже (2020) [tmdbid-82596]/Season 04"))
    kwargs = bot.send_message.call_args.kwargs
    assert kwargs["parse_mode"] == "HTML"
    assert bot.send_message.call_args.args[1] == (
        "Торрент добавлен!\nПапка: <code>/mnt/media/Serials/Эмили в Париже (2020) [tmdbid-82596]/Season 04</code>")


def test_result_html_escaped(status_bot):
    tg_bot, bot, _ = status_bot
    tg_bot.send_result(T, DownloadResult("Ошибка <qb>", "/m/Tom & Jerry <1>"))
    assert bot.send_message.call_args.args[1] == "Ошибка &lt;qb&gt;\nПапка: <code>/m/Tom &amp; Jerry &lt;1&gt;</code>"


def test_result_edits_status_with_html(status_bot):
    tg_bot, bot, clock = status_bot
    tg_bot.send(T, "Подготавливаем torrent к скачиванию...")
    clock.now = 5
    tg_bot.send_result(T, DownloadResult("Торрент добавлен!", "/m/Film"))
    assert bot.edit_message_text.call_args.kwargs["parse_mode"] == "HTML"



# --- найденный фильм и кнопка "Не тот фильм" ---------------------------------
HASH40 = "4be650426dc1c18284282866217303f20a8ddcc3"
NOBODY = DownloadResult("Торрент добавлен!", "/m/Маленькие монстры с горы Ланлан (2025) [tmdbid-1583756]",
                        found_title="Nobody (2025)", found_url="https://www.themoviedb.org/movie/1583756",
                        fix_hash=HASH40, provider_name="TMDB")


def test_result_has_clickable_link_and_fix_button(status_bot):
    tg_bot, bot, _ = status_bot
    tg_bot.send_result(T, NOBODY)
    text = bot.send_message.call_args.args[1]
    assert 'Найдено: <a href="https://www.themoviedb.org/movie/1583756">Nobody (2025)</a>' in text
    assert bot.send_message.call_args.kwargs["disable_web_page_preview"] is True
    button = bot.send_message.call_args.kwargs["reply_markup"].keyboard[0][0]
    assert button.text == "Не тот фильм"
    assert button.callback_data == "fix:" + HASH40 and len(button.callback_data.encode()) <= 64


def test_result_not_found_offers_to_set_film(status_bot):
    tg_bot, bot, _ = status_bot
    tg_bot.send_result(T, DownloadResult("Торрент добавлен!", "/d/Film.2000", fix_hash=HASH40, provider_name="TMDB"))
    assert "В TMDB не найдено" in bot.send_message.call_args.args[1]
    assert bot.send_message.call_args.kwargs["reply_markup"].keyboard[0][0].text == "Указать фильм"


def test_result_without_fix_has_no_button(status_bot):
    tg_bot, bot, _ = status_bot
    tg_bot.send_result(T, DownloadResult("Торрент добавлен!", "/d/pycharm"))
    assert bot.send_message.call_args.kwargs["reply_markup"] is None


@pytest.fixture
def fix_bot():
    from src.identify import TmdbProvider
    bot = MagicMock()
    counter = iter(range(100, 200))
    bot.send_message.side_effect = lambda *a, **k: MagicMock(message_id=next(counter))
    clock = FakeClock()
    tg_bot = TelegramBot(bot, [USER_ID], wait_minutes=60, executor=SyncExecutor(), clock=clock)
    pipeline = MagicMock()
    pipeline.provider = TmdbProvider("t")
    pipeline.fix_problem.return_value = None
    pipeline.fix_prompt.return_value = "Пришли ID или ссылку на TMDB"
    tg_bot.attach(pipeline)
    return tg_bot, bot, pipeline, clock


def press_fix(tg_bot, user=USER_ID):
    call = MagicMock()
    call.data = "fix:" + HASH40
    call.from_user.id = user
    call.message.chat.id = 1
    call.message.message_id = 50
    tg_bot.on_fix_button(call)


@pytest.mark.parametrize("reply", [
    "1304434",
    "https://www.themoviedb.org/movie/1304434",
    "https://www.themoviedb.org/movie/1304434-nobody",
])
def test_fix_flow_accepts_three_formats(fix_bot, reply):
    tg_bot, bot, pipeline, _ = fix_bot
    press_fix(tg_bot)
    assert bot.send_message.call_args.args[1] == "Пришли ID или ссылку на TMDB"
    tg_bot.on_message(message(reply))
    pipeline.fix_id.assert_called_once_with(ReplyTarget(1, 2), HASH40, reply)
    pipeline.handle_message.assert_not_called()
    assert tg_bot.pending_fixes == {}


def test_fix_refused_for_completed_torrent(fix_bot):
    tg_bot, bot, pipeline, _ = fix_bot
    pipeline.fix_problem.return_value = "Торрент уже скачан полностью - ID можно менять только во время загрузки."
    press_fix(tg_bot)
    assert "уже скачан" in bot.send_message.call_args.args[1]
    assert tg_bot.pending_fixes == {}


def test_fix_garbage_reply_asks_again(fix_bot):
    tg_bot, bot, pipeline, _ = fix_bot
    press_fix(tg_bot)
    tg_bot.on_message(message("ну этот, с поросенком"))
    assert bot.send_message.call_args.args[1].startswith("Не понял.")
    pipeline.fix_id.assert_not_called()
    assert HASH40 == tg_bot.pending_fixes[USER_ID].info_hash


def test_new_torrent_while_waiting_for_id_is_processed_normally(fix_bot):
    tg_bot, _, pipeline, _ = fix_bot
    press_fix(tg_bot)
    tg_bot.on_message(message("Фильм [2000, драма]\nmagnet:?xt=urn:btih:" + "A" * 40))
    pipeline.handle_message.assert_called_once()
    pipeline.fix_id.assert_not_called()


def test_fix_wait_expires(fix_bot):
    tg_bot, _, pipeline, clock = fix_bot
    press_fix(tg_bot)
    clock.now = FIX_TIMEOUT_SECONDS + 1
    tg_bot.on_message(message("1304434"))
    pipeline.fix_id.assert_not_called()
    pipeline.handle_message.assert_called_once()


def test_fix_button_foreign_user(fix_bot):
    tg_bot, _, pipeline, _ = fix_bot
    press_fix(tg_bot, user=999)
    pipeline.fix_problem.assert_not_called()
    assert tg_bot.pending_fixes == {}
