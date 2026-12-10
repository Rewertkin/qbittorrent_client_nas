"""Фоновое ожидание списка файлов торрентов.

Все ожидания обслуживает один поток. У каждого ожидания свой срок и своя
частота проверки:
- первая минута после сообщения (FAST) - проверка раз в несколько секунд;
- долгое ожидание после кнопки "Подождать еще" (LONG) - раз в минуту.
Обработка сообщений при этом не блокируется: готовые и просроченные ожидания
передаются в пул потоков бота.
"""
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Optional

logger = logging.getLogger(__name__)

STAGE_FAST = "fast"
STAGE_LONG = "long"

FAST_WAIT_SECONDS = 60       # сколько ждать список файлов сразу после сообщения
FAST_CHECK_SECONDS = 2       # как часто проверять в первую минуту
LONG_CHECK_SECONDS = 60      # как часто проверять после кнопки "Подождать еще"
LOOP_INTERVAL_SECONDS = 1    # как часто фоновый поток смотрит, чьи проверки подошли


@dataclass
class WaitRequest:
    info_hash: str
    magnet: str
    message_text: str   # исходное сообщение, чтобы после ожидания продолжить алгоритм
    chat_id: int
    message_id: int
    deadline: float     # по часам clock()
    owned: bool         # торрент добавлен ботом (можно удалять и менять)
    stage: str = STAGE_LONG
    check_interval: float = LONG_CHECK_SECONDS
    next_check: float = field(default=0.0)


class MetadataWaiter:
    def __init__(self, check_files: Callable[[str], Optional[list]], submit: Callable,
                 on_ready: Callable, on_timeout: Callable,
                 loop_interval: float = LOOP_INTERVAL_SECONDS, clock: Callable[[], float] = time.monotonic):
        self._check_files = check_files  # check_files(info_hash) -> список файлов или None
        self._submit = submit          # запуск задачи в пуле потоков: submit(fn, *args)
        self._on_ready = on_ready      # on_ready(request, files)
        self._on_timeout = on_timeout  # on_timeout(request)
        self._interval = loop_interval
        self._clock = clock
        self._requests: Dict[str, WaitRequest] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def now(self) -> float:
        return self._clock()

    def deadline_after(self, minutes: float) -> float:
        return self._clock() + minutes * 60

    def add(self, request: WaitRequest) -> bool:
        """Добавить ожидание. False, если этот торрент уже ожидается."""
        with self._lock:
            if request.info_hash in self._requests:
                return False
            if not request.next_check:
                request.next_check = self._clock()
            self._requests[request.info_hash] = request
            total = len(self._requests)
        logger.info("Ожидание списка файлов (%s): %s, всего %d", request.stage, request.info_hash, total)
        return True

    def is_waiting(self, info_hash: str) -> bool:
        with self._lock:
            return info_hash in self._requests

    def __len__(self):
        with self._lock:
            return len(self._requests)

    def tick(self):
        """Проверить ожидания, у которых подошло время проверки"""
        now = self._clock()
        with self._lock:
            due = [r for r in self._requests.values() if r.next_check <= now or now >= r.deadline]

        for request in due:
            try:
                files = self._check_files(request.info_hash)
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
            else:
                request.next_check = now + request.check_interval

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
