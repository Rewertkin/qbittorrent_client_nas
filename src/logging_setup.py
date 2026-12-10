"""Настройка логирования для всего приложения"""
import logging
import os
import re
from datetime import datetime
from logging.handlers import RotatingFileHandler
from typing import Iterable, Optional

LOG_MAX_BYTES = 5 * 1024 * 1024   # 5 МБ на файл
LOG_BACKUP_COUNT = 3              # app.log + 3 старых файла
LOG_FORMAT = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'

# токен Telegram-бота: "123456789:AA..." (попадает в лог в адресах запросов при сетевых ошибках)
TELEGRAM_TOKEN_REGEX = re.compile(r'(?<!\d)\d{6,}:[A-Za-z0-9_-]{30,}')


class SafeFormatter(logging.Formatter):
    """Скрывает секреты в итоговой строке лога (включая traceback) и пишет время в часовом поясе TZ"""

    def __init__(self, secrets: Iterable[Optional[str]] = (), timezone: Optional[str] = None):
        super().__init__(LOG_FORMAT)
        self._secrets = [s for s in secrets if s and len(s) >= 6]
        self._tz = None
        if timezone:
            try:
                from zoneinfo import ZoneInfo
                self._tz = ZoneInfo(timezone)
            except Exception:
                self._tz = None

    def formatTime(self, record, datefmt=None):
        if self._tz is None:
            return super().formatTime(record, datefmt)
        moment = datetime.fromtimestamp(record.created, self._tz)
        return moment.strftime(datefmt or '%Y-%m-%d %H:%M:%S') + f',{int(record.msecs):03d}'

    def format(self, record):
        text = super().format(record)
        for secret in self._secrets:
            text = text.replace(secret, '***')
        return TELEGRAM_TOKEN_REGEX.sub('***', text)


def setup_logging(log_file: Optional[str] = 'app.log', secrets: Iterable[Optional[str]] = (),
                  timezone: Optional[str] = None):
    """secrets - строки, которые нельзя писать в лог (токены, пароли);
    timezone - часовой пояс для времени в логе (по умолчанию переменная TZ)"""
    formatter = SafeFormatter(secrets, timezone or os.environ.get('TZ'))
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
    for handler in handlers:
        handler.setFormatter(formatter)

    root = logging.getLogger()
    for old in root.handlers[:]:
        root.removeHandler(old)
    for handler in handlers:
        root.addHandler(handler)
    root.setLevel(logging.INFO)

    logging.getLogger('requests').setLevel(logging.WARNING)
    logging.getLogger('urllib3').setLevel(logging.ERROR)
    logging.getLogger('qbittorrentapi').setLevel(logging.WARNING)
    # у pyTelegramBotAPI свой вывод в консоль без скрытия токена: пускаем его через наши обработчики
    telebot_logger = logging.getLogger('TeleBot')
    for old in telebot_logger.handlers[:]:
        telebot_logger.removeHandler(old)
    telebot_logger.propagate = True

    if file_error:
        logging.getLogger(__name__).warning("Не удалось открыть файл лога %s: %s - лог только в консоли",
                                            log_file, file_error)
