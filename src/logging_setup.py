"""Настройка логирования для всего приложения"""
import logging
import os
from logging.handlers import RotatingFileHandler
from typing import Optional

LOG_MAX_BYTES = 5 * 1024 * 1024   # 5 МБ на файл
LOG_BACKUP_COUNT = 3              # app.log + 3 старых файла


def setup_logging(log_file: Optional[str] = 'app.log'):
    handlers = [logging.StreamHandler()]
    file_error = None
    if log_file:
        try:
            directory = os.path.dirname(log_file)
            if directory:
                os.makedirs(directory, exist_ok=True)
            handlers.append(RotatingFileHandler(log_file, maxBytes=LOG_MAX_BYTES,
                                                backupCount=LOG_BACKUP_COUNT, encoding='utf-8'))
        except OSError as e:
            # нет прав на запись и т.п.: бот продолжает работать с логом только в консоли
            file_error = e

    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=handlers,
    )
    logging.getLogger('requests').setLevel(logging.WARNING)
    logging.getLogger('urllib3').setLevel(logging.ERROR)
    logging.getLogger('qbittorrentapi').setLevel(logging.WARNING)

    if file_error:
        logging.getLogger(__name__).warning("Не удалось открыть файл лога %s: %s - лог только в консоли",
                                            log_file, file_error)
