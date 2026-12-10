"""Фоновое ожидание списка файлов для торрентов с малым количеством сидов.

Один поток раз в минуту проверяет все ожидающие торренты. Обработка
сообщений и добавление новых торрентов при этом не блокируются: готовые
и просроченные ожидания передаются в пул потоков бота.
"""
import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, Optional

from . import qbittorrent_client as qb

logger = logging.getLogger(__name__)

CHECK_INTERVAL_SECONDS = 60


@dataclass
class WaitRequest:
    info_hash: str
    magnet: str
    message_text: str   # исходное сообщение, чтобы после ожидания продолжить алгоритм
    chat_id: int
    message_id: int
    deadline: float     # по часам clock()
    owned: bool         # торрент добавлен ботом (можно удалять и менять)


class MetadataWaiter:
    def __init__(self, submit: Callable, on_ready: Callable, on_timeout: Callable,
                 check_interval: float = CHECK_INTERVAL_SECONDS, clock: Callable[[], float] = time.monotonic):
        self._submit = submit          # запуск задачи в пуле потоков: submit(fn, *args)
        self._on_ready = on_ready      # on_ready(request, files)
        self._on_timeout = on_timeout  # on_timeout(request)
        self._interval = check_interval
        self._clock = clock
        self._requests: Dict[str, WaitRequest] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def deadline_after(self, minutes: float) -> float:
        return self._clock() + minutes * 60

    def add(self, request: WaitRequest) -> bool:
        """Добавить ожидание. False, если этот торрент уже ожидается."""
        with self._lock:
            if request.info_hash in self._requests:
                return False
            self._requests[request.info_hash] = request
        logger.info("Ожидание списка файлов: %s (всего %d)", request.info_hash, len(self))
        return True

    def is_waiting(self, info_hash: str) -> bool:
        with self._lock:
            return info_hash in self._requests

    def __len__(self):
        return len(self._requests)

    def tick(self):
        """Одна проверка всех ожидающих торрентов"""
        with self._lock:
            requests = list(self._requests.values())

        now = self._clock()
        for request in requests:
            try:
                files = qb.try_get_files(request.info_hash)
            except Exception:
                # нет связи с qBittorrent и т.п. - попробуем на следующей проверке
                logger.exception("Ошибка при проверке торрента %s", request.info_hash)
                files = None

            if files:
                self._finish(request)
                self._submit(self._on_ready, request, files)
            elif now >= request.deadline:
                self._finish(request)
                self._submit(self._on_timeout, request)

    def _finish(self, request: WaitRequest):
        with self._lock:
            self._requests.pop(request.info_hash, None)

    def start(self):
        self._thread = threading.Thread(target=self._run, name="metadata-waiter", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.wait(self._interval):
            try:
                self.tick()
            except Exception:
                logger.exception("Ошибка в фоновой проверке торрентов")
