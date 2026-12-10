"""Точка входа: настройки, клиенты, бот и фоновое ожидание.

Бот запускается при любых настройках. Все найденные проблемы пишутся в лог
и одним сообщением присылаются в Telegram пользователям из ALLOWED_USERS.
Без TG_BOT_TOKEN подключиться к Telegram нельзя: бот пишет ошибку в лог
и ждет, не перезапускаясь по кругу.
"""
import logging
import threading
from typing import List

import telebot

from .identify import create_provider
from .logging_setup import setup_logging
from .pipeline import Pipeline
from .settings import Settings, load_settings
from .telegram_bot import TelegramBot
from .torrent.qbittorrent import QBittorrent

logger = logging.getLogger(__name__)

STARTUP_WARNING_TITLE = "⚠️ Бот запущен, но есть проблемы с настройками:"


def build(settings: Settings, bot: telebot.TeleBot = None):
    """Собрать приложение из настроек. Возвращает (telegram_bot, pipeline)."""
    qb = QBittorrent(settings.qb_host, settings.qb_port, settings.qb_user, settings.qb_password)
    tg = TelegramBot(bot or telebot.TeleBot(settings.tg_bot_token, validate_token=False),
                     settings.allowed_users, settings.metadata_wait_minutes, max_workers=settings.max_workers)
    pipeline = Pipeline(settings, qb, create_provider(settings), notifier=tg, submit=tg.submit)
    tg.attach(pipeline)
    return tg, pipeline


def startup_checks(settings: Settings, pipeline: Pipeline) -> List[str]:
    """Проверки при старте. Возвращает список проблем (они же пишутся в лог)."""
    problems = list(settings.warnings)

    provider = pipeline.provider
    if not provider.is_configured():
        problems.append(f"search_database = {settings.search_database}, но не задан {provider.token_env} - "
                        "ID фильмов искаться не будут, все пойдет в DEFAULT_PATH")

    qb = pipeline.qb
    try:
        logger.info("Подключение к qBittorrent: OK, версия %s", qb.check_connection())
    except Exception as e:
        problems.append(f"Подключение к qBittorrent не удалось: {qb.describe_error(e)}")
    else:
        try:
            removed = qb.cleanup_stale_waits()
            if removed:
                logger.info("Удалено временных торрентов от прошлого запуска: %d", removed)
        except Exception:
            logger.exception("Не удалось удалить временные торренты от прошлого запуска")

    for problem in problems:
        logger.warning(problem)
    return problems


def startup_message(problems: List[str]) -> str:
    return STARTUP_WARNING_TITLE + "\n" + "\n".join(f"• {p}" for p in problems)


def wait_forever():
    threading.Event().wait()


def main():
    settings = load_settings()
    setup_logging(settings.log_file,
                  secrets=(settings.tg_bot_token, settings.qb_password, settings.tmdb_api, settings.kinopoisk_api))
    logger.info("Логирование запущено")

    if not settings.tg_bot_token:
        for warning in settings.warnings:
            logger.warning(warning)
        logger.error("Не задан TG_BOT_TOKEN - подключиться к Telegram нельзя. "
                     "Задайте TG_BOT_TOKEN и перезапустите бота.")
        wait_forever()
        return

    tg, pipeline = build(settings)
    problems = startup_checks(settings, pipeline)
    if problems:
        tg.notify_users(startup_message(problems))
    pipeline.waiter.start()
    logger.info("Бот запущен...")
    tg.run()
