import logging
import os

import pytest

from src.logging_setup import setup_logging


@pytest.fixture(autouse=True)
def reset_logging():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = []
    yield
    for h in root.handlers:
        h.close()
    root.handlers = saved


def test_log_file_created_in_subdirectory(tmp_path):
    path = tmp_path / "logs" / "app.log"
    setup_logging(str(path))
    logging.getLogger("t").info("привет")
    assert path.exists()


def test_unwritable_log_file_does_not_crash(tmp_path, caplog):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    setup_logging(str(blocker / "app.log"))   # папка - это файл, открыть нельзя
    assert "лог только в консоли" in caplog.text or any(
        isinstance(h, logging.StreamHandler) for h in logging.getLogger().handlers)



TOKEN = "7893401935:AAHg2Tps0JXB7x8KaB2zyJ6ameRtestTOKEN0"


def read_log(path):
    for h in logging.getLogger().handlers:
        h.flush()
    return path.read_text(encoding="utf-8")


def test_token_hidden_in_message_and_traceback(tmp_path):
    path = tmp_path / "app.log"
    setup_logging(str(path), secrets=[TOKEN, "qb-secret"])
    log = logging.getLogger("t")
    log.error("url: https://api.telegram.org/bot%s/sendMessage", TOKEN)
    try:
        raise ConnectionError(f"Max retries exceeded with url: /bot{TOKEN}/sendMessage, pass=qb-secret")
    except ConnectionError:
        log.exception("Ошибка при отправке сообщения в Telegram")
    text = read_log(path)
    assert TOKEN not in text and "AAHg2" not in text and "qb-secret" not in text
    assert text.count("***") >= 3


def test_unknown_token_pattern_hidden_without_secrets(tmp_path):
    path = tmp_path / "app.log"
    setup_logging(str(path))
    logging.getLogger("t").error("bot%s/getMe", TOKEN)
    assert TOKEN not in read_log(path)


def test_telebot_logger_goes_through_safe_handlers(tmp_path):
    path = tmp_path / "app.log"
    setup_logging(str(path), secrets=[TOKEN])
    logging.getLogger("TeleBot").error("Infinity polling exception: /bot%s/getUpdates", TOKEN)
    text = read_log(path)
    assert "Infinity polling exception" in text and TOKEN not in text
    assert logging.getLogger("TeleBot").handlers == []


def test_log_time_in_moscow(tmp_path):
    path = tmp_path / "app.log"
    setup_logging(str(path), timezone="Europe/Moscow")
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "x", None, None)
    record.created = 0          # 1970-01-01 00:00:00 UTC
    record.msecs = 0
    formatter = logging.getLogger().handlers[0].formatter
    assert formatter.formatTime(record).startswith("1970-01-01 03:00:00")
