"""Точка входа: настройки, клиенты, бот и фоновое ожидание"""
import logging
import sys

import telebot

from .identify import create_provider
from .logging_setup import setup_logging
from .pipeline import Pipeline
from .settings import Settings, SettingsError, load_settings
from .telegram_bot import TelegramBot
from .torrent.qbittorrent import QBittorrent

logger = logging.getLogger(__name__)


def build(settings: Settings, bot: telebot.TeleBot = None):
    """Собрать приложение из настроек. Возвращает (telegram_bot, pipeline)."""
    qb = QBittorrent(settings.qb_host, settings.qb_port, settings.qb_user, settings.qb_password)
    tg = TelegramBot(bot or telebot.TeleBot(settings.tg_bot_token), settings.allowed_users,
                     settings.metadata_wait_minutes, max_workers=settings.max_workers)
    pipeline = Pipeline(settings, qb, create_provider(settings), notifier=tg, submit=tg.submit)
    tg.attach(pipeline)
    return tg, pipeline


def startup_checks(settings: Settings, pipeline: Pipeline):
    """Проверки при старте: пишем в лог понятную причину, если что-то не настроено"""
    for warning in settings.warnings:
        logger.warning(warning)

    provider = pipeline.provider
    if not provider.is_configured():
        logger.error("search_database = %s, но не задан %s - ID фильмов искаться не будут",
                     settings.search_database, provider.token_env)

    qb = pipeline.qb
    try:
        logger.info("Подключение к qBittorrent: OK, версия %s", qb.check_connection())
    except Exception as e:
        logger.error("Подключение к qBittorrent не удалось: %s", qb.describe_error(e))
        return
    try:
        removed = qb.cleanup_stale_waits()
        if removed:
            logger.info("Удалено временных торрентов от прошлого запуска: %d", removed)
    except Exception:
        logger.exception("Не удалось удалить временные торренты от прошлого запуска")


def main():
    try:
        settings = load_settings()
    except SettingsError as e:
        setup_logging(None)
        logger.error("Ошибка настроек: %s", e)
        sys.exit(1)

    setup_logging(settings.log_file)
    logger.info("Логирование запущено")

    tg, pipeline = build(settings)
    startup_checks(settings, pipeline)
    pipeline.waiter.start()
    logger.info("Бот запущен...")
    tg.run()
